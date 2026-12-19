# Event-Driven Order & Inventory Saga Engine (Zero Lambda)

> **New here? Start with the [step-by-step guide](docs/STEP-BY-STEP.md)** and the **[hands-on walkthrough](docs/WALKTHROUGH.md).** The guide walks through prerequisites, setup, building each component, deploying, verifying, troubleshooting and adapting the project to your own.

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

Full detail, with Windows and macOS/Linux commands, expected output and troubleshooting, is in the [step-by-step guide](docs/STEP-BY-STEP.md). The short version:

1. Install Git and Python 3.11+ (add Docker Desktop and Terraform if the guide's prerequisites list them).
2. Clone and enter the repo: `git clone https://github.com/Maarioon/Event-Driven-Order-Inventory-Saga-Engine-Zero-Lambda.git` then `cd` into it.
3. Create and activate a virtual environment: `python -m venv .venv` then `.\.venv\Scripts\Activate.ps1` (Windows) or `source .venv/bin/activate` (macOS/Linux).
4. Install and test:

```bash
pip install -r requirements-dev.txt && python -m pytest
cd terraform && terraform init -backend=false && terraform validate
```
Deploying needs an ECR image per service; see `services/Dockerfile`.

5. Continue with *Build and understand it, step by step* in the guide to run the stack, deploy and adapt it.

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
