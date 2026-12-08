from __future__ import annotations

import asyncio
import json
from html import escape
import logging
import os
import re
import unicodedata
from contextlib import asynccontextmanager, nullcontext
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from time import time
from typing import Annotated, Literal
from urllib.parse import urlsplit
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import httpx
import qrcode
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator
from qrcode.image.svg import SvgPathFillImage
from sqlalchemy import ForeignKey, Index, URL, UniqueConstraint, Uuid, create_engine, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import DataError, IntegrityError, OperationalError, SQLAlchemyError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column
from standardwebhooks.webhooks import Webhook, WebhookVerificationError

from auth import AuthSettings, AuthUser, BrowserAuth
from private_mcp import MCPAccess, PrivateMCP
from ratelimit import RateLimiter


ROOT = Path(__file__).resolve().parent
STATIC = ROOT / "static"
PAGE_ASSETS = ("tailwind.css", "styles.css", "app.js")
LOCAL_ORIGIN = "http://127.0.0.1:8768"
MEXICO_CITY = ZoneInfo("America/Mexico_City")
PEY_ROOT = "https://api.pey.mx"
PEY_URL = f"{PEY_ROOT}/codi/qr"
PEY_PN_URL = f"{PEY_ROOT}/codi/pn"
PEY_BANK_URL = f"{PEY_ROOT}/bank-account"
QR_DURATION = 600
# Un pago autorizado en los últimos segundos del QR puede notificarse después de su vencimiento.
PAYMENT_GRACE = 120
STALE_REGISTRATION = 60 * 60
PUBLIC_LINK_TTL = 24 * 60 * 60
STREAM_INTERVAL = 1.5
STREAM_MAX_SECONDS = 300
MAX_STREAMS_PER_USER = 4
COMMISSION_RATE = Decimal("0.0406")
NO_STORE = {"Cache-Control": "no-store"}
PENDING, COMPLETED, FAILED = "PENDING", "COMPLETED", "FAILED"
CODI, CODI_PUSH, CASH = "CODI", "CODI_PUSH", "CASH"
TAB_OPEN, TAB_PAID, TAB_CANCELED = "OPEN", "PAID", "CANCELED"
REGISTERING, ACTIVE, BANK_ERROR = "REGISTERING", "ACTIVE", "ERROR"
LOGGER = logging.getLogger(__name__)
Amount = Annotated[Decimal, Field(ge=1, le=999999.99, decimal_places=2, allow_inf_nan=False)]
PeyBankId = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,128}$")]
Clabe = Annotated[str, Field(pattern=r"^[0-9]{18}$")]
Phone10 = Annotated[str, Field(pattern=r"^[0-9]{10}$")]


def normalize_mx_phone(value):
    if not isinstance(value, str):
        return value
    digits = "".join(ch for ch in value if ch.isdigit())
    if len(digits) == 12 and digits.startswith("52"):
        digits = digits[2:]
    return digits


def sanitize_pey_concept(value: str, fallback: str) -> str:
    ascii_text = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode("ascii")
    cleaned = re.sub(r"[^A-Za-z0-9 ]+", " ", ascii_text)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()[:40]
    return cleaned or fallback


def pey_error_summary(result: httpx.Response) -> tuple[str, str]:
    err_type = "UNKNOWN"
    err_msg = ""
    try:
        body = result.json()
    except ValueError:
        body = None
    if isinstance(body, dict):
        err = body.get("error")
        if isinstance(err, dict):
            err_type = str(err.get("type") or "UNKNOWN")[:64]
            err_msg = str(err.get("message") or "")[:160]
        elif isinstance(body.get("message"), str):
            err_msg = body["message"][:160]
    safe_msg = re.sub(r"\d{8,}", "[REDACTED]", err_msg)
    return err_type, safe_msg


def environment_flag(name: str, default: bool) -> bool:
    value = os.getenv(name, str(default)).strip().lower()
    if value not in {"true", "false", "1", "0"}:
        raise ValueError(f"{name} debe ser true o false.")
    return value in {"true", "1"}


DEFAULT_ANDROID_PACKAGE = "mx.puntocero.app"
DEFAULT_ANDROID_SHA256 = (
    "40:D8:8C:9A:3E:EE:61:22:C7:D3:40:BB:6B:E1:A5:D2:12:55:9B:74:C2:13:B1:94:95:83:2C:F6:DB:44:7C:94",
)


@dataclass(frozen=True)
class Settings:
    database_path: Path | None = None  # Explicit SQLite fixture for offline API tests.
    database_url: str = ""
    supabase_url: str = ""
    supabase_publishable_key: str = ""
    auth_recovery_secret: str = field(default="", repr=False)
    mock_payment: bool = True
    mock_delay: float = 3.0
    pey_api_key: str = field(default="", repr=False)
    pey_webhook_secret: str = field(default="", repr=False)
    pey_platform_enabled: bool = False
    pilot_owner_id: str = ""
    real_owner_id: str = ""
    public_base_url: str = LOCAL_ORIGIN
    allowed_email_domains: tuple[str, ...] = ()
    android_package_name: str = DEFAULT_ANDROID_PACKAGE
    android_sha256_fingerprints: tuple[str, ...] = DEFAULT_ANDROID_SHA256
    ios_bundle_id: str = DEFAULT_ANDROID_PACKAGE
    apple_team_id: str = ""

    @classmethod
    def from_env(cls) -> Settings:
        raw_fingerprints = tuple(
            fp.strip().upper() for fp in os.getenv("ANDROID_SHA256_FINGERPRINTS", "").split(",") if fp.strip()
        )
        return cls(
            database_url=os.getenv("DATABASE_URL", "").strip(),
            supabase_url=os.getenv("SUPABASE_URL", "").strip(),
            supabase_publishable_key=os.getenv("SUPABASE_PUBLISHABLE_KEY", "").strip(),
            auth_recovery_secret=os.getenv("AUTH_RECOVERY_SECRET", "").strip(),
            mock_payment=environment_flag("MOCK_PAYMENT", True),
            pey_api_key=os.getenv("PEY_API_KEY", "").strip(),
            pey_webhook_secret=os.getenv("PEY_WEBHOOK_SECRET", "").strip(),
            pey_platform_enabled=environment_flag("PEY_PLATFORM_ENABLED", False),
            pilot_owner_id=os.getenv("PUNTOCERO_PILOT_OWNER_ID", "").strip(),
            real_owner_id=os.getenv("PUNTOCERO_REAL_OWNER_ID", "").strip(),
            public_base_url=(os.getenv("PUBLIC_BASE_URL") or LOCAL_ORIGIN).strip(),
            allowed_email_domains=tuple(
                domain.strip().lower() for domain in os.getenv("ALLOWED_EMAIL_DOMAINS", "").split(",") if domain.strip()
            ),
            android_package_name=(os.getenv("ANDROID_PACKAGE_NAME") or DEFAULT_ANDROID_PACKAGE).strip(),
            android_sha256_fingerprints=raw_fingerprints or DEFAULT_ANDROID_SHA256,
            ios_bundle_id=(os.getenv("IOS_BUNDLE_ID") or DEFAULT_ANDROID_PACKAGE).strip(),
            apple_team_id=os.getenv("APPLE_TEAM_ID", "").strip().upper(),
        )

    def validate(self) -> None:
        if not self.supabase_url or not self.supabase_publishable_key or (not self.database_url and self.database_path is None):
            raise ValueError("Configura SUPABASE_URL, SUPABASE_PUBLISHABLE_KEY y DATABASE_URL.")
        if self.database_url and not self.database_url.startswith("postgresql+psycopg://"):
            raise ValueError("DATABASE_URL debe usar Postgres de Supabase con el driver psycopg.")
        origin = urlsplit(self.public_base_url)
        local_demo = self.mock_payment and origin.hostname in {"localhost", "127.0.0.1", "::1"}
        allowed_schemes = {"http", "https"} if local_demo else {"https"}
        if (
            origin.scheme not in allowed_schemes or not origin.hostname or origin.username
            or origin.password or origin.path not in {"", "/"} or origin.query or origin.fragment
        ):
            raise ValueError("PUBLIC_BASE_URL debe ser el origen público, por ejemplo https://puntocero.example.")
        if not self.mock_payment:
            if self.pey_platform_enabled and self.pilot_owner_id:
                raise ValueError("Elige un piloto de un comercio o la integración de plataforma.")
            if (self.pey_platform_enabled or self.pilot_owner_id) and not (self.pey_api_key and self.pey_webhook_secret):
                raise ValueError("Configura PEY_API_KEY y PEY_WEBHOOK_SECRET para habilitar CoDi real.")
        for variable, owner in (("PUNTOCERO_REAL_OWNER_ID", self.real_owner_id),
                                ("PUNTOCERO_PILOT_OWNER_ID", self.pilot_owner_id)):
            if owner:
                try:
                    UUID(owner)
                except ValueError:
                    raise ValueError(f"{variable} debe ser el UUID del usuario de Supabase.") from None


class Base(DeclarativeBase):
    pass


class Charge(Base):
    __tablename__ = "transactions"
    __table_args__ = (
        UniqueConstraint("user_id", "request_id", name="uq_transactions_owner_request"),
        Index("ix_transactions_owner_mode_date", "user_id", "is_mock", "created_at"),
        Index("ix_transactions_mock_due", "is_mock", "status", "mock_due_at"),
        Index("ix_transactions_expiration", "is_mock", "status", "expires_at"),
    )

    reference: Mapped[int] = mapped_column(primary_key=True)
    id: Mapped[str] = mapped_column(unique=True)
    user_id: Mapped[UUID] = mapped_column(Uuid)
    public_token: Mapped[str] = mapped_column(unique=True)
    amount_cents: Mapped[int]
    concept: Mapped[str]
    status: Mapped[str] = mapped_column(default=PENDING)
    commission_saved_cents: Mapped[int] = mapped_column(default=0)
    created_at: Mapped[float]
    completed_at: Mapped[float | None]
    expires_at: Mapped[float | None]
    is_mock: Mapped[bool]
    mock_due_at: Mapped[float | None]
    qr_data: Mapped[str | None]
    pey_qr_id: Mapped[str | None] = mapped_column(unique=True)
    payment_method: Mapped[str] = mapped_column(default=CODI, server_default=CODI)
    request_id: Mapped[UUID | None] = mapped_column(Uuid)
    pey_bank_account_id: Mapped[str | None]
    customer_phone_last4: Mapped[str | None]
    credit_tab_id: Mapped[UUID | None] = mapped_column(Uuid, ForeignKey("credit_tabs.id"))


