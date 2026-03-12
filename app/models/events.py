from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Dict, List, Optional
from uuid import UUID, uuid4


# ─── Domain Events ───────────────────────────────────────────────────────────

@dataclass
class DomainEvent:
    event_id: UUID
    aggregate_id: str
    event_number: int
    timestamp: datetime
    version: int = 1

    def to_dict(self) -> Dict[str, Any]:
        raise NotImplementedError


@dataclass
class AccountCreated(DomainEvent):
    owner_name: str = ""
    initial_balance: Decimal = Decimal("0")
    currency: str = "USD"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "ownerName": self.owner_name,
            "initialBalance": str(self.initial_balance),
            "currency": self.currency,
        }


@dataclass
class MoneyDeposited(DomainEvent):
    amount: Decimal = Decimal("0")
    description: str = ""
    transaction_id: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "amount": str(self.amount),
            "description": self.description,
            "transactionId": self.transaction_id,
        }


@dataclass
class MoneyWithdrawn(DomainEvent):
    amount: Decimal = Decimal("0")
    description: str = ""
    transaction_id: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "amount": str(self.amount),
            "description": self.description,
            "transactionId": self.transaction_id,
        }


@dataclass
class AccountClosed(DomainEvent):
    reason: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {"reason": self.reason}


# ─── Bank Account Aggregate ───────────────────────────────────────────────────

class BankAccount:
    SNAPSHOT_THRESHOLD = 50

    def __init__(self):
        self.account_id: Optional[str] = None
        self.owner_name: str = ""
        self.balance: Decimal = Decimal("0")
        self.currency: str = "USD"
        self.status: str = "OPEN"
        self.version: int = 0          # last applied event_number
        self.transaction_ids: set = set()
        self._uncommitted_events: List[DomainEvent] = []

    # ── Apply methods (pure state mutations) ──────────────────────────────────

    def _apply_account_created(self, event: AccountCreated):
        self.account_id = event.aggregate_id
        self.owner_name = event.owner_name
        self.balance = event.initial_balance
        self.currency = event.currency
        self.status = "OPEN"

    def _apply_money_deposited(self, event: MoneyDeposited):
        self.balance += event.amount
        self.transaction_ids.add(event.transaction_id)

    def _apply_money_withdrawn(self, event: MoneyWithdrawn):
        self.balance -= event.amount
        self.transaction_ids.add(event.transaction_id)

    def _apply_account_closed(self, event: AccountClosed):
        self.status = "CLOSED"

    def apply(self, event: DomainEvent, is_new: bool = False):
        if isinstance(event, AccountCreated):
            self._apply_account_created(event)
        elif isinstance(event, MoneyDeposited):
            self._apply_money_deposited(event)
        elif isinstance(event, MoneyWithdrawn):
            self._apply_money_withdrawn(event)
        elif isinstance(event, AccountClosed):
            self._apply_account_closed(event)

        self.version = event.event_number
        if is_new:
            self._uncommitted_events.append(event)

    # ── Command methods (produce events) ─────────────────────────────────────

    def create(self, account_id: str, owner_name: str, initial_balance: Decimal, currency: str):
        if self.account_id is not None:
            raise ValueError("Account already exists")
        if initial_balance < 0:
            raise ValueError("Initial balance cannot be negative")

        event = AccountCreated(
            event_id=uuid4(),
            aggregate_id=account_id,
            event_number=self.version + 1,
            timestamp=datetime.now(timezone.utc),
            owner_name=owner_name,
            initial_balance=initial_balance,
            currency=currency,
        )
        self.apply(event, is_new=True)

    def deposit(self, amount: Decimal, description: str, transaction_id: str):
        if self.status != "OPEN":
            raise ConflictError("Account is closed")
        if amount <= 0:
            raise ValueError("Amount must be positive")
        if transaction_id in self.transaction_ids:
            return  # Idempotent – already processed

        event = MoneyDeposited(
            event_id=uuid4(),
            aggregate_id=self.account_id,
            event_number=self.version + 1,
            timestamp=datetime.now(timezone.utc),
            amount=amount,
            description=description,
            transaction_id=transaction_id,
        )
        self.apply(event, is_new=True)

    def withdraw(self, amount: Decimal, description: str, transaction_id: str):
        if self.status != "OPEN":
            raise ConflictError("Account is closed")
        if amount <= 0:
            raise ValueError("Amount must be positive")
        if amount > self.balance:
            raise ConflictError("Insufficient funds")
        if transaction_id in self.transaction_ids:
            return  # Idempotent

        event = MoneyWithdrawn(
            event_id=uuid4(),
            aggregate_id=self.account_id,
            event_number=self.version + 1,
            timestamp=datetime.now(timezone.utc),
            amount=amount,
            description=description,
            transaction_id=transaction_id,
        )
        self.apply(event, is_new=True)

    def close(self, reason: str):
        if self.status == "CLOSED":
            raise ConflictError("Account is already closed")
        if self.balance != Decimal("0"):
            raise ConflictError("Account balance must be zero before closing")

        event = AccountClosed(
            event_id=uuid4(),
            aggregate_id=self.account_id,
            event_number=self.version + 1,
            timestamp=datetime.now(timezone.utc),
            reason=reason,
        )
        self.apply(event, is_new=True)

    def pop_uncommitted_events(self) -> List[DomainEvent]:
        events = list(self._uncommitted_events)
        self._uncommitted_events.clear()
        return events

    # ── Snapshot support ─────────────────────────────────────────────────────

    def to_snapshot(self) -> Dict[str, Any]:
        return {
            "accountId": self.account_id,
            "ownerName": self.owner_name,
            "balance": str(self.balance),
            "currency": self.currency,
            "status": self.status,
            "transactionIds": list(self.transaction_ids),
        }

    @classmethod
    def from_snapshot(cls, data: Dict[str, Any], last_event_number: int) -> "BankAccount":
        account = cls()
        account.account_id = data["accountId"]
        account.owner_name = data["ownerName"]
        account.balance = Decimal(data["balance"])
        account.currency = data["currency"]
        account.status = data["status"]
        account.transaction_ids = set(data.get("transactionIds", []))
        account.version = last_event_number
        return account


# ─── Custom Exceptions ────────────────────────────────────────────────────────

class ConflictError(Exception):
    pass


class NotFoundError(Exception):
    pass
