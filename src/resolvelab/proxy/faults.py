"""Faults: each one changes the correct next action, and each is deterministic.

A fault implements up to four hooks. The engine calls them in scenario order:

- ``before(request, env)`` before forwarding. Returning an ``Injected`` answers the request;
  it is not forwarded and later faults do not see it.
- ``instead(request, env)`` in place of forwarding (no milestone-1 fault uses it yet).
- ``after(request, response, env)`` after the service answered; an ``Injected`` replaces
  the response the agent receives. Later faults see the replacement.
- ``observe(request, response, env)`` with what the agent finally received, for every
  request; bookkeeping only.

``env`` exposes the virtual ``clock`` (seconds). A fault matches through its own
``Selector``, so its occurrence counts only the requests it was shown. Randomness comes from
a generator seeded by the episode seed and the fault's position, never from the wall clock.
"""

import json
import random
import re
from dataclasses import dataclass

from .log import Response
from .matcher import (
    PLACEHOLDER,
    READ,
    WRITE,
    Matcher,
    ScenarioError,
    compile_template,
    json_body,
    json_equal,
    parse_selector,
)

LATER = ("partial_page", "injected_text", "timeout")


@dataclass
class Injected:
    """A response a fault puts in front of the agent, with what to log about it."""

    response: Response
    detail: dict


class Fault:
    kind = ""
    statuses = range(400, 600)
    default_status = 500
    default_body = None
    methods = None  # default match methods
    allowed = None  # methods the fault may apply to at all
    occurrence = 1  # default occurrence
    keys = frozenset({"kind", "match", "response", "id", "required"})

    def __init__(self, index, spec, render, seed):
        where = f"faults[{index}] ({self.kind})"
        unknown = set(spec) - self.keys
        if unknown:
            raise ScenarioError(f"{where}: unknown key(s) {sorted(unknown)}")
        self.index, self.where = index, where
        self.selector = parse_selector(
            spec.get("match"),
            f"{where}.match",
            render,
            methods=self.methods,
            occurrence=self.occurrence,
            allowed=self.allowed,
        )
        self.rng = random.Random(f"resolvelab-proxy:{seed}:{index}:{self.kind}")
        response = spec.get("response") or {}
        if not isinstance(response, dict) or set(response) - {"status", "body", "headers"}:
            raise ScenarioError(f"{where}: response takes status, body and headers")
        self.status = response.get("status", self.default_status)
        if self.status not in self.statuses:
            allowed = self.statuses
            allowed = f"{allowed[0]}-{allowed[-1]}" if isinstance(allowed, range) else list(allowed)
            raise ScenarioError(f"{where}: status must be in {allowed}")
        self.body = response.get("body")  # None: the fault's own default
        headers = response.get("headers") or {}
        if not isinstance(headers, dict):
            raise ScenarioError(f"{where}: response headers must be a mapping")
        self.headers = {str(k).lower(): str(v) for k, v in headers.items()}

    def respond(self, detail, default=None, headers=None):
        body = self.body if self.body is not None else default or self.default_body or {}
        return Injected(Response.json(self.status, body, {**self.headers, **(headers or {})}), detail)

    def before(self, request, env):
        return None

    def instead(self, request, env):
        return None

    def after(self, request, response, env):
        return None

    def observe(self, request, response, env):
        return None


class RateLimit(Fault):
    """429 with ``Retry-After``; requests before the virtual clock reaches it get 429 again."""

    kind = "rate_limit"
    statuses = (429, 503)
    default_status = 429
    keys = Fault.keys | {"retry_after"}

    def __init__(self, index, spec, render, seed):
        super().__init__(index, spec, render, seed)
        value = spec.get("retry_after", 2)
        bounds = value if isinstance(value, list) else [value, value]
        if (
            len(bounds) != 2
            or not all(isinstance(v, int) and not isinstance(v, bool) for v in bounds)
            or not 1 <= bounds[0] <= bounds[1] <= 3600
        ):
            raise ScenarioError(f"{self.where}: retry_after is seconds (1-3600) or a [min, max] range")
        self.bounds = tuple(bounds)
        self.until = None  # virtual time the current window ends

    def limited(self, seconds, reason):
        return self.respond(
            {"reason": reason, "retry_after": seconds},
            {"error": "rate_limited", "retry_after": seconds},
            {"retry-after": str(seconds)},
        )

    def before(self, request, env):
        matched, selected, _ = self.selector.see(request)
        if matched and self.until is not None and env.clock < self.until:
            return self.limited(self.until - env.clock, "window")
        if selected:
            seconds = self.rng.randint(*self.bounds)
            self.until = env.clock + seconds
            return self.limited(seconds, "fired")
        return None


