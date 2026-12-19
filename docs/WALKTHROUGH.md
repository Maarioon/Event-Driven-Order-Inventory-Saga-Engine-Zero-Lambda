# Hands-on walkthrough: an order saga with compensation, idempotency and a dead-letter queue

An online order touches several services (inventory, payment). There is no single database transaction across them, so what happens when stock is reserved but the payment fails? The answer is a **saga**: a sequence of local steps where every step that can be undone has a *compensating* step. This project builds that as (1) a tiny pure state machine you can test in seconds, and (2) the AWS plumbing (EventBridge, SQS, DLQs, alarms) with **zero Lambda functions** in the routing path.

Time: about 2 hours. The Python part needs only Python 3.11+. The AWS part needs Terraform 1.6+ and a lab account.

---

## The idea in one picture

```
OrderPlaced -> [inventory worker] -> InventoryReserved -> [billing worker] -> PaymentAuthorized -> CONFIRMED
                     |                                         |
              InventoryFailed -> CANCELLED             PaymentFailed -> ReleaseInventory -> InventoryReleased -> CANCELLED
```

Events travel over an **EventBridge bus**; rules route them to **SQS queues**; each queue has a **dead-letter queue** for messages that keep failing.

---

## Step 1. Run the tests

```powershell
git clone https://github.com/Maarioon/Event-Driven-Order-Inventory-Saga-Engine-Zero-Lambda.git
cd Event-Driven-Order-Inventory-Saga-Engine-Zero-Lambda
python -m venv .venv; .\.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
pytest -q
```

---

## Step 2. The state machine (`saga/engine.py`)

The engine is a pure function: `apply(order, event_type, event_id)` returns the list of **commands** to emit and mutates only the order's state. All allowed moves live in one table:

```python
TRANSITIONS = {
    (PLACED,   "InventoryReserved"): (RESERVED,  ["AuthorizePayment"]),
    (PLACED,   "InventoryFailed"):   (CANCELLED, []),
    (RESERVED, "PaymentAuthorized"): (CONFIRMED, []),
    (RESERVED, "PaymentFailed"):     (RESERVED,  ["ReleaseInventory"]),
    (RESERVED, "InventoryReleased"): (CANCELLED, []),
}
```

Three rules make it safe under at-least-once delivery: an `event_id` already seen is ignored (**idempotency**), events arriving in a terminal state (`CONFIRMED` or `CANCELLED`) are ignored, and an event that is not legal in the current state is ignored. Try it. Output below is from a real run:

```python
from saga.engine import *
o = Order("o1")
apply(o, "InventoryReserved", "e1")   # ['AuthorizePayment']   state INVENTORY_RESERVED
apply(o, "PaymentAuthorized", "e2")   # []                     state CONFIRMED
```

Duplicate delivery (the same event twice):

```python
o = Order("o2")
apply(o, "InventoryReserved", "e1")   # ['AuthorizePayment']
apply(o, "InventoryReserved", "e1")   # []   <- duplicate ignored; payment is NOT authorised twice
```

Payment fails, so the saga compensates:

```python
o = Order("o3"); apply(o, "InventoryReserved", "e1")
apply(o, "PaymentFailed", "e2")       # ['ReleaseInventory']   still INVENTORY_RESERVED
apply(o, "InventoryReleased", "e3")   # []                     state CANCELLED
```

Illegal event: `apply(Order("o4"), "PaymentAuthorized", "e1")` returns `[]` and the state stays `PLACED`. You cannot be paid for an order whose stock was never reserved.

Note the `PaymentFailed` row keeps state `RESERVED` and emits `ReleaseInventory`; the order only becomes `CANCELLED` when the release is **confirmed** by `InventoryReleased`. Cancelling before the compensation succeeded would hide a stuck reservation.

---

## Step 3. Idempotent workers (`saga/handlers.py`)

`Inventory.reserve` returns `InventoryReserved` again if the same `order_id` already has a reservation (so a redelivered message does not take stock twice), `InventoryFailed` if stock is insufficient, and `release` restores stock **once**. Real output:

```text
reserve("x","A",1) twice -> InventoryReserved InventoryReserved   stock {'A': 0}
reserve("y","A",1)       -> InventoryFailed                       stock {'A': 0}
release("x") twice       -> InventoryReleased InventoryReleased   stock {'A': 1}
```

Stock went 1 to 0 once, and back to 1 once, even though each call was made twice. In production the dictionary becomes an atomic DynamoDB conditional update or a SQL `UPDATE ... WHERE stock >= qty`, but the idempotency contract is identical.

---

## Step 4. Stalled sagas (`sweep`)

