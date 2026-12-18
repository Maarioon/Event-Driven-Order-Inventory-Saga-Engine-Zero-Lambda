"""Worker handlers. Stock is a dict here; in production it is an atomic DynamoDB/Aurora update."""
from __future__ import annotations


class Inventory:
    def __init__(self, stock: dict[str, int]):
        self.stock = dict(stock)
        self.reservations: dict[str, tuple[str, int]] = {}

    def reserve(self, order_id: str, sku: str, qty: int) -> str:
        if order_id in self.reservations:          # idempotent redelivery
            return "InventoryReserved"
        if self.stock.get(sku, 0) < qty:
            return "InventoryFailed"
        self.stock[sku] -= qty
        self.reservations[order_id] = (sku, qty)
        return "InventoryReserved"

    def release(self, order_id: str) -> str:
        res = self.reservations.pop(order_id, None)
        if res:                                    # releasing twice must not double-restock
            self.stock[res[0]] += res[1]
        return "InventoryReleased"