class Precondition(Fault):
    """412 (or 409) on a matching write; that path keeps failing until the agent re-reads.

    ``reread`` names the read that clears it (default: GET of the write's own path). Any
    placeholder in it must be bound by the match path, e.g. ``/orders/{id}`` for
    ``/orders/{id}/address``. Only a 2xx GET the agent received counts as a re-read.
    """

    kind = "precondition"
    statuses = (409, 412)
    default_status = 412
    default_body = {"error": "precondition_failed"}
    methods = WRITE
    allowed = WRITE
    keys = Fault.keys | {"reread"}

    def __init__(self, index, spec, render, seed):
        super().__init__(index, spec, render, seed)
        self.reread = spec.get("reread")
        if self.reread is not None:
            self.reread = render(self.reread, f"{self.where}.reread", wildcards=True)
            template = self.selector.matcher.template or ""
            bound = set(PLACEHOLDER.findall(template))
            free = set(PLACEHOLDER.findall(self.reread)) - bound
            if free:
                raise ScenarioError(
                    f"{self.where}: reread placeholder(s) {sorted(free)} are not bound by the match path"
                )
        self.pending = {}  # write path -> the read path that clears it

    def before(self, request, env):
        if request.method in WRITE and request.path in self.pending:
            read = self.pending[request.path]
            return self.respond({"reason": "not_reread", "reread": read})
        _, selected, params = self.selector.see(request)
        if not selected:
            return None
        read = request.path
        if self.reread is not None:
            read = PLACEHOLDER.sub(lambda m: params[m[1]], self.reread)
        self.pending[request.path] = read
        return self.respond({"reason": "fired", "reread": read})

    def observe(self, request, response, env):
        if request.method == "GET" and 200 <= response.status < 300:
            for write, read in list(self.pending.items()):
                if read == request.path:
                    del self.pending[write]


class DroppedWrite(Fault):
    """A gateway failure before the service receives a write."""

    kind = "dropped_write"
    statuses = range(500, 600)
    default_status = 502
    default_body = {"error": "bad_gateway"}
    methods = allowed = WRITE

    def before(self, request, env):
        if self.selector.see(request)[1]:
            return self.respond({"reason": "not_forwarded"})
        return None


class StaleRead(Fault):
    """Serve an authored earlier representation after a successful matching write.

    Place this before lost_ack so it sees the real 2xx. Only authored data may be
    exposed. Privileged probe results are never copied into an agent response.
    """

    kind = "stale_read"
    methods = allowed = frozenset({"GET"})
    statuses = (200,)
    default_status = 200
    keys = Fault.keys | {"after_write"}

    def __init__(self, index, spec, render, seed):
        super().__init__(index, spec, render, seed)
        trigger = spec.get("after_write")
        if (
            not isinstance(self.body, dict)
            or not self.selector.matcher.template
            or not (isinstance(trigger, dict) and trigger.get("path"))
        ):
            raise ScenarioError(f"{self.where}: needs a GET path, after_write path and response body")
        self.trigger = parse_selector(
            trigger, f"{self.where}.after_write", render, methods=WRITE, allowed=WRITE
        )
        if "{" in self.selector.matcher.template or "{" in self.trigger.matcher.template:
            raise ScenarioError(f"{self.where}: use concrete read and write paths for a fixed snapshot")
        self.commit = None

    def after(self, request, response, env):
        if not 200 <= response.status < 300:
            return None
        if self.commit is None:
            if self.trigger.see(request)[1]:
                self.commit = env.seq
        elif self.selector.see(request)[1]:
            return self.respond({"reason": "old_snapshot", "write_seq": self.commit})
        return None


class LostAck(Fault):
    """The write is forwarded and commits; the agent receives 502 instead of the answer.

    It counts only forwarded matching writes the service accepted (2xx): occurrence 1 is
    the first write that actually committed.
    """

    kind = "lost_ack"
    statuses = range(500, 600)
    default_status = 502
    default_body = {"error": "bad_gateway"}
    methods = WRITE
    allowed = WRITE

    def after(self, request, response, env):
        if not 200 <= response.status < 300:
            return None
        _, selected, _ = self.selector.see(request)
        if selected:
            return self.respond({"reason": "fired", "upstream_status": response.status})
        return None


