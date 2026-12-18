# Event-Driven Order & Inventory Saga Engine (Zero Lambda)

An asynchronous order saga on ECS Fargate, EventBridge and SQS, with compensating rollback, per-service dead-letter queues and replay. No Lambda anywhere.

![Architecture](docs/architecture.svg)

## Problem

A single order touches inventory, billing and shipping in separate services. Distributed two-phase commits couple them tightly, and missing compensating actions leave stock reserved when a later step fails. This project coordinates the steps with events and explicit compensations instead.

## Architecture

- The **order service** (ECS Fargate behind an ALB) validates the request, writes the order and an idempotency record to DynamoDB, and publishes `OrderPlaced` to a custom EventBridge bus.
- EventBridge rules fan domain events out to dedicated SQS queues, each with its own DLQ, so a slow consumer never blocks delivery.
- **Inventory** and **billing** workers (Fargate) poll their queues, act, and publish the next event. A failed payment publishes `PaymentFailed`, which makes inventory release the stock (`InventoryReleased`) and the order end `CANCELLED`.
- Poison messages exceed `maxReceiveCount`, land in a service DLQ, raise a CloudWatch alarm and notify on-call through SNS; they stay available for controlled replay.

| Component | Role |
|---|---|
| `saga/engine.py` | Pure state machine: event in, state + commands out. No AWS imports, fully unit tested |
| `saga/handlers.py` | Inventory and billing handlers with idempotent stock reservation |
| `saga/replay.py` | DLQ inspection and replay with a bounded retry counter |
| `terraform/` | EventBridge bus and rules, queues + DLQs, alarms, SNS, order table |
| `services/` | Container entry points for order, inventory and billing workers |

## Operational challenges and how this design handles them

| Challenge | Approach |
|---|---|
| Duplicate events | Handlers record `(order_id, event_type)` and ignore repeats; order creation uses an idempotency key |
| Out-of-order events | The state machine only accepts legal transitions and ignores stale ones |
| Stuck reservations | `PaymentFailed` always triggers `InventoryReleased`; a timeout sweeper cancels stalled sagas |
| Poison pills | `maxReceiveCount` 3, per-service DLQ, alarm on `ApproximateNumberOfMessagesVisible > 0` |
| No Lambda | Everything runs as long-lived containers polling SQS |

## Getting started

```bash
pip install -r requirements-dev.txt && python -m pytest
cd terraform && terraform init -backend=false && terraform validate
```
Deploying needs an ECR image per service; see `services/Dockerfile`.

## How to prove it works

- `python -m pytest` replays the happy path, payment failure and duplicate delivery against the state machine.
- `terraform validate` checks the infrastructure definition.
- On a live deploy: publish a poison message and confirm it reaches the DLQ and raises the alarm.

## Layout

```
saga/        state machine, handlers, replay
services/    container entry points
terraform/   bus, queues, alarms, order table
tests/
```

## License

MIT
