from saga.engine import CANCELLED, CONFIRMED, Order, apply, sweep
from saga.handlers import Inventory
from saga.replay import replay


def test_happy_path():
    o = Order("o1")
    assert apply(o, "InventoryReserved", "e1") == ["AuthorizePayment"]
    assert apply(o, "PaymentAuthorized", "e2") == []
    assert o.state == CONFIRMED


def test_payment_failure_compensates_then_cancels():
    o = Order("o1")
    apply(o, "InventoryReserved", "e1")
    assert apply(o, "PaymentFailed", "e2") == ["ReleaseInventory"]
    apply(o, "InventoryReleased", "e3")
    assert o.state == CANCELLED


def test_duplicate_and_stale_events_ignored():
    o = Order("o1")
    apply(o, "InventoryReserved", "e1")
    assert apply(o, "InventoryReserved", "e1") == []          # duplicate delivery
    apply(o, "PaymentAuthorized", "e2")
    assert apply(o, "PaymentFailed", "e3") == [] and o.state == CONFIRMED   # late event after terminal state


def test_inventory_reserve_release_is_idempotent():
    inv = Inventory({"sku": 5})
    assert inv.reserve("o1", "sku", 2) == "InventoryReserved"
    inv.reserve("o1", "sku", 2)
    assert inv.stock["sku"] == 3
    inv.release("o1"); inv.release("o1")
    assert inv.stock["sku"] == 5
    assert inv.reserve("o2", "sku", 99) == "InventoryFailed"


def test_sweeper_cancels_stalled_only():
    a, b = Order("a"), Order("b", state=CONFIRMED)
    assert sweep([a, b], now=1000, started={"a": 0, "b": 0}, timeout=300) == ["a"]
    assert a.state == CANCELLED and b.state == CONFIRMED


def test_replay_is_bounded():
    calls = []

    def process(body):
        calls.append(body)
        if body == "poison":
            raise ValueError

    dlq = [{"id": "1", "sent_at": 1, "body": "ok"}, {"id": "2", "sent_at": 2, "body": "poison"}]
    r = replay(dlq, process)
    assert r == {"replayed": ["1"], "still_failing": ["2"]}
    replay(dlq, process)
    r3 = replay(dlq, process)
    assert "2" in r3["still_failing"] and calls.count("poison") == 2     # third attempt is parked, not retried
