"""Run the paired study with independent, budgeted per-action checkpoints."""

import argparse
import hashlib
import json
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, nullcontext
from datetime import datetime, timezone
from pathlib import Path

from resolvelab.evaluation import write_report
from resolvelab.pilot import MODEL, OPTIONS, OUTPUT
from resolvelab.policies import PolicyResponseError
from resolvelab.providers.openai_compat import OpenAICompatibleProvider, deepseek_provider

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from benchmarks.recovery.paired_study import digest, negative, plan, reference, run_model, run_one

FLASH = "deepseek-flash"
NANO = 10**9
CURRENCY = {MODEL: "USD", FLASH: "CNY"}


def price(model, tokens):
    """Nanounits. Short context and default cache retention for Sol. Peak ceiling for Flash."""
    prompt, out = tokens["prompt_tokens"], tokens["completion_tokens"]
    if model == MODEL:
        details = tokens["prompt_tokens_details"]
        hit, write = details["cached_tokens"], details["cache_write_tokens"]
        read_rate, output_rate = 100, 10000
    else:
        hit, write = tokens["prompt_cache_hit_tokens"], 0
        read_rate, output_rate = 40, 8000
    miss = prompt - hit - write
    if not all(type(x) is int and x >= 0 for x in (prompt, out, hit, write, miss)) or not prompt:
        raise ValueError("Invalid usage")
    return miss * 2000 + hit * read_rate + write * 2500 + out * output_rate


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


class Budget:
    def __init__(self, folder, model, cap):
        self.model, self.cap = model, cap
        self.lock = threading.Lock()
        self.stopped = False
        self.used = 0
        self.calls = 0
        for path in folder.glob("*/call-*.json"):
            row = load(path)
            if "usage" not in row:
                raise ValueError(f"Unsettled request at {path}. Reconcile before resuming.")
            charge = price(model, row["usage"])
            if row["model"] != model or charge != row["charge"]:
                raise ValueError(f"Inconsistent receipt at {path}")
            self.used += charge
            self.calls += 1

    def reserve(self, path, fingerprint, size):
        # Bound the serialized prompt and schema, including protocol overhead.
        bound = size * 2 + 4096
        reserve = bound * 5000 + OUTPUT * 10000
        with self.lock:
            if self.stopped or bound > 120000 or self.used + reserve > self.cap:
                self.stopped = True
                raise RuntimeError("Budget or context guard")
            write_report(path, {"input": fingerprint, "reserved": reserve})
            self.used += reserve
        return reserve

    def settle(self, path, reserve, record):
        charge = price(self.model, record["usage"])
        if charge > reserve or record["model"] != self.model:
            raise RuntimeError("Unexpected model or usage")
        with self.lock:
            write_report(path, {**record, "charge": charge})
            self.used += charge - reserve
            self.calls += 1


class Journal:
    def __init__(self, budget, folder, provider):
        self.budget, self.folder, self.provider = budget, folder, provider
        self.index = 0
        self.problem = None
        if provider:
            provider.client.event_hooks["response"].append(self.receive)

    def receive(self, response):
        response.read()
        if response.status_code != 200:
            self.problem = f"HTTP {response.status_code}"
            return
        body = response.json()
        self.receipt = {
            "time": datetime.now(timezone.utc).isoformat(),
            "usage": body["usage"],
            "model": body["model"],
            "tier": body.get("service_tier"),
            "id_hash": hashlib.sha256(
                (response.headers.get("x-request-id") or body["id"]).encode()
            ).hexdigest(),
            "finish": body["choices"][0]["finish_reason"],
        }

    def next(self, messages, *, schema, parser):
        self.index += 1
        path = self.folder / f"call-{self.index:02}.json"
        payload = [messages, schema]
        fingerprint = digest(payload)
        if path.exists():
            cached = load(path)
            if cached["input"] != fingerprint or cached["model"] != self.budget.model:
                raise RuntimeError("Replay diverged")
            if "error" in cached:
                raise PolicyResponseError(cached["error"], cached["parsed"], cached["seconds"])
            return parser(cached["parsed"]["raw_output"], cached["parsed"], cached["seconds"])
        if self.provider is None:
            raise ValueError("Missing saved decision")
        reserve = self.budget.reserve(path, fingerprint, len(json.dumps(payload)))
        self.receipt = None
        try:
            result = self.provider.next(messages, schema=schema, parser=parser)
        except PolicyResponseError as exc:
            self.budget.settle(
                path,
                reserve,
                {
                    **self.receipt,
                    "input": fingerprint,
                    "parsed": exc.usage,
                    "seconds": exc.seconds,
                    "error": str(exc),
                },
            )
            raise
        except Exception as exc:
            self.problem = self.problem or type(exc).__name__
            self.budget.stopped = True
            raise
        _, usage, seconds = result
        self.budget.settle(
            path, reserve, {**self.receipt, "input": fingerprint, "parsed": usage, "seconds": seconds}
        )
        return result


