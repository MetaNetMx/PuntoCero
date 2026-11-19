from __future__ import annotations

import asyncio
import json
import logging
import os
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from html import escape
from io import BytesIO
from pathlib import Path
from secrets import compare_digest
from time import time
from typing import Annotated, Literal
from urllib.parse import urlsplit
from uuid import uuid4
from zoneinfo import ZoneInfo

import httpx
import qrcode
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator
from qrcode.image.svg import SvgPathFillImage
from sqlalchemy import ForeignKey, Index, URL, create_engine, or_, select, update
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column
from standardwebhooks.webhooks import Webhook, WebhookVerificationError


ROOT = Path(__file__).resolve().parent
STATIC = ROOT / "static"
DEFAULT_DB = ROOT / "data" / "puntocero.sqlite3"
MEXICO_CITY = ZoneInfo("America/Mexico_City")
PEY_URL = "https://api.pey.mx/codi/qr"
QR_DURATION = 600
COMMISSION_RATE = Decimal("0.0406")
NO_STORE = {"Cache-Control": "no-store"}
PENDING, COMPLETED, FAILED = "PENDING", "COMPLETED", "FAILED"
LOGGER = logging.getLogger(__name__)
Amount = Annotated[Decimal, Field(ge=1, le=999999.99, decimal_places=2, allow_inf_nan=False)]
basic = HTTPBasic(auto_error=False, realm="PuntoCero")


@dataclass(frozen=True)
class Settings:
    database_path: Path = DEFAULT_DB
    mock_payment: bool = True
    mock_delay: float = 3.0
    pey_api_key: str = ""
    pey_webhook_secret: str = ""
    pos_access_password: str = ""
    public_base_url: str = ""

    @classmethod
    def from_env(cls) -> Settings:
        mode = os.getenv("MOCK_PAYMENT", "true").strip().lower()
        if mode not in {"true", "false", "1", "0"}:
            raise ValueError("MOCK_PAYMENT debe ser true o false.")
        db_path = Path(os.getenv("PUNTOCERO_DB_PATH") or DEFAULT_DB)
        return cls(
            database_path=db_path if db_path.is_absolute() else ROOT / db_path,
            mock_payment=mode in {"true", "1"},
            pey_api_key=os.getenv("PEY_API_KEY", "").strip(),
            pey_webhook_secret=os.getenv("PEY_WEBHOOK_SECRET", "").strip(),
            pos_access_password=os.getenv("POS_ACCESS_PASSWORD", ""),
            public_base_url=os.getenv("PUBLIC_BASE_URL", "").strip(),
        )

    def validate(self) -> None:
        if not self.mock_payment:
            if not all((self.pey_api_key, self.pey_webhook_secret, self.pos_access_password, self.public_base_url)):
                raise ValueError("Configura PEY_API_KEY, PEY_WEBHOOK_SECRET, POS_ACCESS_PASSWORD y PUBLIC_BASE_URL para modo real.")
        if self.pos_access_password and (not self.pos_access_password.isascii() or not self.pos_access_password.strip()):
            raise ValueError("POS_ACCESS_PASSWORD debe contener caracteres ASCII.")

        if self.public_base_url:
            origin = urlsplit(self.public_base_url)
            local_demo = self.mock_payment and origin.hostname in {"localhost", "127.0.0.1", "::1"}
            allowed_schemes = {"http", "https"} if local_demo else {"https"}
            if (
                origin.scheme not in allowed_schemes or not origin.hostname or origin.username
                or origin.password or origin.path not in {"", "/"} or origin.query or origin.fragment
            ):
                raise ValueError("PUBLIC_BASE_URL debe ser el origen público, por ejemplo https://puntocero.example.")
            if not local_demo and not self.pos_access_password:
                raise ValueError("Configura POS_ACCESS_PASSWORD para publicar el mostrador.")


class Base(DeclarativeBase):
    pass


