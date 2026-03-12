import json
from decimal import Decimal
from typing import List

import asyncpg

from app.models.events import (
    AccountClosed, AccountCreated, DomainEvent,
    MoneyDeposited, MoneyWithdrawn,
)


class ProjectionService:
    def __init__(self, pool: asyncpg.Pool):
        self.pool = pool

    async def project_event(self, event: DomainEvent, conn=None) -> None:
        """Project a single event onto the read models. Idempotent."""
        async def _do(c):
            if isinstance(event, AccountCreated):
                await c.execute(
                    """
                    INSERT INTO account_summaries
                        (account_id, owner_name, balance, currency, status, version)
                    VALUES ($1, $2, $3, $4, 'OPEN', $5)
                    ON CONFLICT (account_id) DO UPDATE
                        SET owner_name = EXCLUDED.owner_name,
                            balance = EXCLUDED.balance,
                            currency = EXCLUDED.currency,
                            status = EXCLUDED.status,
                            version = EXCLUDED.version
                    WHERE account_summaries.version < EXCLUDED.version
                    """,
                    event.aggregate_id,
                    event.owner_name,
                    event.initial_balance,
                    event.currency,
                    event.event_number,
                )

            elif isinstance(event, MoneyDeposited):
                await c.execute(
                    """
                    UPDATE account_summaries
                    SET balance = balance + $1,
                        version = $2
                    WHERE account_id = $3 AND version < $2
                    """,
                    event.amount,
                    event.event_number,
                    event.aggregate_id,
                )
                await c.execute(
                    """
                    INSERT INTO transaction_history
                        (transaction_id, account_id, type, amount, description, timestamp)
                    VALUES ($1, $2, 'DEPOSIT', $3, $4, $5)
                    ON CONFLICT (transaction_id) DO NOTHING
                    """,
                    event.transaction_id or str(event.event_id),
                    event.aggregate_id,
                    event.amount,
                    event.description,
                    event.timestamp,
                )

            elif isinstance(event, MoneyWithdrawn):
                await c.execute(
                    """
                    UPDATE account_summaries
                    SET balance = balance - $1,
                        version = $2
                    WHERE account_id = $3 AND version < $2
                    """,
                    event.amount,
                    event.event_number,
                    event.aggregate_id,
                )
                await c.execute(
                    """
                    INSERT INTO transaction_history
                        (transaction_id, account_id, type, amount, description, timestamp)
                    VALUES ($1, $2, 'WITHDRAWAL', $3, $4, $5)
                    ON CONFLICT (transaction_id) DO NOTHING
                    """,
                    event.transaction_id or str(event.event_id),
                    event.aggregate_id,
                    event.amount,
                    event.description,
                    event.timestamp,
                )

            elif isinstance(event, AccountClosed):
                await c.execute(
                    """
                    UPDATE account_summaries
                    SET status = 'CLOSED', version = $1
                    WHERE account_id = $2 AND version < $1
                    """,
                    event.event_number,
                    event.aggregate_id,
                )

            # Update projection tracking
            await c.execute(
                """
                UPDATE projection_tracking
                SET last_processed_event_number = GREATEST(last_processed_event_number, $1),
                    updated_at = NOW()
                WHERE projection_name IN ('AccountSummaries', 'TransactionHistory')
                """,
                event.event_number,
            )

        if conn:
            await _do(conn)
        else:
            async with self.pool.acquire() as c:
                await _do(c)

    async def project_events(self, events: List[DomainEvent]) -> None:
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                for event in events:
                    await self.project_event(event, conn=conn)

    async def rebuild_all(self, all_events: List[DomainEvent]) -> None:
        """Wipe projection tables and rebuild from scratch."""
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute("DELETE FROM account_summaries")
                await conn.execute("DELETE FROM transaction_history")
                await conn.execute(
                    "UPDATE projection_tracking SET last_processed_event_number = 0"
                )
                for event in all_events:
                    await self.project_event(event, conn=conn)

    async def get_status(self) -> dict:
        async with self.pool.acquire() as conn:
            total_row = await conn.fetchrow("SELECT COUNT(*) as cnt FROM events")
            total = total_row["cnt"]
            rows = await conn.fetch(
                "SELECT projection_name, last_processed_event_number FROM projection_tracking"
            )

        projections = []
        for row in rows:
            lag = max(0, total - row["last_processed_event_number"])
            projections.append({
                "name": row["projection_name"],
                "lastProcessedEventNumberGlobal": row["last_processed_event_number"],
                "lag": lag,
            })

        return {
            "totalEventsInStore": total,
            "projections": projections,
        }
