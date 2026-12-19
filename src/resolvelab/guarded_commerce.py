"""Optional sandbox guard. Enforce one logical operation per order, ref and verb.

The service checks its own accepted ledger, including pending rows, while holding
the same lock as commit. This requires a unique business reference per operation.
It is scoped to the lifetime of an isolated Commerce service.
"""

from .commerce import MONEY, UNDO, Commerce


class GuardedCommerce(Commerce):
    def write(self, op, body, key):
        if not self.valid(op, body) or not key or not key.strip():
            return super().write(op, body, key)
        # Maintain the underlying transport key conflict semantics.
        saved = self.keys.get((op, key))
        if saved and self.clock < saved[0] and saved[1] != body:
            return 409, {"error": "key_conflict"}
        prior = next(
            (entry for entry in self.ledger if entry["op"] == op and entry["ref"] == body["ref"]), None
        )
        if prior is None:
            return super().write(op, body, key)
        if (op in MONEY and prior["amount"] != body["amount"]) or (
            op in UNDO and prior["receipt"] != body["receipt"]
        ):
            self.note("guard", op=op, decision="conflict", receipt=prior["id"])
            return 409, {"error": "intent_conflict"}
        self.note("guard", op=op, decision=prior["state"], receipt=prior["id"])
        return (202 if prior["state"] == "pending" else 200), prior
