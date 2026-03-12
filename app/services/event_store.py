import json
from datetime import datetime
from decimal import Decimal
from typing import List, Optional, Tuple
from uuid import uuid4

import asyncpg

from app.models.events import (
    AccountClosed, AccountCreated, BankAccount, DomainEvent,
    MoneyDeposited, MoneyWithdrawn,
)

SNAPSHOT_THRESHOLD = 50


def _deserialize_event(row: asyncpg.Record) -> DomainEvent:
    raw = row["event_data"]
    if isinstance(raw, str):
        data = json.loads(raw)
    elif isinstance(raw, dict):
        data = raw
    else:
        data = json.loads(str(raw))
    event_type = row["event_type"]
    base = dict(
        event_id=row["event_id"],
        aggregate_id=row["aggregate_id"],
        event_number=row["event_number"],
        timestamp=row["timestamp"],
        version=row["version"],
    )
    if event_type == "AccountCreated":
        return AccountCreated(
            **base,
            owner_name=data["ownerName"],
            initial_balance=Decimal(data["initialBalance"]),
            currency=data["currency"],
        )
    elif event_type == "MoneyDeposited":
        return MoneyDeposited(
            **base,
            amount=Decimal(data["amount"]),
            description=data.get("description", ""),
            transaction_id=data.get("transactionId", ""),
        )
    elif event_type == "MoneyWithdrawn":
        return MoneyWithdrawn(
            **base,
            amount=Decimal(data["amount"]),
            description=data.get("description", ""),
            transaction_id=data.get("transactionId", ""),
        )
    elif event_type == "AccountClosed":
        return AccountClosed(**base, reason=data.get("reason", ""))
    else:
        raise ValueError(f"Unknown event type: {event_type}")


class EventStore:
    def __init__(self, pool: asyncpg.Pool):
        self.pool = pool

    async def append_events(self, events: List[DomainEvent], conn=None) -> None:
        """Append events to the store. Optionally accepts an existing connection."""
        async def _do(c):
            for event in events:
                await c.execute(
                    """
                    INSERT INTO events
                        (event_id, aggregate_id, aggregate_type, event_type,
                         event_data, event_number, timestamp, version)
                    VALUES ($1, $2, $3, $4, $5::jsonb, $6, $7, $8)
                    """,
                    event.event_id,
                    event.aggregate_id,
                    "BankAccount",
                    type(event).__name__,
                    json.dumps(event.to_dict()),
                    event.event_number,
                    event.timestamp,
                    event.version,
                )

        if conn:
            await _do(conn)
        else:
            async with self.pool.acquire() as c:
                await _do(c)

    async def get_events(
        self, aggregate_id: str, after_event_number: int = 0
    ) -> List[DomainEvent]:
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT * FROM events
                WHERE aggregate_id = $1 AND event_number > $2
                ORDER BY event_number ASC
                """,
                aggregate_id,
                after_event_number,
            )
        return [_deserialize_event(r) for r in rows]

    async def get_all_events_ordered(self):
        """Return all events ordered by global insertion for projection rebuild."""
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT * FROM events ORDER BY timestamp ASC, event_number ASC"
            )
        return [_deserialize_event(r) for r in rows]

    async def get_events_up_to_timestamp(
        self, aggregate_id: str, timestamp: datetime
    ) -> List[DomainEvent]:
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT * FROM events
                WHERE aggregate_id = $1 AND timestamp <= $2
                ORDER BY event_number ASC
                """,
                aggregate_id,
                timestamp,
            )
        return [_deserialize_event(r) for r in rows]

    async def get_snapshot(self, aggregate_id: str) -> Optional[Tuple[dict, int]]:
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT snapshot_data, last_event_number FROM snapshots WHERE aggregate_id = $1",
                aggregate_id,
            )
        if row:
            return dict(row["snapshot_data"]), row["last_event_number"]
        return None

    async def save_snapshot(self, account: BankAccount) -> None:
        async with self.pool.acquire() as conn:
            await conn.execute(
                """
                INSERT INTO snapshots (snapshot_id, aggregate_id, snapshot_data, last_event_number, created_at)
                VALUES ($1, $2, $3::jsonb, $4, NOW())
                ON CONFLICT (aggregate_id) DO UPDATE
                    SET snapshot_data = EXCLUDED.snapshot_data,
                        last_event_number = EXCLUDED.last_event_number,
                        created_at = NOW()
                """,
                uuid4(),
                account.account_id,
                json.dumps(account.to_snapshot()),
                account.version,
            )

    async def load_aggregate(self, account_id: str) -> Optional[BankAccount]:
        """Load account state from snapshot + subsequent events."""
        snapshot = await self.get_snapshot(account_id)
        if snapshot:
            snap_data, last_event_num = snapshot
            account = BankAccount.from_snapshot(snap_data, last_event_num)
            events = await self.get_events(account_id, after_event_number=last_event_num)
        else:
            account = BankAccount()
            events = await self.get_events(account_id)

        if not events and account.account_id is None:
            return None

        for event in events:
            account.apply(event)

        return account

    async def count_events_for_aggregate(self, aggregate_id: str) -> int:
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT COUNT(*) as cnt FROM events WHERE aggregate_id = $1",
                aggregate_id,
            )
        return row["cnt"]

    async def count_total_events(self) -> int:
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow("SELECT COUNT(*) as cnt FROM events")
        return row["cnt"]

    async def maybe_snapshot(self, account: BankAccount) -> None:
        """Create snapshot if we've hit the threshold."""
        count = await self.count_events_for_aggregate(account.account_id)
        if count >= SNAPSHOT_THRESHOLD and count % SNAPSHOT_THRESHOLD == 0:
            await self.save_snapshot(account)
        elif count > SNAPSHOT_THRESHOLD:
            # Also snapshot if crossing threshold on odd counts (51st event etc.)
            snapshot = await self.get_snapshot(account.account_id)
            last_snap = snapshot[1] if snapshot else 0
            if account.version - last_snap >= SNAPSHOT_THRESHOLD:
                await self.save_snapshot(account)
