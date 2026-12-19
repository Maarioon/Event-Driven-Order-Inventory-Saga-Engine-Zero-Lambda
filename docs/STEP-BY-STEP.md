# Event-Driven Order & Inventory Saga Engine (Zero Lambda): step-by-step guide

> Follow this document from top to bottom and you will have the whole project running on your own machine, understand every moving part, and know exactly what to change to build your own version. Commands are given for **Windows PowerShell** and for **macOS / Linux (bash)** wherever they differ.

## Contents

1. [What you are building](#what-you-are-building)
2. [Prerequisites](#prerequisites)
3. [Get the code](#get-the-code)
4. [Project map: what every file is for](#project-map-what-every-file-is-for)
5. [Set up your local environment](#set-up-your-local-environment)
6. [Build and understand it, step by step](#build-and-understand-it-step-by-step)
7. [Deploy the infrastructure](#deploy-the-infrastructure)
8. [Verify it works](#verify-it-works)
9. [How the CI pipeline protects you](#how-the-ci-pipeline-protects-you)
10. [Make it your own](#make-it-your-own)
11. [Troubleshooting](#troubleshooting)
12. [Clean up](#clean-up)
13. [Further reading](#further-reading)

## What you are building

An asynchronous order saga on ECS Fargate, EventBridge and SQS, with compensating rollback, per-service dead-letter queues and replay. No Lambda anywhere.

**The problem it solves.** A single order touches inventory, billing and shipping in separate services. Distributed two-phase commits couple them tightly, and missing compensating actions leave stock reserved when a later step fails. This project coordinates the steps with events and explicit compensations instead.

![Architecture](architecture.svg)

*Figure 1: the architecture you will assemble. The same diagram, with a written walkthrough of every box and arrow, is in [architecture.md](architecture.md).*

| | |
|---|---|
| Difficulty | Intermediate |
| Time to reproduce | 3 to 5 hours including cloud deployment |
| What you need | Git, Python 3.11+, Terraform 1.5+, AWS CLI v2, Docker Desktop (with Compose v2) |
| Cloud cost | Deploying the Terraform creates billable AWS resources; see [Clean up](#clean-up). Running the tests costs nothing. |

**How much has been verified.** The unit tests pass (6 tests on the last run). `terraform validate` passes for the Terraform in this repo, but it has **not** been applied to a real AWS account by the author, so read the plan carefully before you apply. Anything not listed here is a design described in the documentation rather than something measured.

## Prerequisites

Install each tool below, then run its check command. Every check should print a version number rather than an error.

| Tool | Windows (PowerShell) | macOS (Homebrew) | Check |
|---|---|---|---|
| Git | `winget install --id Git.Git -e` | `brew install git` | `git --version` |
| Python 3.12+ | `winget install --id Python.Python.3.12 -e` | `brew install python@3.12` | `python --version` |
| Terraform 1.6.0+ | `winget install --id Hashicorp.Terraform -e` | `brew install hashicorp/tap/terraform` | `terraform version` |
| AWS CLI v2 | `winget install --id Amazon.AWSCLI -e` | `brew install awscli` | `aws --version` |
| Docker Desktop (with Compose v2) | `winget install --id Docker.DockerDesktop -e` | `brew install --cask docker` | `docker compose version` |

On Linux use your package manager (`apt`, `dnf`, ...) or the vendor's download page for the same tools.

**An AWS account** is also required for the deployment steps. Create one at <https://aws.amazon.com>, then create an IAM user or SSO profile for yourself (do not use the root user for daily work), and configure it:

```bash
aws configure sso        # recommended: short-lived credentials
# or: aws configure         # access key + secret for an IAM user
aws sts get-caller-identity   # prints the account you are about to change
```
Always run that last command before `terraform apply`. It prints the account ID and ARN that Terraform will act on. **Never paste that account ID into a public repository, issue or screenshot.**

## Get the code

```bash
git clone https://github.com/Maarioon/Event-Driven-Order-Inventory-Saga-Engine-Zero-Lambda.git
cd Event-Driven-Order-Inventory-Saga-Engine-Zero-Lambda
```
Look around before you run anything:

```bash
ls            # macOS / Linux
dir           # Windows
```
## Project map: what every file is for

| Path | What it is |
|---|---|
| `.editorconfig` | Editor formatting rules |
| `.github/workflows/ci.yml` | GitHub Actions pipeline (lint, test, validate on every push and pull request) |
| `.gitignore` | Files Git must never track (virtualenvs, state, secrets) |
| `LICENSE` | MIT license |
| `README.md` | Project overview |
| `conftest.py` | pytest configuration so tests can import the project from the repo root |
| `docs/architecture.md` | Documentation |
| `docs/architecture.svg` | Architecture diagram (vector) |
| `requirements-dev.txt` | Python dependencies |
| `saga/__init__.py` | Package marker |
| `saga/engine.py` | Order saga state machine. |
| `saga/handlers.py` | Worker handlers. |
| `saga/replay.py` | Controlled DLQ replay: bounded attempts, oldest first, never loops forever. |
| `services/Dockerfile` | Container image build |
| `terraform/.terraform.lock.hcl` | Pinned provider checksums (commit this file) |
| `terraform/main.tf` | Terraform configuration (10 resources, 2 variables) |
| `terraform/versions.tf` | Terraform and provider version pins |
| `tests/__init__.py` | Package marker |
| `tests/test_saga.py` | Unit tests (6 test functions) |

## Set up your local environment

**Step 1. Create an isolated Python environment** so this project's packages do not mix with anything else on your machine.

Windows PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```
If PowerShell refuses to run the script, run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once and retry.

macOS / Linux:

```bash
python3 -m venv .venv
source .venv/bin/activate
```
Your prompt now starts with `(.venv)`. Everything you install from here stays inside this folder.

**Step 2. Install the dependencies.**

```bash
pip install -r requirements-dev.txt
```
`requirements-dev.txt` lists exactly what is needed:

```text
pytest>=8
```
**Step 3. Run the tests.** This is the quickest way to prove your environment is correct.

```bash
python -m pytest -v
```
What you should see: every test line ending in `PASSED`, and a final summary like:

```text
6 passed, 1 warning in 0.07s
```
## Build and understand it, step by step

This is the heart of the guide. Each step explains **what** you are building, **why** it is designed that way, and shows the real code from this repository so you can copy the approach for your own project.

### Step 1. The order service (ECS Fargate behind an ALB) validates the request, writes the order...

**What and why.** The **order service** (ECS Fargate behind an ALB) validates the request, writes the order and an idempotency record to DynamoDB, and publishes `OrderPlaced` to a custom EventBridge bus.

**Implemented in Terraform.** This step is infrastructure, so it is built by these resources (see the full variable and resource tables in [Deploy the infrastructure](#deploy-the-infrastructure)):

| Resource | Name | Purpose |
|---|---|---|
| `aws_dynamodb_table` | `orders` | DynamoDB table |

To build this step yourself: copy the resource blocks into your own `.tf` file, change the names, run `terraform validate`, then `terraform plan` and read the plan before applying.

**Checkpoint 1.** Re-read the files above and confirm you can explain what each one does before moving on. If a test fails, the failure message names the exact function and the expected value.

### Step 2. EventBridge rules fan domain events out to dedicated SQS queues, each with its own...

**What and why.** EventBridge rules fan domain events out to dedicated SQS queues, each with its own DLQ, so a slow consumer never blocks delivery.

**Implemented in Terraform.** This step is infrastructure, so it is built by these resources (see the full variable and resource tables in [Deploy the infrastructure](#deploy-the-infrastructure)):

| Resource | Name | Purpose |
|---|---|---|
| `aws_sqs_queue` | `dlq` | SQS queue (message buffer, usually with a dead-letter queue) |
| `aws_sqs_queue` | `q` | SQS queue (message buffer, usually with a dead-letter queue) |
| `aws_sqs_queue_policy` | `q` | Supporting resource; see the file |

To build this step yourself: copy the resource blocks into your own `.tf` file, change the names, run `terraform validate`, then `terraform plan` and read the plan before applying.

**Checkpoint 2.** Re-read the files above and confirm you can explain what each one does before moving on. If a test fails, the failure message names the exact function and the expected value.

### Step 3. Inventory and billing workers (Fargate) poll their queues, act, and publish the next...

**What and why.** **Inventory** and **billing** workers (Fargate) poll their queues, act, and publish the next event. A failed payment publishes `PaymentFailed`, which makes inventory release the stock (`InventoryReleased`) and the order end `CANCELLED`.

**Implemented in Terraform.** This step is infrastructure, so it is built by these resources (see the full variable and resource tables in [Deploy the infrastructure](#deploy-the-infrastructure)):

| Resource | Name | Purpose |
|---|---|---|
| `aws_sqs_queue` | `dlq` | SQS queue (message buffer, usually with a dead-letter queue) |
| `aws_sqs_queue` | `q` | SQS queue (message buffer, usually with a dead-letter queue) |
| `aws_sqs_queue_policy` | `q` | Supporting resource; see the file |

To build this step yourself: copy the resource blocks into your own `.tf` file, change the names, run `terraform validate`, then `terraform plan` and read the plan before applying.

**Checkpoint 3.** Re-read the files above and confirm you can explain what each one does before moving on. If a test fails, the failure message names the exact function and the expected value.

### Step 4. Poison messages exceed maxReceiveCount, land in a service DLQ, raise a CloudWatch...

**What and why.** Poison messages exceed `maxReceiveCount`, land in a service DLQ, raise a CloudWatch alarm and notify on-call through SNS; they stay available for controlled replay.

**Implemented in Terraform.** This step is infrastructure, so it is built by these resources (see the full variable and resource tables in [Deploy the infrastructure](#deploy-the-infrastructure)):

| Resource | Name | Purpose |
|---|---|---|
| `aws_cloudwatch_event_bus` | `saga` | Custom EventBridge event bus |
| `aws_sqs_queue` | `dlq` | SQS queue (message buffer, usually with a dead-letter queue) |
| `aws_sqs_queue` | `q` | SQS queue (message buffer, usually with a dead-letter queue) |
| `aws_cloudwatch_event_rule` | `route` | EventBridge rule that matches events or runs on a schedule |
| `aws_cloudwatch_event_target` | `to_queue` | Target (queue, function, bus) an EventBridge rule delivers to |
| `aws_sqs_queue_policy` | `q` | Supporting resource; see the file |
| `aws_sns_topic` | `oncall` | SNS topic for fan-out notifications |
| `aws_sns_topic_subscription` | `email` | Subscription that delivers a topic's messages |
| `aws_cloudwatch_metric_alarm` | `dlq` | CloudWatch alarm on a metric |

To build this step yourself: copy the resource blocks into your own `.tf` file, change the names, run `terraform validate`, then `terraform plan` and read the plan before applying.

**Checkpoint 4.** Re-read the files above and confirm you can explain what each one does before moving on. If a test fails, the failure message names the exact function and the expected value.

### Step 5. Supporting files that wire the pieces together

**What and why.** Supporting files that wire the pieces together

**Files for this step:** `saga/engine.py`, `saga/handlers.py`, `saga/replay.py`, `services/Dockerfile`

`saga/engine.py` explained: Order saga state machine. Pure: (state, event) -> (new state, commands).

| Name | Kind | Signature | Notes |
|---|---|---|---|
| `Order` | class | `` | see source |
| `apply` | def | `(order: Order, event_type: str, event_id: str) -> list[str]` | Apply one event. |
| `sweep` | def | `(orders: list[Order], now: float, started: dict[str, float], timeout: float) -> list[str]` | Cancel sagas that are neither confirmed nor cancelled after `timeout` seconds; returns cancelled ids. |

**Reading guide.** Read the code in this order; each entry says what the function takes, what it decides, what it calls and what it gives back, so you can follow the logic before reading the lines.

- `apply` (line 26): Apply one event. Duplicates and illegal/stale events are ignored and return no commands.
  - **Takes** `order` (`Order`), `event_type` (`str`), `event_id` (`str`)
  - **Decides on** `event_id in order.seen or order.state in TERMINAL`; `nxt is None`
  - **Returns** `list(commands)`; `[]`
- `sweep` (line 38): Cancel sagas that are neither confirmed nor cancelled after `timeout` seconds; returns cancelled ids.
  - **Takes** `orders` (`list[Order]`), `now` (`float`), `started` (`dict[str, float]`), `timeout` (`float`)
  - **Decides on** `o.state not in TERMINAL and now - started[o.order_id] > timeout`
  - **Returns** `stalled`

<details>
<summary><code>saga/engine.py</code> (45 lines) &mdash; click to read the full file</summary>

```python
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
```

</details>

`saga/handlers.py` explained: Worker handlers. Stock is a dict here; in production it is an atomic DynamoDB/Aurora update.

| Name | Kind | Signature | Notes |
|---|---|---|---|
| `Inventory` | class | `` | Methods: `reserve`, `release` |

**Reading guide.** Read the code in this order; each entry says what the function takes, what it decides, what it calls and what it gives back, so you can follow the logic before reading the lines.

- `Inventory.__init__` (line 6)
  - **Takes** `stock` (`dict[str, int]`)
  - **Updates state** `self.stock`, `self.reservations`
- `Inventory.reserve` (line 10)
  - **Takes** `order_id` (`str`), `sku` (`str`), `qty` (`int`)
  - **Decides on** `order_id in self.reservations`; `self.stock.get(sku, 0) < qty`
  - **Returns** `'InventoryReserved'`; `'InventoryFailed'`
- `Inventory.release` (line 19)
  - **Takes** `order_id` (`str`)
  - **Decides on** `res`
  - **Calls** `pop`
  - **Returns** `'InventoryReleased'`

<details>
<summary><code>saga/handlers.py</code> (23 lines) &mdash; click to read the full file</summary>

```python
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
```

</details>

`saga/replay.py` explained: Controlled DLQ replay: bounded attempts, oldest first, never loops forever.

| Name | Kind | Signature | Notes |
|---|---|---|---|
| `replay` | def | `(dlq: list[dict], process, max_replays: int=MAX_REPLAYS) -> dict` | see source |

**Reading guide.** Read the code in this order; each entry says what the function takes, what it decides, what it calls and what it gives back, so you can follow the logic before reading the lines.

- `replay` (line 7)
  - **Takes** `dlq` (`list[dict]`), `process`, `max_replays` (`int`)
  - **Decides on** `msg.get('replays', 0) >= max_replays`
  - **Calls** `process`
  - **Returns** `{'replayed': ok, 'still_failing': parked}`

<details>
<summary><code>saga/replay.py</code> (19 lines) &mdash; click to read the full file</summary>

```python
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
```

</details>

<details>
<summary><code>services/Dockerfile</code> (6 lines) &mdash; click to read the full file</summary>

```
FROM python:3.12-slim
RUN useradd -r -u 10001 app
WORKDIR /app
COPY saga ./saga
USER 10001
CMD ["python", "-m", "saga.engine"]
```

</details>

**Checkpoint 5.** Run `python -m pytest -v` again; the tests that exercise these files must still pass. If a test fails, the failure message names the exact function and the expected value.

## Deploy the infrastructure

> **Read this first.** The commands below create real AWS resources in your account, and some of them cost money while they exist. `terraform plan` is free and changes nothing, so always run it and read it before `apply`. When you finish experimenting run `terraform destroy` (see [Clean up](#clean-up)).

### Terraform root: `terraform`

Files: `main.tf`, `versions.tf`. Providers: aws.

**Variables you can set**

| Variable | Type | Default | Meaning |
|---|---|---|---|
| `region` | `string` | `"us-east-1"` | see the file |
| `alert_email` | `string` | `"oncall@example.com"` | see the file |

**Resources it creates and why each exists**

| Resource | Name | Purpose |
|---|---|---|
| `aws_cloudwatch_event_bus` | `saga` | Custom EventBridge event bus |
| `aws_sqs_queue` | `dlq` | SQS queue (message buffer, usually with a dead-letter queue) |
| `aws_sqs_queue` | `q` | SQS queue (message buffer, usually with a dead-letter queue) |
| `aws_cloudwatch_event_rule` | `route` | EventBridge rule that matches events or runs on a schedule |
| `aws_cloudwatch_event_target` | `to_queue` | Target (queue, function, bus) an EventBridge rule delivers to |
| `aws_sqs_queue_policy` | `q` | Supporting resource; see the file |
| `aws_sns_topic` | `oncall` | SNS topic for fan-out notifications |
| `aws_sns_topic_subscription` | `email` | Subscription that delivers a topic's messages |
| `aws_cloudwatch_metric_alarm` | `dlq` | CloudWatch alarm on a metric |
| `aws_dynamodb_table` | `orders` | DynamoDB table |

**Step 1. Move into the folder and download the providers**

```bash
cd terraform
terraform init
```
`init` downloads the provider plugins and prepares the working directory. It is safe to run repeatedly.

**Step 2. Format and validate** (catches typos and wrong argument names without touching AWS)

```bash
terraform fmt -check
terraform validate
```
You should see `Success! The configuration is valid.`

**Step 3. (Optional) override variables.** Create `terraform.tfvars` next to the `.tf` files. It is git-ignored, so values stay private:

```hcl
region = "us-east-1"
alert_email = "oncall@example.com"
```
**Step 4. Preview the changes**

```bash
terraform plan -out tfplan
```
Read the list. `+` means create, `~` update in place, `-` destroy. On a first run you should see only `+` lines. If you see anything you do not understand, stop and ask before continuing.

**Step 5. Apply exactly the plan you reviewed**

```bash
terraform apply tfplan
```
**Step 6. Confirm the result**

```bash
terraform output
terraform state list
```
<details>
<summary><code>terraform/main.tf</code> (120 lines) &mdash; click to read the full file</summary>

```hcl
provider "aws" {
  region = var.region
}

variable "region" {
  type    = string
  default = "us-east-1"
}

variable "alert_email" {
  type    = string
  default = "oncall@example.com"
}

locals {
  consumers = toset(["inventory", "billing"])
  events = {
    inventory = ["OrderPlaced", "PaymentFailed"]
    billing   = ["InventoryReserved"]
  }
}

resource "aws_cloudwatch_event_bus" "saga" {
  name = "order-saga"
}

resource "aws_sqs_queue" "dlq" {
  for_each                  = local.consumers
  name                      = "${each.key}-dlq"
  message_retention_seconds = 1209600
  sqs_managed_sse_enabled   = true
}

resource "aws_sqs_queue" "q" {
  for_each                   = local.consumers
  name                       = "${each.key}-queue"
  visibility_timeout_seconds = 60
  sqs_managed_sse_enabled    = true
  redrive_policy = jsonencode({
    deadLetterTargetArn = aws_sqs_queue.dlq[each.key].arn
    maxReceiveCount     = 3
  })
}

resource "aws_cloudwatch_event_rule" "route" {
  for_each       = local.consumers
  name           = "route-to-${each.key}"
  event_bus_name = aws_cloudwatch_event_bus.saga.name
  event_pattern  = jsonencode({ "detail-type" = local.events[each.key] })
}

resource "aws_cloudwatch_event_target" "to_queue" {
  for_each       = local.consumers
  rule           = aws_cloudwatch_event_rule.route[each.key].name
  event_bus_name = aws_cloudwatch_event_bus.saga.name
  arn            = aws_sqs_queue.q[each.key].arn
}

data "aws_iam_policy_document" "allow_eventbridge" {
  for_each = local.consumers
  statement {
    actions   = ["sqs:SendMessage"]
    resources = [aws_sqs_queue.q[each.key].arn]
    principals {
      type        = "Service"
      identifiers = ["events.amazonaws.com"]
    }
    condition {
      test     = "ArnEquals"
      variable = "aws:SourceArn"
      values   = [aws_cloudwatch_event_rule.route[each.key].arn]
    }
  }
}

resource "aws_sqs_queue_policy" "q" {
  for_each  = local.consumers
  queue_url = aws_sqs_queue.q[each.key].id
  policy    = data.aws_iam_policy_document.allow_eventbridge[each.key].json
}

resource "aws_sns_topic" "oncall" {
  name = "saga-oncall"
}

resource "aws_sns_topic_subscription" "email" {
  topic_arn = aws_sns_topic.oncall.arn
  protocol  = "email"
  endpoint  = var.alert_email
}

resource "aws_cloudwatch_metric_alarm" "dlq" {
  for_each            = local.consumers
  alarm_name          = "${each.key}-dlq-not-empty"
  namespace           = "AWS/SQS"
  metric_name         = "ApproximateNumberOfMessagesVisible"
  dimensions          = { QueueName = aws_sqs_queue.dlq[each.key].name }
  statistic           = "Maximum"
  period              = 60
  evaluation_periods  = 1
  threshold           = 0
  comparison_operator = "GreaterThanThreshold"
  alarm_actions       = [aws_sns_topic.oncall.arn]
}

resource "aws_dynamodb_table" "orders" {
  name         = "orders"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "order_id"
  attribute {
    name = "order_id"
    type = "S"
  }
  point_in_time_recovery {
    enabled = true
  }
  server_side_encryption {
    enabled = true
  }
}
```

</details>

<details>
<summary><code>terraform/versions.tf</code> (9 lines) &mdash; click to read the full file</summary>

```hcl
terraform {
  required_version = ">= 1.6.0"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.60"
    }
  }
}
```

</details>

## Verify it works

The tests are the executable specification of the behaviour. Run them all, then one file or one test while you work:

```bash
python -m pytest -v
python -m pytest tests/ -k <word-in-test-name> -v
```
| Test file | Test | What it proves |
|---|---|---|
| `tests/test_saga.py` | `test_happy_path` | Happy path. |
| `tests/test_saga.py` | `test_payment_failure_compensates_then_cancels` | Payment failure compensates then cancels. |
| `tests/test_saga.py` | `test_duplicate_and_stale_events_ignored` | Duplicate and stale events ignored. |
| `tests/test_saga.py` | `test_inventory_reserve_release_is_idempotent` | Inventory reserve release is idempotent. |
| `tests/test_saga.py` | `test_sweeper_cancels_stalled_only` | Sweeper cancels stalled only. |
| `tests/test_saga.py` | `test_replay_is_bounded` | Replay is bounded. |

To see that a test genuinely protects behaviour, break the code on purpose (for example change a threshold constant), run the tests, watch the matching test fail with a clear message, then undo the change.

**Further checks suggested by the project:**

- `python -m pytest` replays the happy path, payment failure and duplicate delivery against the state machine.
- `terraform validate` checks the infrastructure definition.
- On a live deploy: publish a poison message and confirm it reaches the DLQ and raises the alarm.

## How the CI pipeline protects you

`.github/workflows/ci.yml` runs automatically on every push and pull request on GitHub, so nobody can merge code that breaks the checks. Its steps, in order:


Open the **Actions** tab of your fork to watch it run. A red cross means a step failed; click it to read the log, fix the cause locally with the same command, and push again.

<details>
<summary><code>.github/workflows/ci.yml</code> (28 lines) &mdash; click to read the full file</summary>

```yaml
name: ci
on:
  pull_request:
  push:
    branches: [main]

permissions:
  contents: read

jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with: { python-version: "3.12", cache: pip }
      - run: pip install -r requirements-dev.txt
      - run: python -m pytest -q

  terraform:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: hashicorp/setup-terraform@v3
        with: { terraform_version: 1.9.8 }
      - run: terraform -chdir=terraform fmt -check -recursive
      - run: terraform -chdir=terraform init -backend=false -input=false
      - run: terraform -chdir=terraform validate
```

</details>

## Make it your own

Follow this checklist to turn the project into your own, not a copy of mine:

1. **Fork or copy.** Click *Fork* on GitHub (or `git clone` then delete `.git` and run `git init`) so history starts clean.
2. **Rename identifiers.** Search for the project's resource and package names and replace them with yours: `git grep -n "<old-name>"`.
3. **Set your own values.** Put your region, domain names and sizing in `terraform.tfvars`; nothing account-specific is committed. Never commit state files or credentials.
4. **Change one resource at a time.** Edit a `.tf` file, run `terraform plan`, read the diff, apply, and commit. Small steps are easy to roll back.
5. **Keep the tests green.** They are your safety net when you change thresholds, schemas or rules.
6. **Update the diagram** in `docs/architecture.svg` and the notes in `docs/architecture.md` whenever the design changes, so the documentation stays true.
7. **Never commit secrets or account IDs.** Use environment variables or a secret manager; `.gitignore` already excludes common secret files.

### Design decisions you should understand before changing anything

| Challenge | Approach |
|---|---|
| Duplicate events | Handlers record `(order_id, event_type)` and ignore repeats; order creation uses an idempotency key |
| Out-of-order events | The state machine only accepts legal transitions and ignores stale ones |
| Stuck reservations | `PaymentFailed` always triggers `InventoryReleased`; a timeout sweeper cancels stalled sagas |
| Poison pills | `maxReceiveCount` 3, per-service DLQ, alarm on `ApproximateNumberOfMessagesVisible > 0` |
| No Lambda | Everything runs as long-lived containers polling SQS |

## Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| `python` is not recognized | Python not on PATH | Reinstall and tick *Add python.exe to PATH*; or use `py` on Windows |
| `ModuleNotFoundError` when running tests | Virtual environment not active or dependencies not installed | Activate `.venv`, then re-run the install command |
| PowerShell: *running scripts is disabled* | Execution policy | `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` |
| `pytest` collects 0 tests | Wrong directory | Run it from the repository root, where `conftest.py` lives |
| `Error: No valid credential sources found` | AWS credentials missing or expired | `aws sso login` or `aws configure`, then `aws sts get-caller-identity` |
| `AccessDenied` during apply | The IAM identity lacks permission | Attach the permissions the failing service needs; the message names the action |
| `BucketAlreadyExists` / name taken | S3 and some other names are global | Add a unique suffix variable to the name |
| `Error acquiring the state lock` | A previous run was interrupted | Confirm nobody else is running, then `terraform force-unlock <ID>` |
| Plan wants to destroy something unexpectedly | Resource renamed or moved | Use `terraform state mv` or a `moved` block instead of recreating |
| Provider download fails (`PROTOCOL_ERROR`, timeout) | Flaky network | Re-run `terraform init`; set `TF_PLUGIN_CACHE_DIR` to cache providers |
| `Cannot connect to the Docker daemon` | Docker Desktop not running | Start it and wait for the whale icon to settle |
| Port already allocated | Another program uses the port | Stop it or change the left side of the port mapping |
| Container keeps restarting | Dependency not ready or bad config | `docker compose logs <service>` |

## Clean up

Destroy cloud resources as soon as you finish so they stop costing money:

```bash
terraform destroy
```
Review the list, type `yes`, and wait. Afterwards check the AWS console (or `terraform state list`, which should be empty). Some resources such as KMS keys are scheduled for deletion after a waiting period; that is normal.

Leave the Python environment with `deactivate` and delete the `.venv` folder when you no longer need it.

## Further reading

- [Terraform AWS provider docs](https://registry.terraform.io/providers/hashicorp/aws/latest/docs)
- [pytest documentation](https://docs.pytest.org/)
- [AWS documentation](https://docs.aws.amazon.com/)
- [GitHub Actions documentation](https://docs.github.com/actions)

- Architecture write-up for this repo: [architecture.md](architecture.md)

