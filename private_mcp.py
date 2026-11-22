from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from hashlib import sha256
from hmac import compare_digest
import logging
import os
import re
from typing import Annotated, Any
from uuid import UUID

from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from pydantic import Field
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import Response
from starlette.types import Receive, Scope, Send


LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class MCPAccess:
    user_id: UUID
    token_sha256: bytes

    @classmethod
    def from_env(cls) -> MCPAccess | None:
        user_id = os.getenv("PUNTOCERO_MCP_USER_ID", "").strip()
        digest = os.getenv("PUNTOCERO_MCP_TOKEN_SHA256", "").strip()
        if not user_id and not digest:
            return None
        try:
            if not re.fullmatch(r"[0-9a-fA-F]{64}", digest):
                raise ValueError
            return cls(UUID(user_id), bytes.fromhex(digest))
        except ValueError:
            raise ValueError("Configura el usuario y el hash SHA-256 del token de MCP.") from None


class PrivateMCP:
    def __init__(
        self,
        access: MCPAccess,
        public_base_url: str,
        read_account: Callable[[UUID], dict],
        read_daily_sales: Callable[[UUID], dict],
        read_sale: Callable[[UUID, int], dict | None],
    ):
        self.access = access
        self.public_origin = public_base_url.rstrip("/")
        server = FastMCP(
            "PuntoCero",
            instructions="Consulta privada de ventas y activación CoDi para un solo comercio autorizado.",
            stateless_http=True,
            json_response=True,
            max_request_body_size=16_384,
            # The outer ASGI endpoint validates the configured public Origin and bearer.
            transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
        )
        read_only = ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False)

        @server.tool(annotations=read_only)
        async def estado_cuenta_codi() -> dict[str, Any]:
            """Consulta el estado de activación CoDi del comercio autorizado."""
            return await read_from_database(read_account, access.user_id)

        @server.tool(annotations=read_only)
        async def resumen_ventas_hoy() -> dict[str, Any]:
            """Consulta el corte de hoy en pesos mexicanos y los totales de simulación."""
            return await read_from_database(read_daily_sales, access.user_id)

        @server.tool(annotations=read_only)
        async def estado_venta(referencia: Annotated[int, Field(ge=1, le=9_999_999)]) -> dict[str, Any]:
            """Consulta monto, método y estado de una venta por su referencia en Caja o Corte."""
            sale = await read_from_database(read_sale, access.user_id, referencia)
            return sale if sale is not None else {"encontrada": False}

        server.streamable_http_app()
        self.manager = server.session_manager

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        headers = Headers(scope=scope)
        origins = headers.getlist("origin")
        if origins and origins != [self.public_origin]:
            await Response(status_code=403, headers={"Cache-Control": "no-store"})(scope, receive, send)
            return

        authorization = headers.getlist("authorization")
        scheme, _, token = authorization[0].partition(" ") if len(authorization) == 1 else ("", "", "")
        if not (
            scheme.lower() == "bearer"
            and re.fullmatch(r"[A-Za-z0-9_-]{43,128}", token)
            and compare_digest(sha256(token.encode("ascii")).digest(), self.access.token_sha256)
        ):
            await Response(status_code=401, headers={
                "Cache-Control": "no-store", "WWW-Authenticate": "Bearer",
            })(scope, receive, send)
            return

        async def send_without_cache(message):
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message)["Cache-Control"] = "no-store"
            await send(message)

        await self.manager.handle_request(scope, receive, send_without_cache)


async def read_from_database(reader, *args):
    try:
        return await run_in_threadpool(reader, *args)
    except SQLAlchemyError:
        LOGGER.warning("El MCP de PuntoCero no pudo consultar la base de datos.")
        raise ToolError("No se pudo consultar PuntoCero. Intenta de nuevo.") from None
