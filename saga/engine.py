"""Order saga state machine. Pure: (state, event) -> (new state, commands)."""
from __future__ import annotations

from dataclasses import dataclass, field

PLACED, RESERVED, CONFIRMED, CANCELLED = "PLACED", "INVENTORY_RESERVED", "CONFIRMED", "CANCELLED"
TERMINAL = {CONFIRMED, CANCELLED}

# (current state, event) -> (next state, commands to emit)
TRANSITIONS = {
    (PLACED, "InventoryReserved"): (RESERVED, ["AuthorizePayment"]),
    (PLACED, "InventoryFailed"): (CANCELLED, []),
    (RESERVED, "PaymentAuthorized"): (CONFIRMED, []),
    (RESERVED, "PaymentFailed"): (RESERVED, ["ReleaseInventory"]),
    (RESERVED, "InventoryReleased"): (CANCELLED, []),
}


@dataclass
class Order:
    order_id: str
    state: str = PLACED
    seen: set = field(default_factory=set)


def apply(order: Order, event_type: str, event_id: str) -> list[str]:
    """Apply one event. Duplicates and illegal/stale events are ignored and return no commands."""
    if event_id in order.seen or order.state in TERMINAL:
        return []
    nxt = TRANSITIONS.get((order.state, event_type))
    if nxt is None:
        return []
    order.seen.add(event_id)
    order.state, commands = nxt
    return list(commands)


def sweep(orders: list[Order], now: float, started: dict[str, float], timeout: float) -> list[str]:
    """Cancel sagas that are neither confirmed nor cancelled after `timeout` seconds; returns cancelled ids."""
    stalled = []
    for o in orders:
        if o.state not in TERMINAL and now - started[o.order_id] > timeout:
            o.state = CANCELLED
            stalled.append(o.order_id)
    return stalled
