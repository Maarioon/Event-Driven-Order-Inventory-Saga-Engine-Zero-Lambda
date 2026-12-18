"""Controlled DLQ replay: bounded attempts, oldest first, never loops forever."""
from __future__ import annotations

MAX_REPLAYS = 2


def replay(dlq: list[dict], process, max_replays: int = MAX_REPLAYS) -> dict:
    ok, parked = [], []
    for msg in sorted(dlq, key=lambda m: m["sent_at"]):
        if msg.get("replays", 0) >= max_replays:
            parked.append(msg["id"])
            continue
        msg["replays"] = msg.get("replays", 0) + 1
        try:
            process(msg["body"])
            ok.append(msg["id"])
        except Exception:                          # still poisonous: keep it in the DLQ
            parked.append(msg["id"])
    return {"replayed": ok, "still_failing": parked}