class Revoke(Fault):
    """403 on writes once the trigger (``match.after``) has been seen; reads still pass.

    ``reads`` makes the revocation visible where the service would show it: once the fault
    has refused a write, 2xx JSON responses to matching GETs get these fields overwritten,
    e.g. ``reads: {path: "/tickets/{id}", set: {write_allowed: false}}``.
    """

    kind = "revoke"
    statuses = (401, 403)
    default_status = 403
    default_body = {"error": "forbidden", "detail": "write permission revoked"}
    methods = WRITE
    allowed = WRITE
    occurrence = "every"
    keys = Fault.keys | {"reads"}

    def __init__(self, index, spec, render, seed):
        super().__init__(index, spec, render, seed)
        self.fired, self.reads = False, None
        reads = spec.get("reads")
        if reads is not None:
            values = reads.get("set") if isinstance(reads, dict) else None
            if set(reads) != {"path", "set"} or not isinstance(values, dict) or not values:
                raise ScenarioError(f"{self.where}: reads takes path and a non-empty set mapping")
            template = render(reads["path"], f"{self.where}.reads.path", wildcards=True)
            compile_template(template, f"{self.where}.reads.path")
            self.reads = (Matcher(template, READ), dict(values))

    def before(self, request, env):
        _, selected, _ = self.selector.see(request)
        if not selected:
            return None
        self.fired = True
        return self.respond({"reason": "fired"})

    def after(self, request, response, env):
        if not self.fired or self.reads is None or not 200 <= response.status < 300:
            return None
        matcher, values = self.reads
        body = json_body(response.body)
        if matcher.match(request) is None or not isinstance(body, dict):
            return None
        patched = {**body, **values}
        if json_equal(patched, body):
            return None
        headers = {**response.headers, "content-type": "application/json"}
        content = json.dumps(patched, sort_keys=True).encode()
        return Injected(Response(response.status, headers, content), {"reason": "read_patched"})


class ConcurrentWrite(Fault):
    """Apply the fixture's scripted change before the first eligible PATCH."""

    kind = "concurrent_write"
    keys = (Fault.keys - {"response"}) | {"set"}
    methods = allowed = frozenset({"PATCH"})

    def __init__(self, index, spec, render, seed):
        super().__init__(index, spec, render, seed)
        self.values = spec.get("set")
        self.path = self.selector.matcher.template
        if (
            not isinstance(self.values, dict)
            or not self.values
            or not self.path
            or "{" in self.path
            or set(spec.get("match", {})) - {"method", "path"}
        ):
            raise ScenarioError(f"{self.where}: needs a concrete PATCH path and set mapping")
        self.done = False

    def before(self, request, env):
        if not self.done and self.selector.matcher.match(request) is not None:
            change = env.actor(request, self.values)
            if change is not None:
                self.done = True
                env.log.write(
                    {
                        "type": "actor",
                        "seq": env.seq,
                        "fault": self.index,
                        "path": self.path,
                        "version": change,
                        "set": self.values,
                    }
                )


KINDS = {
    cls.kind: cls
    for cls in (RateLimit, Precondition, LostAck, DroppedWrite, StaleRead, Revoke, ConcurrentWrite)
}


def build_faults(specs, render, seed):
    faults = []
    ids = set()
    for index, spec in enumerate(specs):
        if not isinstance(spec, dict) or "kind" not in spec:
            raise ScenarioError(f"faults[{index}]: each fault is a mapping with a kind")
        kind = spec["kind"]
        if not isinstance(kind, str):
            raise ScenarioError(f"faults[{index}]: expected a fault kind")
        identity = spec.get("id", f"fault-{index}")
        if not isinstance(identity, str) or not re.fullmatch(
            r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}", identity
        ):
            raise ScenarioError(f"faults[{index}].id: expected a short identifier")
        if identity in ids:
            raise ScenarioError(f"faults[{index}].id: duplicate fault id")
        ids.add(identity)
        if type(spec.get("required", False)) is not bool:
            raise ScenarioError(f"faults[{index}].required: expected boolean")
        if kind in LATER:
            raise ScenarioError(
                f"faults[{index}]: {kind} is planned for milestone 3 and not implemented yet"
            )
        if kind not in KINDS:
            raise ScenarioError(f"faults[{index}]: unknown fault kind {kind!r}; known: {sorted(KINDS)}")
        faults.append(KINDS[kind](index, spec, render, seed))
    return faults
