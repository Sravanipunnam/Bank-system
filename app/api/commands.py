from decimal import Decimal, InvalidOperation
from typing import Any, Dict

import asyncpg
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, field_validator

from app.db.connection import get_pool
from app.models.events import BankAccount, ConflictError, NotFoundError
from app.projections.projector import ProjectionService
from app.services.event_store import EventStore

router = APIRouter(prefix="/api/accounts", tags=["commands"])


# ─── Request Models ──────────────────────────────────────────────────────────

class CreateAccountRequest(BaseModel):
    accountId: str
    ownerName: str
    initialBalance: float = 0.0
    currency: str = "USD"

    @field_validator("initialBalance")
    @classmethod
    def non_negative(cls, v):
        if v < 0:
            raise ValueError("initialBalance must be >= 0")
        return v

    @field_validator("accountId", "ownerName")
    @classmethod
    def not_empty(cls, v):
        if not v or not v.strip():
            raise ValueError("Field must not be empty")
        return v


class DepositRequest(BaseModel):
    amount: float
    description: str = ""
    transactionId: str

    @field_validator("amount")
    @classmethod
    def positive(cls, v):
        if v <= 0:
            raise ValueError("amount must be positive")
        return v


class WithdrawRequest(BaseModel):
    amount: float
    description: str = ""
    transactionId: str

    @field_validator("amount")
    @classmethod
    def positive(cls, v):
        if v <= 0:
            raise ValueError("amount must be positive")
        return v


class CloseRequest(BaseModel):
    reason: str = ""


# ─── Dependency ───────────────────────────────────────────────────────────────

async def get_services():
    pool = await get_pool()
    return EventStore(pool), ProjectionService(pool)


# ─── Helper ───────────────────────────────────────────────────────────────────

async def _save_and_project(account: BankAccount, event_store: EventStore, projector: ProjectionService):
    events = account.pop_uncommitted_events()
    if not events:
        return

    async with (await get_pool()).acquire() as conn:
        async with conn.transaction():
            await event_store.append_events(events, conn=conn)

    # Project synchronously
    await projector.project_events(events)

    # Snapshot check
    await event_store.maybe_snapshot(account)


# ─── Endpoints ────────────────────────────────────────────────────────────────

@router.post("", status_code=202)
async def create_account(req: CreateAccountRequest):
    pool = await get_pool()
    event_store = EventStore(pool)
    projector = ProjectionService(pool)

    existing = await event_store.load_aggregate(req.accountId)
    if existing is not None:
        raise HTTPException(status_code=409, detail="Account already exists")

    account = BankAccount()
    try:
        account.create(
            account_id=req.accountId,
            owner_name=req.ownerName,
            initial_balance=Decimal(str(req.initialBalance)),
            currency=req.currency,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    await _save_and_project(account, event_store, projector)
    return {"message": "Account creation command accepted", "accountId": req.accountId}


@router.post("/{account_id}/deposit", status_code=202)
async def deposit(account_id: str, req: DepositRequest):
    pool = await get_pool()
    event_store = EventStore(pool)
    projector = ProjectionService(pool)

    account = await event_store.load_aggregate(account_id)
    if account is None:
        raise HTTPException(status_code=404, detail="Account not found")

    try:
        account.deposit(
            amount=Decimal(str(req.amount)),
            description=req.description,
            transaction_id=req.transactionId,
        )
    except ConflictError as e:
        raise HTTPException(status_code=409, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    await _save_and_project(account, event_store, projector)
    return {"message": "Deposit command accepted"}


@router.post("/{account_id}/withdraw", status_code=202)
async def withdraw(account_id: str, req: WithdrawRequest):
    pool = await get_pool()
    event_store = EventStore(pool)
    projector = ProjectionService(pool)

    account = await event_store.load_aggregate(account_id)
    if account is None:
        raise HTTPException(status_code=404, detail="Account not found")

    try:
        account.withdraw(
            amount=Decimal(str(req.amount)),
            description=req.description,
            transaction_id=req.transactionId,
        )
    except ConflictError as e:
        raise HTTPException(status_code=409, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    await _save_and_project(account, event_store, projector)
    return {"message": "Withdrawal command accepted"}


@router.post("/{account_id}/close", status_code=202)
async def close_account(account_id: str, req: CloseRequest):
    pool = await get_pool()
    event_store = EventStore(pool)
    projector = ProjectionService(pool)

    account = await event_store.load_aggregate(account_id)
    if account is None:
        raise HTTPException(status_code=404, detail="Account not found")

    try:
        account.close(reason=req.reason)
    except ConflictError as e:
        raise HTTPException(status_code=409, detail=str(e))

    await _save_and_project(account, event_store, projector)
    return {"message": "Account close command accepted"}