class CreditTab(Base):
    """La Libretita: cuentas fiadas del comercio popular conectadas a CoDi Push y QR."""

    __tablename__ = "credit_tabs"
    __table_args__ = (
        Index("ix_credit_tabs_owner_mode_status", "user_id", "is_mock", "status", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(Uuid)
    customer_name: Mapped[str]
    phone: Mapped[str]
    concept: Mapped[str] = mapped_column(default="Fiado PuntoCero")
    amount_cents: Mapped[int]
    status: Mapped[str] = mapped_column(default=TAB_OPEN)
    last_charge_id: Mapped[str | None] = mapped_column(ForeignKey("transactions.id"))
    created_at: Mapped[float]
    paid_at: Mapped[float | None]
    is_mock: Mapped[bool] = mapped_column(default=False)


class BankAccount(Base):
    __tablename__ = "bank_accounts"

    user_id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    is_mock: Mapped[bool] = mapped_column(primary_key=True)
    holder_name: Mapped[str]
    clabe_last4: Mapped[str]
    status: Mapped[str]
    consented_at: Mapped[float]
    updated_at: Mapped[float]
    pey_bank_account_id: Mapped[str | None] = mapped_column(unique=True)


class PeyPayment(Base):
    __tablename__ = "pey_payments"

    transaction_id: Mapped[str] = mapped_column(primary_key=True)
    webhook_id: Mapped[str] = mapped_column(unique=True)
    charge_id: Mapped[str] = mapped_column(ForeignKey("transactions.id"))
    amount_cents: Mapped[int]
    paid_at: Mapped[float]


class PeyWebhookRejection(Base):
    """Avisos firmados que no se pudieron conciliar. Conservan la evidencia para revisión manual."""

    __tablename__ = "pey_webhook_rejections"

    webhook_id: Mapped[str] = mapped_column(primary_key=True)
    event_type: Mapped[str]
    reason: Mapped[str]
    codi_qr_id: Mapped[str | None]
    transaction_id: Mapped[str | None]
    bank_account_id: Mapped[str | None]
    amount_cents: Mapped[int | None]
    received_at: Mapped[float]


class ChargeInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    amount: Amount
    concept: str = Field(default="", max_length=40)

    @field_validator("amount", mode="before")
    @classmethod
    def require_number(cls, value):
        if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
            raise ValueError("El monto debe ser numérico.")
        return value


class CodiChargeInput(ChargeInput):
    # Opcional para clientes anteriores; con él, reintentar tras un corte de red no genera otro QR.
    request_id: UUID | None = None


class PushChargeInput(ChargeInput):
    phone_number: Phone10
    request_id: UUID | None = None
    credit_tab_id: UUID | None = None

    @field_validator("phone_number", mode="before")
    @classmethod
    def clean_phone(cls, value):
        return normalize_mx_phone(value)


class CreditTabInput(ChargeInput):
    customer_name: str = Field(min_length=1, max_length=60)
    phone: Phone10

    @field_validator("customer_name", mode="before")
    @classmethod
    def clean_customer_name(cls, value):
        return value.strip() if isinstance(value, str) else value

    @field_validator("phone", mode="before")
    @classmethod
    def clean_phone(cls, value):
        return normalize_mx_phone(value)


class TabChargeInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    request_id: UUID | None = None


class TabCashInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    request_id: UUID


class CashSaleInput(ChargeInput):
    request_id: UUID


class BankAccountInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    holder_name: str = Field(min_length=2, max_length=120)
    clabe: Clabe
    consent: StrictBool
    entity: Literal["PERSON", "BUSINESS"] = "PERSON"

    @field_validator("clabe")
    @classmethod
    def validate_check_digit(cls, value: str) -> str:
        weights = (3, 7, 1)
        total = sum(int(digit) * weights[index % len(weights)] for index, digit in enumerate(value[:-1]))
        if value.startswith("000") or (total + int(value[-1])) % 10:
            raise ValueError("La CLABE no tiene un dígito de control válido.")
        return value

    @field_validator("consent")
    @classmethod
    def require_consent(cls, value: bool) -> bool:
        if not value:
            raise ValueError("Debes confirmar que la cuenta es tuya y autorizar su registro con Pey.")
        return value


class PeyBankResult(BaseModel):
    id: PeyBankId
    codiStatus: Literal["PENDING", "PROCESSING", "ACTIVE", "ERROR"]
    clabe: Clabe | None = None

    @field_validator("codiStatus", mode="before")
    @classmethod
    def normalize_state(cls, value):
        return value.upper() if isinstance(value, str) else value


class PeyBankEvent(BaseModel):
    type: Literal["bank.account.updated"]
    bankAccountId: PeyBankId
    # Pey notifica también estados intermedios y errores. Rechazarlos con 400 provocaba reintentos sin fin.
    codiStatus: Literal["PENDING", "PROCESSING", "ACTIVE", "ERROR"]
    clabe: Clabe | None = None

    @field_validator("codiStatus", mode="before")
    @classmethod
    def normalize_state(cls, value):
        return value.upper() if isinstance(value, str) else value


class PeyQR(BaseModel):
    id: str = Field(min_length=1, max_length=128)
    qrString: str = Field(min_length=1)

    @field_validator("qrString")
    @classmethod
    def limit_qr_bytes(cls, value: str) -> str:
        if len(value.encode("utf-8")) > 2_000:
            raise ValueError("El payload CoDi supera la capacidad del QR.")
        return value


class PeyPushResult(BaseModel):
    id: str | None = Field(default=None, min_length=1, max_length=128)
    codiId: str | None = Field(default=None, min_length=1, max_length=128)
    transactionId: str | None = Field(default=None, min_length=1, max_length=128)

    @property
    def provider_id(self) -> str | None:
        return self.codiId or self.transactionId or self.id


class PeyPaymentEvent(BaseModel):
    type: Literal["codi.qr.payment_received"]
    codiQrId: str = Field(min_length=1, max_length=128)
    transactionId: str = Field(min_length=1, max_length=128)
    amount: Amount
    datePaid: int = Field(ge=0, le=253402300799, strict=True)
    bankAccountId: PeyBankId | None = None


class PeyPushPaymentEvent(BaseModel):
    type: Literal["codi.pn.payment_received"]
    transactionId: str = Field(min_length=1, max_length=128)
    numRef: str = Field(pattern=r"^[0-9]{1,7}$")
    amount: Amount
    datePaid: int = Field(ge=0, le=253402300799, strict=True)
    bankAccountId: PeyBankId | None = None


def to_iso(timestamp: float | None) -> str | None:
    return datetime.fromtimestamp(timestamp, UTC).isoformat().replace("+00:00", "Z") if timestamp is not None else None


def saved_cents(amount_cents: int) -> int:
    return int((Decimal(amount_cents) * COMMISSION_RATE).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def payment_state(charge: Charge, request: Request, settings: Settings) -> dict:
    payment_url = None
    if charge.payment_method == CODI:
        payment_path = request.url_for("payment_page", public_token=charge.public_token).path
        payment_url = settings.public_base_url.rstrip("/") + payment_path
    qr_expired = (
        charge.status == PENDING and not charge.is_mock
        and charge.expires_at is not None and charge.expires_at <= time()
    )
    return {
        "id": charge.id,
        "amount": charge.amount_cents / 100,
        "concept": charge.concept,
        "reference": str(charge.reference),
        "status": charge.status,
        "commission_saved": charge.commission_saved_cents / 100,
        "payment_method": charge.payment_method,
        "is_mock": charge.is_mock,
        "qr_data": charge.qr_data,
        "codi_folio": charge.pey_qr_id if charge.payment_method == CODI_PUSH else None,
        "customer_phone_last4": charge.customer_phone_last4,
        "credit_tab_id": str(charge.credit_tab_id) if charge.credit_tab_id else None,
        # El QR o Push ya no se puede autorizar, pero se sigue esperando un aviso de pago tardío.
        "qr_expired": qr_expired,
        "payment_url": payment_url,
        "created_at": to_iso(charge.created_at),
        "completed_at": to_iso(charge.completed_at),
        "expires_at": to_iso(charge.expires_at),
    }


def credit_tab_state(tab: CreditTab) -> dict:
    return {
        "id": str(tab.id),
        "customer_name": tab.customer_name,
        "phone_last4": tab.phone[-4:],
        "concept": tab.concept,
        "amount": tab.amount_cents / 100,
        "status": tab.status,
        "last_charge_id": tab.last_charge_id,
        "is_mock": tab.is_mock,
        "created_at": to_iso(tab.created_at),
        "paid_at": to_iso(tab.paid_at),
    }


def preserve_bank_timestamp_precision(session: Session) -> None:
    # PostgreSQL can round float output. The bank update compares the timestamp exactly.
    if session.get_bind().dialect.name == "postgresql":
        session.execute(text("SET LOCAL extra_float_digits = 3"))


def read_bank_account(session: Session, user_id: UUID, is_mock: bool) -> BankAccount | None:
    preserve_bank_timestamp_precision(session)
    return session.get(BankAccount, (user_id, is_mock))


def stale_registration_cutoff() -> float:
    return time() - STALE_REGISTRATION


def can_retry_registration(account: BankAccount) -> bool:
    # Antes una cuenta en ERROR con identificador de Pey, o atorada en REGISTERING por un timeout,
    # no tenía salida: el comercio quedaba sin poder cobrar con QR para siempre.
    if account.status == BANK_ERROR:
        return True
    return (
        account.status == REGISTERING and account.pey_bank_account_id is None
        and account.updated_at <= stale_registration_cutoff()
    )


def bank_account_state(account: BankAccount | None) -> dict | None:
    if account is None:
        return None
    return {
        "holder_name": account.holder_name,
        "clabe_last4": account.clabe_last4,
        "status": account.status,
        "is_mock": account.is_mock,
        "can_retry": can_retry_registration(account),
        "consented_at": to_iso(account.consented_at),
        "updated_at": to_iso(account.updated_at),
    }


def today_bounds() -> tuple[float, float]:
    start_of_day = datetime.now(MEXICO_CITY).replace(hour=0, minute=0, second=0, microsecond=0)
    return start_of_day.timestamp(), (start_of_day + timedelta(days=1)).timestamp()


def daily_charges(session: Session, user_id: UUID, bounds: tuple[float, float] | None = None) -> list[Charge]:
    start, end = bounds or today_bounds()
    return list(session.scalars(select(Charge).where(
        Charge.user_id == user_id,
        or_(
            (Charge.created_at >= start) & (Charge.created_at < end),
            (Charge.completed_at >= start) & (Charge.completed_at < end),
        ),
    ).order_by(Charge.created_at.desc(), Charge.reference.desc())).all())


def daily_totals(charges: list[Charge], bounds: tuple[float, float] | None = None) -> dict:
    start, end = bounds or today_bounds()
    completed = [
        charge for charge in charges
        if charge.status == COMPLETED and charge.completed_at is not None and start <= charge.completed_at < end
    ]
    real = [charge for charge in completed if not charge.is_mock]
    simulated = [charge for charge in completed if charge.is_mock]
    return {
        "total_ventas": sum(charge.amount_cents for charge in real) / 100,
        "total_efectivo": sum(charge.amount_cents for charge in real if charge.payment_method == CASH) / 100,
        "total_codi": sum(charge.amount_cents for charge in real if charge.payment_method in (CODI, CODI_PUSH)) / 100,
        "total_ahorrado_comisiones": sum(charge.commission_saved_cents for charge in real) / 100,
        "transacciones_exitosas": len(real),
        "total_simulado": sum(charge.amount_cents for charge in simulated) / 100,
        "total_ahorrado_simulado": sum(charge.commission_saved_cents for charge in simulated) / 100,
        "transacciones_simuladas": len(simulated),
    }


def insert_for(engine):
    return postgres_insert if engine.dialect.name == "postgresql" else sqlite_insert


def reserve_bank_registration(engine, user_id: UUID, payload: BankAccountInput, is_mock: bool) -> BankAccount:
    now = time()
    values = {
        "holder_name": payload.holder_name,
        "clabe_last4": payload.clabe[-4:],
        "status": ACTIVE if is_mock else REGISTERING,
        "consented_at": now,
        "updated_at": now,
        "pey_bank_account_id": None,
    }
    statement = insert_for(engine)(BankAccount).values(user_id=user_id, is_mock=is_mock, **values)
    retryable = (BankAccount.status == BANK_ERROR) | (
        (BankAccount.status == REGISTERING) & BankAccount.pey_bank_account_id.is_(None)
        & (BankAccount.updated_at <= stale_registration_cutoff())
    )
    with Session(engine, expire_on_commit=False) as session, session.begin():
        preserve_bank_timestamp_precision(session)
        account = session.scalar(statement.on_conflict_do_update(
            index_elements=[BankAccount.user_id, BankAccount.is_mock],
            set_=values,
            where=retryable,
        ).returning(BankAccount))
        if account is None:
            raise HTTPException(409, "Ya hay una cuenta registrada o en proceso para este comercio.")
        return account


def update_bank_registration(engine, account: BankAccount, status: str, bank_id: str | None) -> BankAccount:
    # Keep changes supplied by a concurrent signed webhook ahead of an older read from Pey.
    with Session(engine, expire_on_commit=False) as session, session.begin():
        preserve_bank_timestamp_precision(session)
        statement = update(BankAccount).where(
            BankAccount.user_id == account.user_id,
            BankAccount.is_mock == account.is_mock,
            BankAccount.updated_at == account.updated_at,
        ).values(status=status, pey_bank_account_id=bank_id, updated_at=time()).returning(BankAccount)
        saved = session.scalar(statement)
        if saved is None:
            saved = read_bank_account(session, account.user_id, account.is_mock)
        if saved is None:
            raise HTTPException(409, "La cuenta cambió. Consulta su estado de nuevo.")
        return saved


def apply_bank_event(engine, event: PeyBankEvent) -> None:
    if event.codiStatus in {"PENDING", "PROCESSING"}:
        return  # La cuenta ya se muestra como pendiente; no hay transición que guardar.
    with Session(engine) as session, session.begin():
        account = session.scalar(select(BankAccount).where(
            BankAccount.pey_bank_account_id == event.bankAccountId,
            BankAccount.is_mock.is_(False),
        ))
        if account is None:
            # Pey can send its notification before the registration response is stored.
            raise HTTPException(503, "La cuenta bancaria notificada no se ha vinculado todavía.")
        if event.clabe is not None and event.clabe[-4:] != account.clabe_last4:
            raise HTTPException(409, "La cuenta notificada no coincide con la registrada.")
        session.execute(update(BankAccount).where(
            BankAccount.pey_bank_account_id == event.bankAccountId,
            BankAccount.is_mock.is_(False),
            BankAccount.status != event.codiStatus,
        ).values(status=event.codiStatus, updated_at=time()))


def find_charge(session: Session, charge_id: str, user_id: UUID) -> Charge:
    charge = session.scalar(select(Charge).where(Charge.id == charge_id, Charge.user_id == user_id))
    if charge is None:
        raise HTTPException(404, "No encontramos ese cobro.")
    return charge


def mark_credit_tab_paid(session: Session, charge: Charge, paid_at: float) -> None:
    if charge.credit_tab_id is None:
        return
    session.execute(update(CreditTab).where(
        CreditTab.id == charge.credit_tab_id,
        CreditTab.user_id == charge.user_id,
        CreditTab.status == TAB_OPEN,
    ).values(status=TAB_PAID, last_charge_id=charge.id, paid_at=paid_at))


def settle_due_charges(session: Session, is_mock: bool, *, user_id: UUID | None = None, charge_id: str | None = None) -> None:
    # Un cobro real vence PAYMENT_GRACE segundos después que su QR, para que un pago hecho al final
    # no se muestre como "No completado" y el vendedor no pida un segundo pago.
    deadline = Charge.mock_due_at if is_mock else Charge.expires_at
    cutoff = time() if is_mock else time() - PAYMENT_GRACE
    conditions = [Charge.is_mock == is_mock, Charge.status == PENDING, deadline <= cutoff]
    if user_id is not None:
        conditions.append(Charge.user_id == user_id)
    if charge_id is not None:
        conditions.append(Charge.id == charge_id)
    due_charges = session.scalars(select(Charge).where(*conditions)).all()
    for charge in due_charges:
        values = {"status": FAILED}
        if is_mock:
            values = {
                "status": COMPLETED,
                "completed_at": charge.mock_due_at,
                "commission_saved_cents": saved_cents(charge.amount_cents),
            }
        updated = session.execute(update(Charge).where(Charge.id == charge.id, *conditions).values(**values))
        if is_mock and updated.rowcount:
            mark_credit_tab_paid(session, charge, charge.mock_due_at or time())
    if due_charges:
        session.commit()


def save_pey_payment(engine, event: PeyPaymentEvent | PeyPushPaymentEvent, webhook_id: str, legacy_owner: UUID | None) -> None:
    insert = insert_for(engine)
    with Session(engine) as session, session.begin():
        if isinstance(event, PeyPushPaymentEvent):
            reference = int(event.numRef)
            charge = session.scalar(select(Charge).where(
                Charge.reference == reference,
                Charge.payment_method == CODI_PUSH,
                Charge.is_mock.is_(False),
            ))
            if charge is None:
                raise HTTPException(503, "No se encontró todavía el cobro Push CoDi notificado.")
        else:
            charge = session.scalar(select(Charge).where(
                Charge.pey_qr_id == event.codiQrId, Charge.payment_method == CODI, Charge.is_mock.is_(False),
            ))
            if charge is None:
                # Pey may deliver the event before the QR returned by its API is recorded.
                raise HTTPException(503, "No se encontró todavía el QR CoDi notificado.")
        amount_cents = int(event.amount * 100)
        if charge.amount_cents != amount_cents:
            raise HTTPException(409, "El monto recibido no coincide con el cobro.")
        if charge.pey_bank_account_id is not None:
            if charge.pey_bank_account_id != event.bankAccountId:
                raise HTTPException(409, "La cuenta receptora no coincide con el cobro.")
        elif legacy_owner != charge.user_id or event.bankAccountId is not None:
            raise HTTPException(409, "El cobro anterior no tiene una cuenta receptora verificable.")

        stored = session.execute(insert(PeyPayment).values(
            transaction_id=event.transactionId,
            webhook_id=webhook_id,
            charge_id=charge.id,
            amount_cents=amount_cents,
            paid_at=event.datePaid,
        ).on_conflict_do_nothing())
        if not stored.rowcount:
            return

        updated = session.execute(update(Charge).where(
            Charge.id == charge.id, Charge.status != COMPLETED,
        ).values(
            status=COMPLETED,
            completed_at=event.datePaid,
            commission_saved_cents=saved_cents(amount_cents),
        ))
        mark_credit_tab_paid(session, charge, event.datePaid)
        if not updated.rowcount:
            LOGGER.warning("Un cobro CoDi de PuntoCero recibió más de un pago. Revisa la tabla pey_payments para conciliar.")


def record_webhook_rejection(
    engine,
    webhook_id: str,
    event: PeyPaymentEvent | PeyPushPaymentEvent | PeyBankEvent,
    reason: str,
) -> None:
    is_payment = isinstance(event, (PeyPaymentEvent, PeyPushPaymentEvent))
    codi_ref = None
    if isinstance(event, PeyPaymentEvent):
        codi_ref = event.codiQrId
    elif isinstance(event, PeyPushPaymentEvent):
        codi_ref = f"pn:{event.numRef}"
    statement = insert_for(engine)(PeyWebhookRejection).values(
        webhook_id=webhook_id,
        event_type=event.type,
        reason=reason[:200],
        codi_qr_id=codi_ref,
        transaction_id=event.transactionId if is_payment else None,
        bank_account_id=event.bankAccountId,
        amount_cents=int(event.amount * 100) if is_payment else None,
        received_at=time(),
    ).on_conflict_do_nothing()
    with Session(engine) as session, session.begin():
        session.execute(statement)


def create_app(
    settings: Settings | None = None,
    *,
    pey_transport: httpx.AsyncBaseTransport | None = None,
    auth_transport: httpx.AsyncBaseTransport | None = None,
) -> FastAPI:
    settings = settings or Settings.from_env()
    settings.validate()
    asset_revision = sha256(b"\0".join((STATIC / name).read_bytes() for name in PAGE_ASSETS)).hexdigest()[:16]
    index_html = (STATIC / "index.html").read_text(encoding="utf-8").replace("__ASSET_VERSION__", asset_revision)
    if settings.database_url:
        engine = create_engine(
            settings.database_url, pool_pre_ping=True, pool_size=5, max_overflow=3, pool_timeout=5,
            hide_parameters=True,
            connect_args={
                "sslmode": "verify-full", "sslrootcert": str(ROOT / "supabase-ca.crt"), "connect_timeout": 5,
                # Una consulta atorada no debe retener una de las pocas conexiones del pool.
                "options": "-c statement_timeout=8000",
            },
        )
    else:
        engine = create_engine(URL.create("sqlite", database=str(settings.database_path)), hide_parameters=True)
    verifier = Webhook(settings.pey_webhook_secret) if not settings.mock_payment and settings.pey_webhook_secret else None
    browser_auth = BrowserAuth(AuthSettings(
        supabase_url=settings.supabase_url,
        supabase_publishable_key=settings.supabase_publishable_key,
        recovery_secret=settings.auth_recovery_secret,
        public_base_url=settings.public_base_url,
        allowed_email_domains=settings.allowed_email_domains,
    ), transport=auth_transport)
    legacy_owner = UUID(settings.real_owner_id) if settings.real_owner_id else None
    pilot_owner = UUID(settings.pilot_owner_id) if settings.pilot_owner_id else None

    def codi_mode_for(user_id: UUID) -> str:
        if settings.mock_payment:
            return "DEMO"
        if settings.pey_platform_enabled or user_id == pilot_owner:
            return "REAL"
        return "DEMO" if pilot_owner else "DISABLED"

    public_https = settings.public_base_url.startswith("https://")
    if settings.mock_payment and public_https:
        LOGGER.warning(
            "PuntoCero corre en modo demostración en un origen público (MOCK_PAYMENT=true). "
            "Los QR se confirman solos y no mueven dinero. Configura MOCK_PAYMENT=false para cobros reales."
        )
    sale_limiter = RateLimiter(limit=60, window_seconds=60)
    stream_counts: dict[UUID, int] = {}

    def check_sale_rate(user_id: UUID) -> None:
        if not sale_limiter.allow(str(user_id)):
            raise HTTPException(429, "Registraste demasiadas ventas en un minuto. Espera un momento.")

    def check_pos_post(request: Request) -> None:
        browser_auth.check_post(request)
        content_type = request.headers.get("content-type", "").partition(";")[0].strip().lower()
        if content_type != "application/json":
            raise HTTPException(415, "Envía los datos como application/json.")

    def require_codi_enabled(mode: str) -> None:
        if mode == "DISABLED":
            raise HTTPException(503, "CoDi real todavía no está habilitado. Puedes registrar ventas en efectivo.")

    def load_bank_account(user_id: UUID) -> BankAccount | None:
        with Session(engine) as session:
            return read_bank_account(session, user_id, codi_mode_for(user_id) == "DEMO")

    def has_active_bank_account(account: BankAccount | None) -> bool:
        return account is not None and account.status == ACTIVE and account.pey_bank_account_id is not None

    def read_mcp_account(user_id: UUID) -> dict:
        account = load_bank_account(user_id)
        return {"status": account.status if account else "NOT_LINKED", "codi_mode": codi_mode_for(user_id)}

    def read_mcp_daily_sales(user_id: UUID) -> dict:
        bounds = today_bounds()
        with Session(engine) as session:
            return daily_totals(daily_charges(session, user_id, bounds), bounds)

    def read_mcp_sale(user_id: UUID, reference: int) -> dict | None:
        with Session(engine) as session:
            charge = session.scalar(select(Charge).where(Charge.reference == reference, Charge.user_id == user_id))
            if charge is None:
                return None
            return {
                "encontrada": True,
                "referencia": charge.reference,
                "amount": charge.amount_cents / 100,
                "payment_method": charge.payment_method,
                "status": charge.status,
                "is_mock": charge.is_mock,
                "completed_at": to_iso(charge.completed_at),
            }

    mcp_access = MCPAccess.from_env()
    mcp_endpoint = PrivateMCP(
        mcp_access, settings.public_base_url, read_mcp_account, read_mcp_daily_sales, read_mcp_sale,
    ) if mcp_access else None

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if settings.database_path is not None and not settings.database_url:
            settings.database_path.parent.mkdir(parents=True, exist_ok=True)
            Base.metadata.create_all(engine)
        mcp_lifespan = mcp_endpoint.manager.run() if mcp_endpoint else nullcontext()
        async with mcp_lifespan, httpx.AsyncClient(transport=pey_transport, timeout=httpx.Timeout(8.0, connect=3.0)) as client:
            _app.state.pey = client
            try:
                yield
            finally:
                engine.dispose()

    _app = FastAPI(
        title="PuntoCero", lifespan=lifespan,
        docs_url=None, redoc_url=None, openapi_url=None,
    )
    _app.mount("/static", StaticFiles(directory=STATIC, check_dir=False), name="static")
    _app.include_router(browser_auth.router)
    if mcp_endpoint:
        _app.add_route("/mcp", mcp_endpoint, methods=["GET", "POST", "DELETE"], include_in_schema=False)

    @_app.exception_handler(RequestValidationError)
    async def invalid_request(_request: Request, error: RequestValidationError):
        details = [{"loc": item["loc"], "msg": item["msg"], "type": item["type"]} for item in error.errors()]
        return JSONResponse(status_code=422, content={"detail": details})

    @_app.exception_handler(OperationalError)
    @_app.exception_handler(PoolTimeoutError)
    async def database_unavailable(_request: Request, _error: SQLAlchemyError):
        # PoolTimeoutError no es OperationalError: sin este manejador un pool saturado respondía 500.
        LOGGER.warning("No se pudo consultar la base de datos de PuntoCero.")
        return JSONResponse(status_code=503, content={"detail": "La base de datos no está disponible. Intenta de nuevo."})

    @_app.exception_handler(DataError)
    async def database_rejected_value(_request: Request, _error: DataError):
        # En Postgres la secuencia de referencias falla con DataError al llegar a su máximo.
        LOGGER.error("La base de datos rechazó un valor de PuntoCero. Revisa la secuencia de referencias.")
        return JSONResponse(status_code=503, content={"detail": "No pudimos registrar el cobro. Contacta a soporte."})

    @_app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        path = request.url.path
        if path in {"/", "/salud"} or path.startswith(("/api/", "/auth/", "/pago/")):
            response.headers["Cache-Control"] = "no-store"
        elif path.startswith("/static/"):
            # Revalida en cada carga para que un deploy no mezcle el HTML nuevo con un app.js viejo.
            response.headers["Cache-Control"] = "no-cache"
        headers = response.headers
        headers["X-Content-Type-Options"] = "nosniff"
        headers.setdefault("Referrer-Policy", "same-origin")
        headers.setdefault("X-Frame-Options", "DENY")
        headers.setdefault("Permissions-Policy", "camera=(), microphone=(self), geolocation=(), payment=()")
        if path == "/":
            headers.setdefault("Content-Security-Policy", (
                "default-src 'self'; img-src 'self'; object-src 'none'; base-uri 'none'; "
                "frame-ancestors 'none'; form-action 'self'"
            ))
        if public_https:
            headers.setdefault("Strict-Transport-Security", "max-age=31536000")
        return response

    @_app.get("/")
    def index():
        return HTMLResponse(index_html)

    @_app.api_route("/assets/{version}/{name}", methods=["GET", "HEAD"])
    def page_asset(version: str, name: str):
        if version != asset_revision or name not in PAGE_ASSETS:
            raise HTTPException(404, headers=NO_STORE)
        return FileResponse(STATIC / name, headers={"Cache-Control": "public, max-age=31536000, immutable"})

    @_app.get("/salud")
    def health():
        with Session(engine) as session:
            session.execute(select(
                Charge.payment_method, Charge.request_id, Charge.pey_bank_account_id,
                Charge.customer_phone_last4, Charge.credit_tab_id,
            ).limit(1))
            session.execute(select(BankAccount.user_id).limit(1))
            # Falla si falta la migración 20261127120000 o 20261206190000: el despliegue no sustituye producción.
            session.execute(select(PeyWebhookRejection.webhook_id).limit(1))
            session.execute(select(CreditTab.id).limit(1))
        return {"status": "ok"}

    @_app.get("/service-worker.js")
    def service_worker():
        return FileResponse(STATIC / "service-worker.js", media_type="application/javascript", headers={"Cache-Control": "no-cache"})

    @_app.get("/.well-known/assetlinks.json")
    def android_asset_links():
        # Digital Asset Links para que Chrome abra PuntoCero Android (TWA) en pantalla completa sin barra URL.
        payload = [{
            "relation": ["delegate_permission/common.handle_all_urls"],
            "target": {
                "namespace": "android_app",
                "package_name": settings.android_package_name,
                "sha256_cert_fingerprints": list(settings.android_sha256_fingerprints),
            },
        }]
        return JSONResponse(payload, headers={"Cache-Control": "public, max-age=3600"})

    @_app.get("/.well-known/apple-app-site-association")
    def apple_app_site_association():
        # Universal Links para la app nativa iOS (configura APPLE_TEAM_ID al publicar en TestFlight/App Store).
        app_id = f"{settings.apple_team_id}.{settings.ios_bundle_id}" if settings.apple_team_id else settings.ios_bundle_id
        payload = {
            "applinks": {
                "details": [{
                    "appIDs": [app_id],
                    "components": [{"/": "/*"}],
                }],
            },
            "webcredentials": {"apps": [app_id]},
        }
        return JSONResponse(payload, headers={"Cache-Control": "public, max-age=3600"})

    @_app.get("/apple-touch-icon.png")
    @_app.get("/apple-touch-icon-precomposed.png")
    def apple_touch_icon():
        return FileResponse(STATIC / "apple-touch-icon-180.png", media_type="image/png", headers={"Cache-Control": "public, max-age=86400"})

    @_app.get("/api/config")
    def configuration(user: AuthUser = Depends(browser_auth.require_user)):
        user_id = UUID(str(user.id))
        mode = codi_mode_for(user_id)
        available = mode == "DEMO" or (
            mode == "REAL" and has_active_bank_account(load_bank_account(user_id))
        )
        return {"mock_payment": mode == "DEMO", "codi_mode": mode, "codi_available": available}

    @_app.get("/api/bank-account")
    def bank_account(user: AuthUser = Depends(browser_auth.require_user)):
        return {"account": bank_account_state(load_bank_account(UUID(str(user.id))))}

    @_app.post("/api/bank-account", status_code=201)
    async def register_bank_account(payload: BankAccountInput, request: Request, user: AuthUser = Depends(browser_auth.require_user)):
        check_pos_post(request)
        user_id = UUID(str(user.id))
        mode = codi_mode_for(user_id)
        require_codi_enabled(mode)
        is_mock = mode == "DEMO"
        account = await run_in_threadpool(reserve_bank_registration, engine, user_id, payload, is_mock)
        if is_mock:
            return {"account": bank_account_state(account)}

        try:
            result = await request.app.state.pey.post(
                PEY_BANK_URL,
                headers={"Authorization": f"Bearer {settings.pey_api_key}"},
                json={"alias": "PuntoCero", "name": payload.holder_name, "clabe": payload.clabe, "entity": payload.entity},
            )
        except httpx.RequestError:
            raise HTTPException(503, "No pudimos confirmar el alta con Pey. Contacta a soporte antes de reintentar.") from None
        if result.status_code in {400, 401, 403, 409, 429}:
            # These responses explicitly reject the request. For uncertainty (timeouts, 5xx,
            # malformed success) leave REGISTERING to prevent duplicate provider registrations.
            await run_in_threadpool(update_bank_registration, engine, account, BANK_ERROR, None)
            if result.status_code == 400:
                raise HTTPException(422, "Pey rechazó el registro. Revisa el nombre y la CLABE.")
            if result.status_code == 409:
                raise HTTPException(409, "Pey indica que esta CLABE ya está registrada. Contacta a soporte para vincularla.")
            if result.status_code == 429:
                raise HTTPException(429, "Pey está recibiendo demasiadas solicitudes. Intenta más tarde.")
            raise HTTPException(503, "Pey no autorizó el alta. Contacta a soporte.")
        try:
            result.raise_for_status()
            registered = PeyBankResult.model_validate(result.json())
            if registered.clabe is not None and registered.clabe != payload.clabe:
                raise ValueError("Cuenta bancaria no coincide.")
        except (httpx.HTTPError, ValueError):
            raise HTTPException(503, "No pudimos confirmar el alta con Pey. Contacta a soporte antes de reintentar.") from None
        try:
            saved = await run_in_threadpool(update_bank_registration, engine, account, registered.codiStatus, registered.id)
        except IntegrityError:
            # Pey devolvió un identificador que ya pertenece a otro comercio de PuntoCero.
            LOGGER.error("Pey devolvió un id de cuenta bancaria ya vinculado a otro comercio.")
            await run_in_threadpool(update_bank_registration, engine, account, BANK_ERROR, None)
            raise HTTPException(409, "Esta cuenta ya está vinculada a otro comercio. Contacta a soporte.") from None
        if saved.pey_bank_account_id != registered.id:
            raise HTTPException(503, "No pudimos guardar el alta de Pey. Contacta a soporte antes de reintentar.")
        return {"account": bank_account_state(saved)}

    @_app.post("/api/bank-account/refresh")
    async def refresh_bank_account(request: Request, user: AuthUser = Depends(browser_auth.require_user)):
        check_pos_post(request)
        user_id = UUID(str(user.id))
        mode = codi_mode_for(user_id)
        account = await run_in_threadpool(load_bank_account, user_id)
        if mode == "DEMO" or account is None or account.pey_bank_account_id is None:
            return {"account": bank_account_state(account)}
        require_codi_enabled(mode)

        account_id = account.pey_bank_account_id
        try:
            result = await request.app.state.pey.get(
                f"{PEY_BANK_URL}/{account_id}", headers={"Authorization": f"Bearer {settings.pey_api_key}"},
            )
            if result.status_code == 404:
                await run_in_threadpool(update_bank_registration, engine, account, BANK_ERROR, account_id)
            result.raise_for_status()
            remote = PeyBankResult.model_validate(result.json())
            if remote.id != account_id or (remote.clabe is not None and remote.clabe[-4:] != account.clabe_last4):
                await run_in_threadpool(update_bank_registration, engine, account, BANK_ERROR, account_id)
                raise ValueError("Cuenta bancaria no coincide.")
        except (httpx.HTTPError, ValueError):
            raise HTTPException(502, "No pudimos verificar el estado de tu cuenta con Pey.") from None
        saved = await run_in_threadpool(update_bank_registration, engine, account, remote.codiStatus, account_id)
        return {"account": bank_account_state(saved)}

    def refresh_charge(session: Session, charge: Charge) -> Charge:
        deadline = charge.mock_due_at if charge.is_mock else charge.expires_at
        grace = 0 if charge.is_mock else PAYMENT_GRACE
        if charge.status == PENDING and deadline is not None and deadline + grace <= time():
            settle_due_charges(session, charge.is_mock, charge_id=charge.id)
        return charge

    def get_state(charge_id: str, request: Request, user_id: UUID) -> dict:
        with Session(engine) as session:
            charge = refresh_charge(session, find_charge(session, charge_id, user_id))
            return payment_state(charge, request, settings)

    def get_public_charge(public_token: str) -> dict:
        with Session(engine) as session:
            charge = session.scalar(select(Charge).where(Charge.public_token == public_token, Charge.payment_method == CODI))
            if charge is None:
                raise HTTPException(404, "No encontramos ese enlace de cobro.")
            charge = refresh_charge(session, charge)
            closed_at = charge.completed_at or charge.expires_at or charge.created_at
            if charge.status != PENDING and closed_at + PUBLIC_LINK_TTL <= time():
                # Un enlace reenviado no debe revelar monto y estado indefinidamente.
                raise HTTPException(404, "Este enlace de cobro ya no está disponible.")
            return {
                "amount_cents": charge.amount_cents,
                "reference": charge.reference,
                "status": charge.status,
                "qr_data": charge.qr_data,
                "is_mock": charge.is_mock,
                "qr_expired": (not charge.is_mock and charge.expires_at is not None and charge.expires_at <= time()),
            }

    def find_codi_request(
        session: Session,
        request_id: UUID | None,
        user_id: UUID,
        method: str,
        amount_cents: int,
        concept: str,
    ) -> Charge | None:
        if request_id is None:
            return None
        charge = session.scalar(select(Charge).where(Charge.user_id == user_id, Charge.request_id == request_id))
        if charge is not None and (
            charge.payment_method != method or charge.amount_cents != amount_cents or charge.concept != concept
        ):
            raise HTTPException(409, "Esta referencia ya se usó para un cobro con otros datos.")
        return charge

    def record_charge(
        payload: CodiChargeInput,
        user_id: UUID,
        is_mock: bool,
        *,
        credit_tab_id: UUID | None = None,
    ) -> tuple[Charge, bool]:
        now = time()
        amount_cents = int(payload.amount * 100)
        concept = payload.concept.strip() or "Venta PuntoCero"
        public_token = uuid4().hex
        charge = Charge(
            id=uuid4().hex,
            user_id=user_id,
            public_token=public_token,
            amount_cents=amount_cents,
            concept=concept,
            created_at=now,
            is_mock=is_mock,
            request_id=payload.request_id,
            credit_tab_id=credit_tab_id,
            qr_data=f"PUNTOCERO:DEMO:{public_token}" if is_mock else None,
            mock_due_at=now + settings.mock_delay if is_mock else None,
            expires_at=None if is_mock else now + QR_DURATION,
        )
        try:
            with Session(engine, expire_on_commit=False) as session, session.begin():
                existing = find_codi_request(session, payload.request_id, user_id, CODI, amount_cents, concept)
                if existing is not None:
                    return existing, False
                if not is_mock:
                    account = read_bank_account(session, user_id, False)
                    if not has_active_bank_account(account):
                        raise HTTPException(409, "Activa tu propia cuenta bancaria antes de generar un QR CoDi real.")
                    charge.pey_bank_account_id = account.pey_bank_account_id
                session.add(charge)
                session.flush()
                if charge.reference > 9_999_999:
                    raise HTTPException(503, "Se agotaron las referencias de cobro.")
                if credit_tab_id is not None:
                    session.execute(update(CreditTab).where(
                        CreditTab.id == credit_tab_id, CreditTab.user_id == user_id, CreditTab.status == TAB_OPEN,
                    ).values(last_charge_id=charge.id))
            return charge, True
        except IntegrityError:
            # Dos envíos simultáneos con el mismo request_id: gana el primero y el otro lo reutiliza.
            with Session(engine, expire_on_commit=False) as session:
                existing = find_codi_request(session, payload.request_id, user_id, CODI, amount_cents, concept)
            if existing is None:
                raise
            return existing, False

    def record_push_charge(
        amount_cents: int,
        phone_number: str,
        concept: str,
        request_id: UUID | None,
        user_id: UUID,
        is_mock: bool,
        *,
        credit_tab_id: UUID | None = None,
    ) -> tuple[Charge, bool]:
        now = time()
        clean_concept = concept.strip()[:40] or "Cobro Push PuntoCero"
        charge = Charge(
            id=uuid4().hex,
            user_id=user_id,
            public_token=uuid4().hex,
            amount_cents=amount_cents,
            concept=clean_concept,
            created_at=now,
            is_mock=is_mock,
            payment_method=CODI_PUSH,
            request_id=request_id,
            customer_phone_last4=phone_number[-4:],
            credit_tab_id=credit_tab_id,
            qr_data=None,
            mock_due_at=now + settings.mock_delay if is_mock else None,
            expires_at=None if is_mock else now + QR_DURATION,
        )
        try:
            with Session(engine, expire_on_commit=False) as session, session.begin():
                existing = find_codi_request(session, request_id, user_id, CODI_PUSH, amount_cents, clean_concept)
                if existing is not None:
                    return existing, False
                if not is_mock:
                    account = read_bank_account(session, user_id, False)
                    if not has_active_bank_account(account):
                        raise HTTPException(409, "Activa tu propia cuenta bancaria antes de enviar un CoDi Push real.")
                    charge.pey_bank_account_id = account.pey_bank_account_id
                session.add(charge)
                session.flush()
                if charge.reference > 9_999_999:
                    raise HTTPException(503, "Se agotaron las referencias de cobro.")
                if credit_tab_id is not None:
                    session.execute(update(CreditTab).where(
                        CreditTab.id == credit_tab_id, CreditTab.user_id == user_id, CreditTab.status == TAB_OPEN,
                    ).values(last_charge_id=charge.id))
            return charge, True
        except IntegrityError:
            with Session(engine, expire_on_commit=False) as session:
                existing = find_codi_request(session, request_id, user_id, CODI_PUSH, amount_cents, clean_concept)
            if existing is None:
                raise
            return existing, False

    def store_push_result(charge: Charge, push: PeyPushResult | None) -> Charge:
        with Session(engine, expire_on_commit=False) as session, session.begin():
            stored = find_charge(session, charge.id, charge.user_id)
            if push is None:
                stored.status = FAILED
            else:
                if push.provider_id:
                    stored.pey_qr_id = push.provider_id
                stored.expires_at = time() + QR_DURATION
            return stored

    def record_cash(payload: CashSaleInput, user_id: UUID) -> tuple[Charge, bool]:
        amount_cents = int(payload.amount * 100)
        concept = payload.concept.strip() or "Venta en efectivo"
        lookup = select(Charge).where(Charge.user_id == user_id, Charge.request_id == payload.request_id)
        with Session(engine, expire_on_commit=False) as session, session.begin():
            charge = session.scalar(lookup)
            if charge is None:
                now = time()
                statement = insert_for(engine)(Charge).values(
                    id=uuid4().hex, public_token=uuid4().hex, user_id=user_id,
                    request_id=payload.request_id, payment_method=CASH, is_mock=False,
                    amount_cents=amount_cents, concept=concept, status=COMPLETED,
                    commission_saved_cents=0, created_at=now, completed_at=now,
                )
                created = session.scalar(statement.on_conflict_do_nothing(
                    index_elements=[Charge.user_id, Charge.request_id],
                ).returning(Charge))
                if created is not None:
                    if created.reference > 9_999_999:
                        raise HTTPException(503, "Se agotaron las referencias de cobro.")
                    return created, True
                charge = session.scalar(lookup)
            if charge is None:
                raise HTTPException(503, "No pudimos confirmar la venta. Reintenta con la misma referencia.")
            if charge.payment_method != CASH or charge.amount_cents != amount_cents or charge.concept != concept:
                raise HTTPException(409, "Esta referencia ya se usó para una venta con otros datos.")
            return charge, False

    @_app.post("/api/cash-sales", status_code=201)
    def cash_sale(payload: CashSaleInput, request: Request, response: Response, user: AuthUser = Depends(browser_auth.require_user)):
        check_pos_post(request)
        user_id = UUID(str(user.id))
        check_sale_rate(user_id)
        charge, created = record_cash(payload, user_id)
        if not created:
            response.status_code = 200
        return payment_state(charge, request, settings)

    def store_provider_result(charge: Charge, qr: PeyQR | None) -> Charge:
        with Session(engine, expire_on_commit=False) as session, session.begin():
            stored = find_charge(session, charge.id, charge.user_id)
            if qr is None:
                stored.status = FAILED
            else:
                stored.pey_qr_id = qr.id
                stored.qr_data = qr.qrString
                # El QR de Pey vive QR_DURATION segundos desde que se genera, no desde que se pidió.
                stored.expires_at = time() + QR_DURATION
            return stored

    async def dispatch_pey_qr(charge: Charge, request: Request) -> Charge:
        try:
            result = await request.app.state.pey.post(
                PEY_URL,
                headers={"Authorization": f"Bearer {settings.pey_api_key}"},
                json={"amount": charge.amount_cents / 100,
                      "concept": sanitize_pey_concept(charge.concept, "Venta PuntoCero"),
                      "expiration": QR_DURATION, "numRef": str(charge.reference),
                      "bankAccountId": charge.pey_bank_account_id},
            )
            result.raise_for_status()
            qr = PeyQR.model_validate(result.json())
        except (httpx.HTTPError, ValueError):
            await run_in_threadpool(store_provider_result, charge, None)
            raise HTTPException(502, "Pey no pudo generar el QR. Intenta de nuevo.") from None
        return await run_in_threadpool(store_provider_result, charge, qr)

    async def dispatch_pey_push(charge: Charge, phone_number: str, request: Request) -> Charge:
        try:
            result = await request.app.state.pey.post(
                PEY_PN_URL,
                headers={"Authorization": f"Bearer {settings.pey_api_key}"},
                json={
                    "phoneNumber": phone_number,
                    "amount": charge.amount_cents / 100,
                    "concept": sanitize_pey_concept(charge.concept, "Cobro Push PuntoCero"),
                    "expiration": QR_DURATION,
                    "numRef": str(charge.reference),
                    "bankAccountId": charge.pey_bank_account_id,
                },
            )
        except httpx.HTTPError:
            await run_in_threadpool(store_push_result, charge, None)
            raise HTTPException(502, "Pey no pudo enviar la notificación CoDi. Intenta de nuevo.") from None
        if result.status_code in {400, 422}:
            err_type, safe_msg = pey_error_summary(result)
            LOGGER.warning(
                "Pey rechazó CoDi Push (ref=%s, status=%s, type=%s, msg=%s).",
                charge.reference, result.status_code, err_type, safe_msg,
            )
            await run_in_threadpool(store_push_result, charge, None)
            if err_type == "INVALID_STATE":
                raise HTTPException(
                    422,
                    "Tu cuenta aún no tiene CoDi Push habilitado en Pey. Verifica tu cuenta o cobra con QR.",
                )
            raise HTTPException(
                422,
                "No se pudo enviar la notificación CoDi a ese celular. Verifica que tenga CoDi activo o cobra con QR.",
            )
        if result.status_code == 429:
            await run_in_threadpool(store_push_result, charge, None)
            raise HTTPException(429, "Pey está recibiendo demasiadas solicitudes. Intenta en un momento.")
        try:
            result.raise_for_status()
            push = PeyPushResult.model_validate(result.json() if result.content else {})
        except (httpx.HTTPError, ValueError):
            err_type, safe_msg = pey_error_summary(result)
            LOGGER.warning(
                "Pey no confirmó CoDi Push (ref=%s, status=%s, type=%s, msg=%s).",
                charge.reference, result.status_code, err_type, safe_msg,
            )
            await run_in_threadpool(store_push_result, charge, None)
            raise HTTPException(502, "Pey no pudo confirmar el envío del CoDi Push. Intenta de nuevo.") from None
        return await run_in_threadpool(store_push_result, charge, push)

    @_app.post("/api/charges", status_code=201)
    async def new_charge(payload: CodiChargeInput, request: Request, response: Response,
                         user: AuthUser = Depends(browser_auth.require_user)):
        check_pos_post(request)
        user_id = UUID(str(user.id))
        mode = codi_mode_for(user_id)
        require_codi_enabled(mode)
        check_sale_rate(user_id)
        is_mock = mode == "DEMO"
        charge, created = await run_in_threadpool(record_charge, payload, user_id, is_mock)
        if not created:
            response.status_code = 200
            if not charge.is_mock and charge.status == PENDING and charge.pey_qr_id is None:
                raise HTTPException(409, "Este cobro todavía se está generando. Revisa Corte en unos segundos.")
            return payment_state(charge, request, settings)
        if not is_mock:
            charge = await dispatch_pey_qr(charge, request)
        return payment_state(charge, request, settings)

    @_app.post("/api/charges/push", status_code=201)
    async def new_push_charge(payload: PushChargeInput, request: Request, response: Response,
                              user: AuthUser = Depends(browser_auth.require_user)):
        check_pos_post(request)
        user_id = UUID(str(user.id))
        mode = codi_mode_for(user_id)
        require_codi_enabled(mode)
        check_sale_rate(user_id)
        is_mock = mode == "DEMO"
        amount_cents = int(payload.amount * 100)
        phone_number = payload.phone_number
        concept = payload.concept.strip() or "Cobro Push PuntoCero"
        tab_id = payload.credit_tab_id
        if tab_id is not None:
            def load_open_tab() -> CreditTab:
                with Session(engine) as session:
                    tab = session.scalar(select(CreditTab).where(
                        CreditTab.id == tab_id, CreditTab.user_id == user_id, CreditTab.is_mock == is_mock,
                    ))
                    if tab is None:
                        raise HTTPException(404, "No encontramos esa cuenta en La Libretita.")
                    if tab.status != TAB_OPEN:
                        raise HTTPException(409, "Esa cuenta ya está liquidada o cancelada.")
                    return tab
            tab = await run_in_threadpool(load_open_tab)
            amount_cents = tab.amount_cents
            phone_number = tab.phone
            concept = f"Libretita {tab.customer_name}"[:40]
        charge, created = await run_in_threadpool(
            record_push_charge,
            amount_cents,
            phone_number,
            concept,
            payload.request_id,
            user_id,
            is_mock,
            credit_tab_id=tab_id,
        )
        if not created:
            response.status_code = 200
            return payment_state(charge, request, settings)
        if not is_mock:
            charge = await dispatch_pey_push(charge, phone_number, request)
        return payment_state(charge, request, settings)

    def find_credit_tab(session: Session, tab_id: UUID, user_id: UUID, is_mock: bool) -> CreditTab:
        tab = session.scalar(select(CreditTab).where(
            CreditTab.id == tab_id, CreditTab.user_id == user_id, CreditTab.is_mock == is_mock,
        ))
        if tab is None:
            raise HTTPException(404, "No encontramos esa cuenta en La Libretita.")
        return tab

    @_app.get("/api/credit-tabs")
    def list_credit_tabs(user: AuthUser = Depends(browser_auth.require_user)):
        user_id = UUID(str(user.id))
        is_mock = codi_mode_for(user_id) == "DEMO"
        with Session(engine) as session:
            settle_due_charges(session, True, user_id=user_id)
            settle_due_charges(session, False, user_id=user_id)
            tabs = list(session.scalars(select(CreditTab).where(
                CreditTab.user_id == user_id,
                CreditTab.is_mock == is_mock,
                CreditTab.status != TAB_CANCELED,
            ).order_by(CreditTab.created_at.desc())).all())
        open_tabs = [tab for tab in tabs if tab.status == TAB_OPEN]
        paid_tabs = [tab for tab in tabs if tab.status == TAB_PAID][:20]
        return {
            "open_total": sum(tab.amount_cents for tab in open_tabs) / 100,
            "open_count": len(open_tabs),
            "is_mock": is_mock,
            "tabs": [credit_tab_state(tab) for tab in open_tabs + paid_tabs],
        }

    @_app.post("/api/credit-tabs", status_code=201)
    def create_credit_tab(payload: CreditTabInput, request: Request, user: AuthUser = Depends(browser_auth.require_user)):
        check_pos_post(request)
        user_id = UUID(str(user.id))
        check_sale_rate(user_id)
        is_mock = codi_mode_for(user_id) == "DEMO"
        tab = CreditTab(
            id=uuid4(),
            user_id=user_id,
            customer_name=payload.customer_name,
            phone=payload.phone,
            concept=payload.concept.strip() or "Fiado PuntoCero",
            amount_cents=int(payload.amount * 100),
            status=TAB_OPEN,
            created_at=time(),
            is_mock=is_mock,
        )
        with Session(engine, expire_on_commit=False) as session, session.begin():
            session.add(tab)
        return {"tab": credit_tab_state(tab)}

    @_app.post("/api/credit-tabs/{tab_id}/charge-push", status_code=201)
    async def charge_credit_tab_push(tab_id: UUID, payload: TabChargeInput, request: Request, response: Response,
                                     user: AuthUser = Depends(browser_auth.require_user)):
        check_pos_post(request)
        user_id = UUID(str(user.id))
        mode = codi_mode_for(user_id)
        require_codi_enabled(mode)
        check_sale_rate(user_id)
        is_mock = mode == "DEMO"

        def load_tab() -> CreditTab:
            with Session(engine) as session:
                tab = find_credit_tab(session, tab_id, user_id, is_mock)
                if tab.status != TAB_OPEN:
                    raise HTTPException(409, "Esta cuenta ya está liquidada o cancelada.")
                return tab

        tab = await run_in_threadpool(load_tab)
        concept = f"Libretita {tab.customer_name}"[:40]
        charge, created = await run_in_threadpool(
            record_push_charge,
            tab.amount_cents,
            tab.phone,
            concept,
            payload.request_id,
            user_id,
            is_mock,
            credit_tab_id=tab.id,
        )
        if not created:
            response.status_code = 200
            return payment_state(charge, request, settings)
        if not is_mock:
            charge = await dispatch_pey_push(charge, tab.phone, request)
        return payment_state(charge, request, settings)

    @_app.post("/api/credit-tabs/{tab_id}/charge-qr", status_code=201)
    async def charge_credit_tab_qr(tab_id: UUID, payload: TabChargeInput, request: Request, response: Response,
                                   user: AuthUser = Depends(browser_auth.require_user)):
        check_pos_post(request)
        user_id = UUID(str(user.id))
        mode = codi_mode_for(user_id)
        require_codi_enabled(mode)
        check_sale_rate(user_id)
        is_mock = mode == "DEMO"

        def load_tab() -> CreditTab:
            with Session(engine) as session:
                tab = find_credit_tab(session, tab_id, user_id, is_mock)
                if tab.status != TAB_OPEN:
                    raise HTTPException(409, "Esta cuenta ya está liquidada o cancelada.")
                return tab

        tab = await run_in_threadpool(load_tab)
        qr_payload = CodiChargeInput(
            amount=(Decimal(tab.amount_cents) / Decimal(100)).quantize(Decimal("0.01")),
            concept=f"Libretita {tab.customer_name}"[:40],
            request_id=payload.request_id,
        )
        charge, created = await run_in_threadpool(
            record_charge, qr_payload, user_id, is_mock, credit_tab_id=tab.id,
        )
        if not created:
            response.status_code = 200
            if not charge.is_mock and charge.status == PENDING and charge.pey_qr_id is None:
                raise HTTPException(409, "Este cobro todavía se está generando. Revisa Corte en unos segundos.")
            return payment_state(charge, request, settings)
        if not is_mock:
            charge = await dispatch_pey_qr(charge, request)
        return payment_state(charge, request, settings)

    @_app.post("/api/credit-tabs/{tab_id}/pay-cash", status_code=201)
    def pay_credit_tab_cash(tab_id: UUID, payload: TabCashInput, request: Request, response: Response,
                            user: AuthUser = Depends(browser_auth.require_user)):
        check_pos_post(request)
        user_id = UUID(str(user.id))
        check_sale_rate(user_id)
        is_mock = codi_mode_for(user_id) == "DEMO"
        with Session(engine, expire_on_commit=False) as session, session.begin():
            tab = find_credit_tab(session, tab_id, user_id, is_mock)
            lookup = select(Charge).where(Charge.user_id == user_id, Charge.request_id == payload.request_id)
            existing = session.scalar(lookup)
            if existing is not None:
                if existing.payment_method != CASH or existing.credit_tab_id != tab.id:
                    raise HTTPException(409, "Esta referencia ya se usó para otra venta.")
                response.status_code = 200
                return {"tab": credit_tab_state(tab), "charge": payment_state(existing, request, settings)}
            if tab.status != TAB_OPEN:
                raise HTTPException(409, "Esta cuenta ya está liquidada o cancelada.")
            now = time()
            concept = f"Libretita {tab.customer_name}"[:40]
            statement = insert_for(engine)(Charge).values(
                id=uuid4().hex, public_token=uuid4().hex, user_id=user_id,
                request_id=payload.request_id, payment_method=CASH, is_mock=False,
                amount_cents=tab.amount_cents, concept=concept, status=COMPLETED,
                commission_saved_cents=0, created_at=now, completed_at=now,
                credit_tab_id=tab.id,
            )
            created_charge = session.scalar(statement.returning(Charge))
            if created_charge is None or created_charge.reference > 9_999_999:
                raise HTTPException(503, "No pudimos registrar el pago en efectivo.")
            tab.status = TAB_PAID
            tab.last_charge_id = created_charge.id
            tab.paid_at = now
            return {"tab": credit_tab_state(tab), "charge": payment_state(created_charge, request, settings)}

    @_app.post("/api/credit-tabs/{tab_id}/cancel")
    def cancel_credit_tab(tab_id: UUID, request: Request, user: AuthUser = Depends(browser_auth.require_user)):
        check_pos_post(request)
        user_id = UUID(str(user.id))
        is_mock = codi_mode_for(user_id) == "DEMO"
        with Session(engine, expire_on_commit=False) as session, session.begin():
            tab = find_credit_tab(session, tab_id, user_id, is_mock)
            if tab.status != TAB_OPEN:
                raise HTTPException(409, "Solo se pueden cancelar cuentas pendientes.")
            tab.status = TAB_CANCELED
            return {"tab": credit_tab_state(tab)}

    @_app.get("/api/charges/{charge_id}")
    def status(charge_id: str, request: Request, user: AuthUser = Depends(browser_auth.require_user)):
        return get_state(charge_id, request, UUID(str(user.id)))

    def cancel(charge_id: str, request: Request, user_id: UUID) -> dict:
        with Session(engine, expire_on_commit=False) as session, session.begin():
            charge = find_charge(session, charge_id, user_id)
            if charge.payment_method not in (CODI, CODI_PUSH):
                raise HTTPException(409, "Las ventas en efectivo no se cancelan desde aquí.")
            session.execute(update(Charge).where(
                Charge.id == charge.id, Charge.user_id == user_id, Charge.status == PENDING,
            ).values(status=FAILED))
            session.refresh(charge)
            return payment_state(charge, request, settings)

    @_app.post("/api/charges/{charge_id}/cancel")
    def cancel_charge(charge_id: str, request: Request, user: AuthUser = Depends(browser_auth.require_user)):
        # Libera la caja cuando el cliente decide pagar de otra forma. Si Pey notifica después un pago
        # de este QR, el webhook lo registra igual como cobrado: el dinero recibido nunca se pierde.
        check_pos_post(request)
        return cancel(charge_id, request, UUID(str(user.id)))

    @_app.get("/api/charges/{charge_id}/stream")
    async def stream(charge_id: str, request: Request, response: Response, user: AuthUser = Depends(browser_auth.require_user)):
        user_id = UUID(str(user.id))
        if stream_counts.get(user_id, 0) >= MAX_STREAMS_PER_USER:
            raise HTTPException(429, "Hay demasiadas pantallas esperando cobros. Cierra alguna y reintenta.")
        first = await run_in_threadpool(get_state, charge_id, request, user_id)

        async def events():
            # Se cuenta dentro del generador para que el finally siempre lo descuente.
            stream_counts[user_id] = stream_counts.get(user_id, 0) + 1
            snapshot = first
            previous = None
            ping_at = time() + 15
            # Cerrar periódicamente obliga al navegador a reconectar, y con ello a revalidar la sesión.
            close_at = time() + STREAM_MAX_SECONDS
            try:
                yield "retry: 3000\n\n"
                while not await request.is_disconnected():
                    marker = (snapshot["status"], snapshot["qr_expired"])
                    if marker != previous:
                        data = json.dumps(snapshot, ensure_ascii=False, separators=(",", ":"))
                        yield f"event: charge\ndata: {data}\n\n"
                        previous = marker
                    if snapshot["status"] != PENDING or time() >= close_at:
                        return
                    if time() >= ping_at:
                        # Un evento con nombre (no un comentario) permite al navegador detectar un stream colgado.
                        yield "event: ping\ndata: {}\n\n"
                        ping_at = time() + 15
                    await asyncio.sleep(STREAM_INTERVAL)
                    try:
                        snapshot = await run_in_threadpool(get_state, charge_id, request, user_id)
                    except SQLAlchemyError:
                        return
            finally:
                remaining = stream_counts.get(user_id, 1) - 1
                if remaining > 0:
                    stream_counts[user_id] = remaining
                else:
                    stream_counts.pop(user_id, None)

        streaming = StreamingResponse(events(), media_type="text/event-stream", headers={"X-Accel-Buffering": "no"})
        for cookie in response.headers.getlist("set-cookie"):
            streaming.headers.append("set-cookie", cookie)
        return streaming

    @_app.post("/api/webhooks/pey")
    async def pey_webhook(request: Request):
        if verifier is None:
            raise HTTPException(404, "El webhook de Pey está inactivo.")

        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > 64 * 1024:
                raise HTTPException(413, "El webhook supera el tamaño permitido.")
            body.extend(chunk)

        try:
            verifier.verify(bytes(body), dict(request.headers), json_parse=False)
        except WebhookVerificationError:
            raise HTTPException(401, "Firma de webhook inválida.") from None
        try:
            payload = json.loads(body, parse_float=Decimal)
            if not isinstance(payload, dict) or not isinstance(payload.get("type"), str):
                raise ValueError
            event_type = payload["type"]
            if event_type == "bank.account.updated":
                event = PeyBankEvent.model_validate(payload)
            elif event_type == "codi.qr.payment_received":
                event = PeyPaymentEvent.model_validate(payload)
            elif event_type == "codi.pn.payment_received":
                event = PeyPushPaymentEvent.model_validate(payload)
            else:
                return {"status": "ignored"}
        except ValueError:
            raise HTTPException(400, "Datos de webhook inválidos.") from None

        webhook_id = request.headers["webhook-id"]
        try:
            if isinstance(event, PeyBankEvent):
                await run_in_threadpool(apply_bank_event, engine, event)
            else:
                await run_in_threadpool(save_pey_payment, engine, event, webhook_id, legacy_owner)
        except HTTPException as error:
            if error.status_code != 409:
                raise  # 503: el QR o la cuenta aún no se guardan; Pey debe reintentar.
            # Un rechazo definitivo no se arregla reintentando. Responder 409 haría que Pey insistiera
            # hasta deshabilitar el endpoint y se perderían también los pagos válidos. Se guarda la
            # evidencia para conciliar a mano y se confirma la recepción.
            await run_in_threadpool(record_webhook_rejection, engine, webhook_id, event, str(error.detail))
            LOGGER.error("Aviso de Pey sin conciliar (%s). Revisa la tabla pey_webhook_rejections.", error.detail)
            return {"status": "rejected"}
        return {"status": "ok"}

    @_app.get("/api/transactions")
    def transaction_history(request: Request, user: AuthUser = Depends(browser_auth.require_user)):
        bounds = today_bounds()
        user_id = UUID(str(user.id))
        with Session(engine) as session:
            settle_due_charges(session, True, user_id=user_id)
            settle_due_charges(session, False, user_id=user_id)
            charges = daily_charges(session, user_id, bounds)
            return {
                "transactions": [payment_state(charge, request, settings) for charge in charges],
                **daily_totals(charges, bounds),
            }

    def render_qr(status: str, qr_data: str | None, response: Response, qr_expired: bool = False) -> Response:
        if status != PENDING or not qr_data or qr_expired:
            raise HTTPException(409, "Este cobro ya no tiene un QR disponible.")

        image = qrcode.make(qr_data, image_factory=SvgPathFillImage)
        content = BytesIO()
        image.save(content)
        result = Response(content.getvalue(), media_type="image/svg+xml", headers=NO_STORE)
        for cookie in response.headers.getlist("set-cookie"):
            result.headers.append("set-cookie", cookie)
        return result

    @_app.get("/api/charges/{charge_id}/qr")
    def qr_image(charge_id: str, request: Request, response: Response, user: AuthUser = Depends(browser_auth.require_user)):
        snapshot = get_state(charge_id, request, UUID(str(user.id)))
        return render_qr(snapshot["status"], snapshot["qr_data"], response, snapshot["qr_expired"])

    @_app.get("/pago/{public_token}/qr")
    def payment_qr(public_token: str, response: Response):
        charge = get_public_charge(public_token)
        return render_qr(charge["status"], charge["qr_data"], response, charge["qr_expired"])

    @_app.get("/pago/{public_token}", response_class=HTMLResponse)
    def payment_page(public_token: str):
        charge = get_public_charge(public_token)
        token = escape(public_token)
        status = charge["status"]
        refresh = ""
        if status == COMPLETED:
            detail = "<p class=ok>El cobro simulado está confirmado.</p>" if charge["is_mock"] else "<p class=ok>✓ El pago está confirmado.</p>"
        elif status != PENDING or not charge["qr_data"]:
            detail = "<p>Ya no está disponible este QR. Solicita un nuevo cobro al comercio.</p>"
        elif charge["qr_expired"]:
            detail = "<p>El QR venció. Si ya autorizaste el pago, espera la confirmación en esta página.</p>"
            refresh = '<meta http-equiv="refresh" content="10">'
        else:
            if charge["is_mock"]:
                notice = "Demostración. El QR de prueba no permite pagos bancarios."
            else:
                notice = ("Escanea el QR en la sección CoDi de tu app bancaria. Si abriste este enlace en tu "
                          "celular, descarga la imagen y cárgala desde la opción de leer QR de tu banco.")
            detail = (
                f'<img src="/pago/{token}/qr" alt="Código QR del cobro" width="240" height="240">'
                f"<p>{notice}</p>"
                f'<p><a href="/pago/{token}/qr" download="cobro-{charge["reference"]}.svg">Descargar QR</a></p>'
                '<details class="guide"><summary>¿Cómo pago con mi banco?</summary><ul>'
                '<li><strong>BBVA:</strong> App BBVA → CoDi® → Pagar / Escanear QR.</li>'
                '<li><strong>Banco Azteca:</strong> App → CoDi® → Pagar con QR.</li>'
                '<li><strong>Santander:</strong> SuperMóvil → CoDi® → Pagar.</li>'
                '<li><strong>Banorte:</strong> Banorte Móvil → CoDi® → Pagar con QR.</li>'
                '<li><strong>Banamex / HSBC / Scotiabank:</strong> CoDi® → Pagar.</li>'
                '</ul></details>'
                "<p class=muted>Esta página se actualiza sola al confirmarse el pago.</p>"
            )
            refresh = '<meta http-equiv="refresh" content="10">'
        # El concepto es una nota interna del comercio y el enlace se reenvía: sólo se muestra la referencia.
        return HTMLResponse(f"""<!doctype html>
<html lang="es-MX"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">{refresh}
<title>Cobro · PuntoCero</title><style>
body {{ margin: 0; min-height: 100dvh; display: grid; place-items: center; background: #f0f8f3; color: #14382b; font: 1rem system-ui, sans-serif; }}
main {{ box-sizing: border-box; width: min(100% - 2rem, 420px); padding: 2rem; text-align: center; border-radius: 1.5rem; background: white; }}
img {{ max-width: 100%; height: auto; }} h1 {{ margin: .5rem 0; }} p {{ overflow-wrap: anywhere; }}
a {{ color: #14382b; font-weight: 600; }} .muted {{ color: #4b6b5f; font-size: .9rem; }} .ok {{ font-size: 1.25rem; font-weight: 700; }}
.guide {{ margin: 1rem 0; padding: .75rem 1rem; border-radius: .75rem; background: #f6f8ed; text-align: left; font-size: .88rem; }}
.guide summary {{ cursor: pointer; font-weight: 700; }} .guide ul {{ margin: .5rem 0 0; padding-left: 1.1rem; }} .guide li {{ margin: .25rem 0; }}
</style></head><body><main><strong>PuntoCero</strong>
<h1>${charge["amount_cents"] / 100:,.2f} MXN</h1>
<p>Referencia {charge["reference"]}</p>{detail}
</main></body></html>""", headers={
            "Content-Security-Policy": "default-src 'none'; img-src 'self'; style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'",
            "Referrer-Policy": "no-referrer",
        })

    return _app
