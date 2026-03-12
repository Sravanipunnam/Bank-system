from datetime import datetime
from typing import Optional
from urllib.parse import unquote

from fastapi import APIRouter, HTTPException, Query

from app.db.connection import get_pool
from app.models.events import BankAccount
from app.services.event_store import EventStore

router = APIRouter(prefix="/api/accounts", tags=["queries"])


@router.get("/{account_id}")
async def get_account(account_id: str):
    pool = await get_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT * FROM account_summaries WHERE account_id = $1",
            account_id,
        )
    if not row:
        raise HTTPException(status_code=404, detail="Account not found")

    return {
        "accountId": row["account_id"],
        "ownerName": row["owner_name"],
        "balance": float(row["balance"]),
        "currency": row["currency"],
        "status": row["status"],
    }


@router.get("/{account_id}/events")
async def get_events(account_id: str):
    pool = await get_pool()
    event_store = EventStore(pool)

    # Verify account exists
    async with pool.acquire() as conn:
        exists = await conn.fetchrow(
            "SELECT 1 FROM events WHERE aggregate_id = $1 LIMIT 1", account_id
        )
    if not exists:
        raise HTTPException(status_code=404, detail="Account not found")

    events = await event_store.get_events(account_id)
    return [
        {
            "eventId": str(e.event_id),
            "eventType": type(e).__name__,
            "eventNumber": e.event_number,
            "data": e.to_dict(),
            "timestamp": e.timestamp.isoformat(),
        }
        for e in events
    ]


@router.get("/{account_id}/balance-at/{timestamp_str:path}")
async def balance_at(account_id: str, timestamp_str: str):
    pool = await get_pool()

    # Decode URL-encoded timestamp
    decoded = unquote(timestamp_str)
    try:
        ts = datetime.fromisoformat(decoded.replace("Z", "+00:00"))
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid timestamp format. Use ISO 8601.")

    event_store = EventStore(pool)
    events = await event_store.get_events_up_to_timestamp(account_id, ts)

    if not events:
        raise HTTPException(status_code=404, detail="Account not found or no events before that timestamp")

    account = BankAccount()
    for event in events:
        account.apply(event)

    return {
        "accountId": account_id,
        "balanceAt": float(account.balance),
        "timestamp": ts.isoformat(),
    }


@router.get("/{account_id}/transactions")
async def get_transactions(
    account_id: str,
    page: int = Query(default=1, ge=1),
    pageSize: int = Query(default=10, ge=1, le=100),
):
    pool = await get_pool()

    async with pool.acquire() as conn:
        # Verify account exists
        exists = await conn.fetchrow(
            "SELECT 1 FROM account_summaries WHERE account_id = $1", account_id
        )
        if not exists:
            raise HTTPException(status_code=404, detail="Account not found")

        total_row = await conn.fetchrow(
            "SELECT COUNT(*) as cnt FROM transaction_history WHERE account_id = $1",
            account_id,
        )
        total = total_row["cnt"]

        offset = (page - 1) * pageSize
        rows = await conn.fetch(
            """
            SELECT * FROM transaction_history
            WHERE account_id = $1
            ORDER BY timestamp ASC
            LIMIT $2 OFFSET $3
            """,
            account_id,
            pageSize,
            offset,
        )

    import math
    total_pages = max(1, math.ceil(total / pageSize))

    items = [
        {
            "transactionId": r["transaction_id"],
            "type": r["type"],
            "amount": float(r["amount"]),
            "description": r["description"],
            "timestamp": r["timestamp"].isoformat(),
        }
        for r in rows
    ]

    return {
        "currentPage": page,
        "pageSize": pageSize,
        "totalPages": total_pages,
        "totalCount": total,
        "items": items,
    }
