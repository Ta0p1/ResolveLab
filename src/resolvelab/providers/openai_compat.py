"""Any OpenAI-compatible chat-completions server: vLLM, SGLang, OpenRouter, Ollama's /v1, OpenAI.

The request asks for a ``json_schema`` response with the portable action schema. Servers
differ in which sampling and token-limit fields they accept, so both are options: set
``temperature=none`` for models that reject it and ``token_field=max_completion_tokens``
where ``max_tokens`` is refused. ``extra`` is a JSON object merged into every request for
server-specific fields, e.g. vLLM's ``{"chat_template_kwargs": {"enable_thinking": false}}``
for Qwen3; it is recorded in the report. The API key is read from an environment variable
named by ``api_key_env`` and is never stored in reports.

For Ollama, prefer the native ``ollama:`` provider: Ollama's /v1 endpoint does not switch
off Qwen3 thinking, which then spends the output budget.
"""

import json
import os
import time

import httpx

from ..privacy import contains_credentials, safe_endpoint
from .base import fail, parse_action, portable_schema


class OpenAICompatibleProvider:
    def __init__(
        self,
        model,
        *,
        base_url=None,
        api_key_env=None,
        max_output=192,
        temperature="0",
        token_field="max_tokens",
        strict=True,
        extra=None,
        timeout=300,
        client=None,
    ):
        self.extra = json.loads(extra) if isinstance(extra, str) else dict(extra or {})
        if not isinstance(self.extra, dict):
            raise ValueError("extra must be a JSON object")
        base_url = base_url or os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1")
        safe_endpoint(base_url)
        if contains_credentials(self.extra):
            raise ValueError("Credentials cannot be included in extra")
        # A locally configured compatible endpoint must never inherit the OpenAI key.
        if api_key_env is None and base_url.rstrip("/") == "https://api.openai.com/v1":
            api_key_env = "OPENAI_API_KEY"
        headers = {}
        key = os.environ.get(api_key_env) if api_key_env else None
        if key:
            headers["Authorization"] = f"Bearer {key}"
        self.model, self.max_output, self.token_field = model, int(max_output), token_field
        self.temperature = None if str(temperature).lower() == "none" else float(temperature)
        self.strict = str(strict).lower() not in {"false", "0", "no"}
        self.client = client or httpx.Client(
            base_url=base_url, headers=headers, timeout=float(timeout), trust_env=False
        )
        self.schema = portable_schema()
        self.metadata = {
            "provider": "openai-compatible",
            "model": model,
            "base_url": base_url,
            "protocol": "portable JSON Schema via response_format",
            "strict": self.strict,
            "temperature": self.temperature,
            "token_field": token_field,
            "max_output_tokens": self.max_output,
            "api_key_env": api_key_env if key else None,
            "extra": self.extra,
            "retries": 0,
        }

    def next(self, messages, *, schema=None, parser=parse_action):
        start = time.perf_counter()
        request = {
            "model": self.model,
            "messages": messages,
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": "tool_action",
                    "strict": self.strict,
                    "schema": self.schema if schema is None else schema,
                },
            },
            self.token_field: self.max_output,
        }
        if self.temperature is not None:
            request["temperature"] = self.temperature
        request |= self.extra
        response = self.client.post("/chat/completions", json=request)
        response.raise_for_status()
        body = response.json()
        seconds = time.perf_counter() - start
        tokens = body.get("usage") or {}
        usage = {
            "input_tokens": tokens.get("prompt_tokens", 0),
            "output_tokens": tokens.get("completion_tokens", 0),
            "reported_model": body.get("model"),
            "cache_read_input_tokens": (tokens.get("prompt_tokens_details") or {}).get(
                "cached_tokens", tokens.get("prompt_cache_hit_tokens", 0)
            ),
            "thinking_tokens": (tokens.get("completion_tokens_details") or {}).get(
                "reasoning_tokens", 0
            ),
            "usage_reported": "prompt_tokens" in tokens and "completion_tokens" in tokens,
        }
        choice = body["choices"][0]
        message = choice["message"]
        if message.get("refusal"):
            fail("refusal", f"Model refused: {message['refusal'][:200]}", usage, seconds)
        if choice.get("finish_reason") == "length":
            fail("max_tokens", "Output stopped at the token limit", usage, seconds)
        return parser((message.get("content") or "").strip(), usage, seconds)


def deepseek_provider(model, options):
    """Use DeepSeek's JSON mode and keep action validation in the caller's parser."""
    if model not in {"deepseek-flash", "deepseek-v4-pro"}:
        raise ValueError("Use deepseek:deepseek-flash or deepseek:deepseek-v4-pro")
    # Keep the credential bound to the official endpoint. Both options and metadata are public.
    unsupported = options.keys() - {"max_output", "temperature", "timeout"}
    if unsupported:
        raise ValueError(f"Unsupported DeepSeek options: {sorted(unsupported)}")
    if not os.environ.get("DEEPSEEK_API_KEY"):
        raise ValueError("Set DEEPSEEK_API_KEY before using DeepSeek")
    provider = OpenAICompatibleProvider(
        model,
        base_url="https://api.deepseek.com",
        api_key_env="DEEPSEEK_API_KEY",
        strict=False,
        extra={"response_format": {"type": "json_object"}, "thinking": {"type": "disabled"}},
        **options,
    )
    provider.metadata.update(provider="deepseek", protocol="JSON object with local action validation")
    return provider