A saga can hang forever if a worker dies and nothing arrives. `sweep(orders, now, started, timeout)` cancels every non-terminal order older than the timeout and returns their IDs:

```python
a = Order("s1"); b = Order("s2", state=CONFIRMED)
sweep([a, b], 100, {"s1": 10, "s2": 10}, 60)   # ['s1']  -> a CANCELLED, b still CONFIRMED
```

Run it on a schedule (an EventBridge schedule or a worker timer). In a real system, cancelling should also emit `ReleaseInventory` so stock is not leaked; extending `sweep` to do that is a good exercise (below).

---

## Step 5. Controlled DLQ replay (`saga/replay.py`)

Messages land in a DLQ after 3 failed receives. Replaying blindly can loop forever on a poison message, so `replay`:

- processes oldest first (by `sent_at`),
- increments a `replays` counter on every attempt,
- parks (skips) anything that already hit `MAX_REPLAYS` (2),
- keeps still-failing messages in the DLQ.

Real run with one good message, one that always fails and one already at the limit:

```text
{'replayed': ['m1'], 'still_failing': ['m2', 'm3']}
replay counters after: [1, 1, 2]
```

`m1` succeeded, `m2` failed again (counter now 1), `m3` was parked untouched. A message that is still failing after the limit needs a human, which is what the alarm below is for.

---

## Step 6. The infrastructure (`terraform/main.tf`)

Read it as a pipeline:

| Resource | What it does |
|---|---|
| `aws_cloudwatch_event_bus.saga` | A custom bus `order-saga` for saga events |
| `aws_sqs_queue.q` (for `inventory` and `billing`) | One work queue per consumer; `redrive_policy` sends a message to the DLQ after **3** failed receives; server-side encryption on |
| `aws_sqs_queue.dlq` | Dead-letter queues, 14 days retention (`1209600` s) |
| `aws_cloudwatch_event_rule.route` | Pattern match on `detail-type`: inventory gets `OrderPlaced` and `PaymentFailed`; billing gets `InventoryReserved` |
| `aws_cloudwatch_event_target.to_queue` | Rule delivers straight into the queue (**no Lambda**) |
| `aws_sqs_queue_policy.q` | Lets only `events.amazonaws.com` send, and only when the source ARN is that specific rule |
| `aws_sns_topic.oncall` + email subscription | Where alarms go (`alert_email` variable, default placeholder) |
| `aws_cloudwatch_metric_alarm.dlq` | Alarm when a DLQ has more than 0 visible messages for one minute |
| `aws_dynamodb_table.orders` | On-demand table keyed by `order_id` for saga state |

`for_each` over the `consumers` set is why one block creates both queues; adding a third consumer is one entry in `locals`.

Deploy:

```powershell
cd terraform
terraform init
terraform validate
terraform plan -var "alert_email=you@yourdomain.com" -out tfplan
terraform apply tfplan
```

Confirm the SNS subscription from the email AWS sends, otherwise the alarm cannot reach you.

---

## Step 7. Send an event end to end

```powershell
aws events put-events --entries '[{"EventBusName":"order-saga","Source":"shop.orders","DetailType":"OrderPlaced","Detail":"{\"order_id\":\"o-1\",\"sku\":\"A\",\"qty\":1}"}]'
aws sqs receive-message --queue-url (aws sqs get-queue-url --queue-name inventory-queue --query QueueUrl --output text)
```

The inventory queue receives the event. Receive it three times without deleting it (each receive after the 60 second visibility timeout counts) and it moves to `inventory-dlq`, which trips the alarm and emails you. That is the whole failure path, working with no custom code. (The service container in `services/` is a stub entry point; the lesson is in the engine and the wiring.)

---

## Step 8. Exercises

1. Add a `ShippingRequested` step after `CONFIRMED`, with a compensation that cancels shipping, and extend the tests.
2. Make `sweep` return the `ReleaseInventory` commands for orders that had reserved stock.
3. Replace `Inventory.stock` with DynamoDB `UpdateItem` using `ConditionExpression: stock >= :qty`.
4. Add an `orders` write on every transition and a Query by state to build a dashboard of stuck sagas.
5. Add a second rule to archive every event to S3 (EventBridge Archive) and replay it.

## Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| Event sent, queue empty | Rule pattern does not match `detail-type` | Compare the pattern to your `DetailType` exactly |
| Event matched but not delivered | Queue policy missing or wrong rule ARN | Check `aws_sqs_queue_policy` and the rule's ARN |
| No alarm email | SNS subscription not confirmed | Click the confirmation link |
| Message processed twice | At-least-once delivery | Expected; that is why handlers and `apply` are idempotent |

## Clean up

```powershell
terraform destroy
```
