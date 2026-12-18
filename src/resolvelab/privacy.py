"""Structured-field controls for sandbox artifacts. Free text remains private."""

from urllib.parse import parse_qsl, urlsplit

CREDENTIALS = frozenset(
    {
        "authorization",
        "proxy-authorization",
        "cookie",
        "set-cookie",
        "api-key",
        "x-api-key",
        "access-token",
        "refresh-token",
        "id-token",
        "token",
        "password",
        "client-secret",
        "secret",
        "signature",
        "x-amz-signature",
        "x-auth-token",
        "x-access-token",
    }
)
REDACTED = "[redacted]"


def sensitive(name):
    return str(name).lower().replace("_", "-") in CREDENTIALS


def contains_credentials(value):
    if isinstance(value, dict):
        return any(sensitive(key) or contains_credentials(item) for key, item in value.items())
    if isinstance(value, list):
        return any(contains_credentials(item) for item in value)
    return False


def sensitive_query(query):
    return any(sensitive(key) for key, _ in parse_qsl(query, keep_blank_values=True))


def safe_endpoint(url):
    """Provider metadata and CLI options are persistent, so require a plain base URL."""
    part = urlsplit(url)
    if (
        part.scheme not in {"http", "https"}
        or not part.hostname
        or part.username is not None
        or part.password is not None
        or part.query
        or part.fragment
    ):
        raise ValueError("Use an HTTP(S) base URL without credentials, query or fragment")
    return url