class Charge(Base):
    __tablename__ = "transactions"
    __table_args__ = (
        Index("ix_transactions_mode_date", "is_mock", "created_at"),
        Index("ix_transactions_mock_due", "is_mock", "status", "mock_due_at"),
        Index("ix_transactions_expiration", "is_mock", "status", "expires_at"),
    )

    reference: Mapped[int] = mapped_column(primary_key=True)
    id: Mapped[str] = mapped_column(unique=True)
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


class PeyPayment(Base):
    __tablename__ = "pey_payments"

    transaction_id: Mapped[str] = mapped_column(primary_key=True)
    webhook_id: Mapped[str] = mapped_column(unique=True)
    charge_id: Mapped[str] = mapped_column(ForeignKey("transactions.id"))
    amount_cents: Mapped[int]
    paid_at: Mapped[float]


class ChargeInput(BaseModel):
    amount: Amount
    concept: str = Field(default="", max_length=40)

    @field_validator("amount", mode="before")
    @classmethod
    def require_number(cls, value):
        if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
            raise ValueError("El monto debe ser numérico.")
        return value


class PeyQR(BaseModel):
    id: str = Field(min_length=1, max_length=128)
    qrString: str = Field(min_length=1)

    @field_validator("qrString")
    @classmethod
    def limit_qr_bytes(cls, value: str) -> str:
        if len(value.encode("utf-8")) > 2_000:
            raise ValueError("El payload CoDi supera la capacidad del QR.")
        return value


class PeyPaymentEvent(BaseModel):
    type: Literal["codi.qr.payment_received"]
    codiQrId: str = Field(min_length=1, max_length=128)
    transactionId: str = Field(min_length=1, max_length=128)
    amount: Amount
    datePaid: int = Field(ge=0, le=253402300799, strict=True)


def to_iso(timestamp: float | None) -> str | None:
    return datetime.fromtimestamp(timestamp, UTC).isoformat().replace("+00:00", "Z") if timestamp is not None else None