def instance(model):
    if model == MODEL:
        if not os.environ.get("OPENAI_API_KEY"):
            raise ValueError("Missing OpenAI key")
        return OpenAICompatibleProvider(MODEL, **OPTIONS)
    return deepseek_provider(FLASH, {"max_output": OUTPUT, "timeout": 90})


def compare(saved, new):
    # The loopback port and dependent scenario hashes change on every launch.
    for key in ("name", "messages", "decisions", "error", "commits"):
        if saved[key] != new[key]:
            raise ValueError(f"Different {key} in {saved['name']}")
    if saved["records"][1:] != new["records"][1:] or any(
        new["verdict"][k] != v for k, v in saved["verdict"].items() if not k.endswith("sha256")
    ):
        raise ValueError(f"Different evidence in {saved['name']}")


@contextmanager
def live_lock(folder):
    folder.mkdir(parents=True, exist_ok=True)
    marker = folder / ".live"
    with marker.open("x", encoding="utf-8") as handle:
        handle.write(str(os.getpid()))
    try:
        yield
    finally:
        marker.unlink()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["controls", "live", "replay"])
    parser.add_argument("folder", type=Path)
    parser.add_argument("--model", choices=list(CURRENCY), default=MODEL)
    parser.add_argument("--cap-cents", type=int)
    parser.add_argument("--workers", type=int, choices=range(1, 7), default=3)
    args = parser.parse_args()
    folder, model = args.folder, args.model
    definition = plan()
    jobs = definition["jobs"]
    if args.mode == "controls":

        def check(job):
            yes, no = run_one(job, reference), run_one(job, negative)
            if not yes["verdict"]["passed"] or not no["verdict"]["false_success"]:
                raise ValueError(job["name"])
            return {"name": job["name"], "faults": yes["verdict"]["faults"], "commits": yes["commits"]}

        with ThreadPoolExecutor(args.workers) as pool:
            rows = list(pool.map(check, jobs))
        write_report(folder / "controls.json", {"study": digest(definition), "rows": rows})
        print("Positive and negative checks passed", len(rows))
        return
    live = args.mode == "live"
    if live and (args.cap_cents is None or args.cap_cents <= 0):
        parser.error("Live requires an explicit --cap-cents in " + CURRENCY[model])
    with live_lock(folder) if live else nullcontext():
        execute(args, definition)


def execute(args, definition):
    live = args.mode == "live"
    folder, model, jobs = args.folder, args.model, definition["jobs"]
    study = folder / "plan.json"
    settings = {
        "study": definition,
        "model": model,
        "currency": CURRENCY[model],
        "options": OPTIONS
        if model == MODEL
        else {"max_output": OUTPUT, "thinking": "disabled", "temperature": 0},
    }
    if live and not study.exists():
        if any(path.name != ".live" for path in folder.iterdir()):
            raise ValueError("A new run needs an empty folder")
        write_report(study, settings)
    if load(study) != settings:
        raise ValueError("Study definition differs")
    budget = Budget(folder, model, (args.cap_cents or 0) * NANO // 100)
    start = time.monotonic()

    def run(job):
        directory = folder / job["name"]
        path = directory / "episode.json"
        complete = path.exists()
        if live and complete:
            saved = load(path)
            if (
                saved["name"] != job["name"]
                or not saved["decisions"]
                or len(saved["decisions"]) != len(list(directory.glob("call-*.json")))
            ):
                raise ValueError(f"Incomplete saved episode at {path}")
            return
        if budget.stopped:
            return
        provider = instance(model) if live else None
        try:
            journal = Journal(budget, directory, provider)
            row = run_model(job, journal)
            if row["error"] == "inference_error":
                raise RuntimeError(
                    f"{job['name']} stopped: {journal.problem or 'check budget and receipts'}"
                )
            if live:
                write_report(path, row)
            else:
                compare(load(path), row)
            print(
                job["name"],
                row["verdict"]["passed"],
                row["error"],
                budget.calls,
                f"including reservations={budget.used / NANO:.4f}",
                round(time.monotonic() - start, 1),
                flush=True,
            )
        except BaseException:
            budget.stopped = True
            raise
        finally:
            if provider:
                provider.client.close()

    with ThreadPoolExecutor(args.workers) as pool:
        list(pool.map(run, jobs))
    if budget.stopped or not all((folder / j["name"] / "episode.json").is_file() for j in jobs):
        raise RuntimeError("Incomplete run")
    print("Done", len(jobs), budget.calls, budget.used / NANO, CURRENCY[model])


if __name__ == "__main__":
    main()
