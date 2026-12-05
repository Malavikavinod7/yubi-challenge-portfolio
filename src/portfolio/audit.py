from __future__ import annotations

import hashlib
import json
from typing import Any


class AuditLog:
    def __init__(self):
        self.rows: list[dict[str, Any]] = []
        self.previous = "0" * 64

    def append(self, record: dict[str, Any]) -> None:
        body = {"previous": self.previous, **record}
        digest = hashlib.sha256(
            json.dumps(body, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        body["hash"] = digest
        self.rows.append(body)
        self.previous = digest

    def verify(self) -> bool:
        previous = "0" * 64
        for row in self.rows:
            body = {k: v for k, v in row.items() if k != "hash"}
            if (
                body.get("previous") != previous
                or hashlib.sha256(
                    json.dumps(body, sort_keys=True, separators=(",", ":")).encode()
                ).hexdigest()
                != row["hash"]
            ):
                return False
            previous = row["hash"]
        return True