def saved_cents(amount_cents: int) -> int:
    return int((Decimal(amount_cents) * COMMISSION_RATE).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def payment_state(charge: Charge, request: Request, settings: Settings) -> dict:
    payment_path = request.url_for("payment_page", charge_id=charge.id)
    payment_url = str(payment_path)
    if settings.public_base_url:
        payment_url = settings.public_base_url.rstrip("/") + payment_path.path
    return {
        "id": charge.id,
        "amount": charge.amount_cents / 100,
        "concept": charge.concept,
        "reference": str(charge.reference),
        "status": charge.status,
        "commission_saved": charge.commission_saved_cents / 100,
        "qr_data": charge.qr_data,
        "payment_url": payment_url,
        "created_at": to_iso(charge.created_at),
        "completed_at": to_iso(charge.completed_at),
        "expires_at": to_iso(charge.expires_at),
    }


def find_charge(session: Session, charge_id: str, is_mock: bool) -> Charge:
    charge = session.scalar(select(Charge).where(Charge.id == charge_id, Charge.is_mock == is_mock))
    if charge is None:
        raise HTTPException(404, "No encontramos ese cobro.")
    return charge


def settle_due_charges(session: Session, is_mock: bool) -> None:
    deadline = Charge.mock_due_at if is_mock else Charge.expires_at
    conditions = (Charge.is_mock == is_mock, Charge.status == PENDING, deadline <= time())
    due_charges = session.scalars(select(Charge).where(*conditions)).all()
    for charge in due_charges:
        values = {"status": FAILED}
        if is_mock:
            values = {
                "status": COMPLETED,
                "completed_at": charge.mock_due_at,
                "commission_saved_cents": saved_cents(charge.amount_cents),
            }
        session.execute(update(Charge).where(Charge.id == charge.id, *conditions).values(**values))
    if due_charges:
        session.commit()


def save_pey_payment(engine, event: PeyPaymentEvent, webhook_id: str) -> None:
    with Session(engine) as session, session.begin():
        charge = session.scalar(select(Charge).where(Charge.pey_qr_id == event.codiQrId, Charge.is_mock.is_(False)))
        if charge is None:
            # Pey may deliver the event before the QR returned by its API is recorded.
            raise HTTPException(503, "No se encontró todavía el QR CoDi notificado.")
        amount_cents = int(event.amount * 100)
        if charge.amount_cents != amount_cents:
            raise HTTPException(409, "El monto recibido no coincide con el cobro.")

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
        if not updated.rowcount:
            LOGGER.warning("Un QR de PuntoCero recibió más de un pago. Revisa la tabla pey_payments para conciliar.")


def create_app(settings: Settings | None = None, *, pey_transport: httpx.AsyncBaseTransport | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    settings.validate()
    engine = create_engine(URL.create("sqlite", database=str(settings.database_path)))
    verifier = None if settings.mock_payment else Webhook(settings.pey_webhook_secret)

    def refresh_store() -> None:
        with Session(engine) as session:
            settle_due_charges(session, settings.mock_payment)

    async def run_refresh() -> None:
        database_unavailable = False
        while True:
            try:
                await run_in_threadpool(refresh_store)
                database_unavailable = False
            except OperationalError:
                if not database_unavailable:
                    LOGGER.warning("SQLite no está disponible para actualizar cobros. Se volverá a intentar.")
                    database_unavailable = True
                await asyncio.sleep(1)
            await asyncio.sleep(0.25)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        settings.database_path.parent.mkdir(parents=True, exist_ok=True)
        Base.metadata.create_all(engine)
        refresh_store()
        async with httpx.AsyncClient(transport=pey_transport, timeout=httpx.Timeout(8.0, connect=3.0)) as client:
            _app.state.pey = client
            scheduler = asyncio.create_task(run_refresh())
            try:
                yield
            finally:
                scheduler.cancel()
                await asyncio.gather(scheduler, return_exceptions=True)
                engine.dispose()

    _app = FastAPI(
        title="PuntoCero", lifespan=lifespan,
        docs_url=None, redoc_url=None, openapi_url=None,
    )
    _app.mount("/static", StaticFiles(directory=STATIC, check_dir=False), name="static")

    @_app.exception_handler(RequestValidationError)
    async def invalid_request(_request: Request, error: RequestValidationError):
        details = [{"loc": item["loc"], "msg": item["msg"], "type": item["type"]} for item in error.errors()]
        return JSONResponse(status_code=422, content={"detail": details})

    def require_pos(credentials: Annotated[HTTPBasicCredentials | None, Depends(basic)]) -> None:
        if not settings.pos_access_password:
            return
        user = credentials.username if credentials else ""
        password = credentials.password if credentials else ""
        matches_user = compare_digest(user.encode(), b"puntocero")
        matches_password = compare_digest(password.encode(), settings.pos_access_password.encode())
        if not (matches_user and matches_password):
            raise HTTPException(401, "Se requiere acceso al mostrador.", headers={"WWW-Authenticate": 'Basic realm="PuntoCero"'})

    pos_access = [Depends(require_pos)]

    @_app.middleware("http")
    async def prevent_caching(request: Request, call_next):
        response = await call_next(request)
        if request.url.path == "/" or request.url.path.startswith(("/api/", "/pago/")):
            response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @_app.get("/", dependencies=pos_access)
    def index():
        return FileResponse(STATIC / "index.html")

    @_app.get("/salud")
    def health():
        return {"status": "ok"}

    @_app.get("/service-worker.js")
    def service_worker():
        return FileResponse(STATIC / "service-worker.js", media_type="application/javascript", headers={"Cache-Control": "no-cache"})

    @_app.get("/api/config", dependencies=pos_access)
    def configuration():
        return {"mock_payment": settings.mock_payment}

    def get_state(charge_id: str, request: Request) -> dict:
        with Session(engine) as session:
            settle_due_charges(session, settings.mock_payment)
            charge = find_charge(session, charge_id, settings.mock_payment)
            return payment_state(charge, request, settings)

    def record_charge(payload: ChargeInput) -> Charge:
        now = time()
        charge_id = uuid4().hex
        charge = Charge(
            id=charge_id,
            amount_cents=int(payload.amount * 100),
            concept=payload.concept.strip() or "Venta PuntoCero",
            created_at=now,
            is_mock=settings.mock_payment,
            qr_data=f"PUNTOCERO:DEMO:{charge_id}" if settings.mock_payment else None,
            mock_due_at=now + settings.mock_delay if settings.mock_payment else None,
            expires_at=None if settings.mock_payment else now + QR_DURATION,
        )
        with Session(engine, expire_on_commit=False) as session, session.begin():
            session.add(charge)
            session.flush()
            if charge.reference > 9_999_999:
                raise HTTPException(503, "Se agotaron las referencias de cobro.")
        return charge

    def store_provider_result(charge: Charge, qr: PeyQR | None) -> Charge:
        with Session(engine, expire_on_commit=False) as session, session.begin():
            stored = find_charge(session, charge.id, False)
            if qr is None:
                stored.status = FAILED
            else:
                stored.pey_qr_id = qr.id
                stored.qr_data = qr.qrString
            return stored

    @_app.post("/api/charges", status_code=201, dependencies=pos_access)
    async def new_charge(payload: ChargeInput, request: Request):
        if settings.pos_access_password and settings.public_base_url:
            content_type = request.headers.get("content-type", "").partition(";")[0].strip().lower()
            if content_type != "application/json":
                raise HTTPException(415, "Envía el cobro como application/json.")
            origin = request.headers.get("origin")
            if origin is not None and origin != settings.public_base_url.rstrip("/"):
                raise HTTPException(403, "El origen de la solicitud no coincide con el del mostrador.")
        charge = await run_in_threadpool(record_charge, payload)
        if not settings.mock_payment:
            try:
                result = await request.app.state.pey.post(
                    PEY_URL,
                    headers={"Authorization": f"Bearer {settings.pey_api_key}"},
                    json={"amount": charge.amount_cents / 100, "concept": charge.concept,
                          "expiration": QR_DURATION, "numRef": str(charge.reference)},
                )
                result.raise_for_status()
                qr = PeyQR.model_validate(result.json())
            except (httpx.HTTPError, ValueError):
                await run_in_threadpool(store_provider_result, charge, None)
                raise HTTPException(502, "Pey no pudo generar el QR. Intenta de nuevo.") from None
            charge = await run_in_threadpool(store_provider_result, charge, qr)
        return payment_state(charge, request, settings)

    @_app.get("/api/charges/{charge_id}", dependencies=pos_access)
    def status(charge_id: str, request: Request):
        return get_state(charge_id, request)

    @_app.get("/api/charges/{charge_id}/stream", dependencies=pos_access)
    async def stream(charge_id: str, request: Request):
        first = await run_in_threadpool(get_state, charge_id, request)

        async def events():
            snapshot = first
            previous_status = None
            keepalive_at = time() + 15
            while not await request.is_disconnected():
                if snapshot["status"] != previous_status:
                    data = json.dumps(snapshot, ensure_ascii=False, separators=(",", ":"))
                    yield f"event: charge\ndata: {data}\n\n"
                    previous_status = snapshot["status"]
                if snapshot["status"] != PENDING:
                    return
                if time() >= keepalive_at:
                    yield ": keepalive\n\n"
                    keepalive_at = time() + 15
                await asyncio.sleep(0.25)
                snapshot = await run_in_threadpool(get_state, charge_id, request)

        return StreamingResponse(events(), media_type="text/event-stream", headers={"X-Accel-Buffering": "no"})

    @_app.post("/api/webhooks/pey")
    async def pey_webhook(request: Request):
        if verifier is None:
            raise HTTPException(404, "El webhook de Pey está inactivo en modo demo.")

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
            if payload["type"] != "codi.qr.payment_received":
                return {"status": "ignored"}
            event = PeyPaymentEvent.model_validate(payload)
        except ValueError:
            raise HTTPException(400, "Datos de webhook inválidos.") from None

        await run_in_threadpool(save_pey_payment, engine, event, request.headers["webhook-id"])
        return {"status": "ok"}

    @_app.get("/api/transactions", dependencies=pos_access)
    def transaction_history(request: Request):
        start_of_day = datetime.now(MEXICO_CITY).replace(hour=0, minute=0, second=0, microsecond=0)
        start = start_of_day.timestamp()
        end = (start_of_day + timedelta(days=1)).timestamp()
        with Session(engine) as session:
            settle_due_charges(session, settings.mock_payment)
            charges = session.scalars(select(Charge).where(
                Charge.is_mock == settings.mock_payment,
                or_(
                    (Charge.created_at >= start) & (Charge.created_at < end),
                    (Charge.completed_at >= start) & (Charge.completed_at < end),
                ),
            ).order_by(Charge.created_at.desc())).all()
            completed = [charge for charge in charges if charge.completed_at is not None and start <= charge.completed_at < end]
            return {
                "transactions": [payment_state(charge, request, settings) for charge in charges],
                "total_ventas": sum(charge.amount_cents for charge in completed) / 100,
                "total_ahorrado_comisiones": sum(charge.commission_saved_cents for charge in completed) / 100,
                "transacciones_exitosas": len(completed),
            }

    @_app.get("/api/charges/{charge_id}/qr")
    def qr_image(charge_id: str, request: Request):
        snapshot = get_state(charge_id, request)
        if snapshot["status"] != PENDING or not snapshot["qr_data"]:
            raise HTTPException(409, "Este cobro ya no tiene un QR disponible.")

        image = qrcode.make(snapshot["qr_data"], image_factory=SvgPathFillImage)
        content = BytesIO()
        image.save(content)
        return Response(content.getvalue(), media_type="image/svg+xml", headers=NO_STORE)

    @_app.get("/pago/{charge_id}", response_class=HTMLResponse)
    def payment_page(charge_id: str, request: Request):
        snapshot = get_state(charge_id, request)
        notice = "Demostración. El QR de prueba no permite pagos bancarios." if settings.mock_payment else "Escanea el QR en la sección CoDi de una app bancaria compatible."
        detail = f'<img src="/api/charges/{charge_id}/qr" alt="Código QR del cobro" width="240" height="240"><p>{notice}</p>'
        if snapshot["status"] == COMPLETED:
            detail = "<p>El cobro simulado está confirmado.</p>" if settings.mock_payment else "<p>El pago está confirmado.</p>"
        elif snapshot["status"] != PENDING or not snapshot["qr_data"]:
            detail = "<p>Ya no está disponible este QR. Solicita un nuevo cobro al comercio.</p>"
        return HTMLResponse(f"""<!doctype html>
<html lang="es-MX"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Cobro · PuntoCero</title><style>
body {{ margin: 0; min-height: 100dvh; display: grid; place-items: center; background: #f0f8f3; color: #14382b; font: 1rem system-ui, sans-serif; }}
main {{ box-sizing: border-box; width: min(100% - 2rem, 420px); padding: 2rem; text-align: center; border-radius: 1.5rem; background: white; }}
img {{ max-width: 100%; height: auto; }} h1 {{ margin: .5rem 0; }} p {{ overflow-wrap: anywhere; }}
</style></head><body><main><strong>PuntoCero</strong>
<h1>${snapshot['amount']:,.2f} MXN</h1><p>{escape(snapshot['concept'])}</p>{detail}
</main></body></html>""", headers={
            "Content-Security-Policy": "default-src 'none'; img-src 'self'; style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'",
            "Referrer-Policy": "no-referrer",
        })

    return _app


app = create_app()
