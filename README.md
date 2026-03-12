# Bank Account Management System
## Event Sourcing + CQRS Architecture

A fully functional bank account management REST API built with **Python/FastAPI**, **PostgreSQL**, and **Docker**, implementing **Event Sourcing** and **CQRS** architectural patterns.

---

## Architecture Overview

```
┌─────────────────────────────────────────────────────────┐
│                        REST API                         │
├──────────────────────┬──────────────────────────────────┤
│   COMMAND SIDE       │         QUERY SIDE               │
│  (Write Model)       │       (Read Model)               │
├──────────────────────┼──────────────────────────────────┤
│  Command Handlers    │      Query Handlers              │
│  Domain Aggregate    │      Projection Tables           │
│  Event Store         │      account_summaries           │
│  (events table)      │      transaction_history         │
└──────────────────────┴──────────────────────────────────┘
              │                      ▲
              └──── Projections ─────┘
```

### Key Patterns

- **Event Sourcing**: All state changes are stored as immutable events in the `events` table. The current state of any account is derived by replaying its event stream.
- **CQRS**: The write side (commands) appends events to the event store. The read side (queries) reads from optimized projection tables (`account_summaries`, `transaction_history`).
- **Snapshotting**: After every 50 events for an account, a snapshot is saved to avoid replaying the full event history on each load.
- **Projections**: After each command, events are synchronously projected onto the read model. A full rebuild endpoint is also available.
- **Idempotency**: Duplicate `transactionId` values in deposits/withdrawals are detected and ignored.

---

## Quick Start

### Prerequisites
- Docker & Docker Compose

### 1. Clone and configure

```bash
git clone <repo-url>
cd bank-system
cp .env.example .env
```

### 2. Start services

```bash
docker-compose up --build
```

The API will be available at `http://localhost:8080`.

### 3. Health check

```bash
curl http://localhost:8080/health
```

---

## Environment Variables

See `.env.example`:

```env
API_PORT=8080
DATABASE_URL=postgresql://user:password@db:5432/bank_db
DB_USER=user
DB_PASSWORD=password
DB_NAME=bank_db
```

---

## API Reference

### Command Endpoints (Write Side)

| Method | Endpoint | Description |
|--------|----------|-------------|
| POST | `/api/accounts` | Create a new bank account |
| POST | `/api/accounts/{id}/deposit` | Deposit money |
| POST | `/api/accounts/{id}/withdraw` | Withdraw money |
| POST | `/api/accounts/{id}/close` | Close account |

### Query Endpoints (Read Side)

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/api/accounts/{id}` | Get account summary |
| GET | `/api/accounts/{id}/events` | Get full event stream |
| GET | `/api/accounts/{id}/balance-at/{timestamp}` | Time-travel query |
| GET | `/api/accounts/{id}/transactions` | Paginated transaction history |

### Projection Endpoints

| Method | Endpoint | Description |
|--------|----------|-------------|
| POST | `/api/projections/rebuild` | Rebuild all projections from event store |
| GET | `/api/projections/status` | Projection lag status |

---

## Example Requests

### Create Account
```bash
curl -X POST http://localhost:8080/api/accounts \
  -H "Content-Type: application/json" \
  -d '{"accountId": "acc-001", "ownerName": "Alice", "initialBalance": 0, "currency": "USD"}'
```

### Deposit
```bash
curl -X POST http://localhost:8080/api/accounts/acc-001/deposit \
  -H "Content-Type: application/json" \
  -d '{"amount": 100.00, "description": "Salary", "transactionId": "txn-001"}'
```

### Withdraw
```bash
curl -X POST http://localhost:8080/api/accounts/acc-001/withdraw \
  -H "Content-Type: application/json" \
  -d '{"amount": 50.00, "description": "Groceries", "transactionId": "txn-002"}'
```

### Time-Travel Query
```bash
curl "http://localhost:8080/api/accounts/acc-001/balance-at/2024-01-15T10:00:00Z"
```

### Paginated Transactions
```bash
curl "http://localhost:8080/api/accounts/acc-001/transactions?page=1&pageSize=10"
```

---

## Database Schema

### Event Store
- `events` — Immutable event log (aggregate_id, event_type, event_data, event_number)
- `snapshots` — Periodic state snapshots for performance

### Read Models (Projections)
- `account_summaries` — Current balance and status per account
- `transaction_history` — All deposit/withdrawal records
- `projection_tracking` — Tracks which events have been projected

---

## Business Rules

- Withdrawals fail with `409 Conflict` if funds are insufficient
- Account closure fails with `409 Conflict` if balance is non-zero
- Creating a duplicate account ID returns `409 Conflict`
- Duplicate `transactionId` values are silently ignored (idempotency)
- Snapshots are created automatically every 50 events per account

---

## Tech Stack

- **Language**: Python 3.11
- **Framework**: FastAPI (async)
- **Database**: PostgreSQL 15
- **Driver**: asyncpg (async PostgreSQL)
- **Containerization**: Docker + Docker Compose
