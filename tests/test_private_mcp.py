import os
import unittest
from contextlib import asynccontextmanager
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from time import time
from unittest.mock import patch
from uuid import uuid4

from mcp.types import LATEST_PROTOCOL_VERSION
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from starlette.applications import Starlette
from starlette.routing import Route
from starlette.testclient import TestClient

from app import CASH, COMPLETED, Charge, Settings, create_app
from private_mcp import MCPAccess, PrivateMCP


class PrivateMCPTests(unittest.TestCase):
    def setUp(self):
        self.token = "t" * 43
        self.user_id = uuid4()
        self.sale_id = uuid4().hex
        self.reference = 1
        self.origin = "https://puntocero.test"

        def read_account(user_id):
            self.assertEqual(user_id, self.user_id)
            return {"status": "ACTIVE"}

        def read_daily_sales(user_id):
            self.assertEqual(user_id, self.user_id)
            return {"total_ventas": 10}

        def read_sale(user_id, reference):
            self.assertEqual(user_id, self.user_id)
            return {"encontrada": True, "amount": 10} if reference == self.reference else None

        endpoint = PrivateMCP(
            MCPAccess(self.user_id, sha256(self.token.encode()).digest()), self.origin,
            read_account, read_daily_sales, read_sale,
        )

        @asynccontextmanager
        async def lifespan(_app):
            async with endpoint.manager.run():
                yield

        self.app = Starlette(routes=[Route("/mcp", endpoint)], lifespan=lifespan)
        self.auth = {"Authorization": "Bearer " + self.token}

    @staticmethod
    def rpc(client, method, params=None, **headers):
        body = {"jsonrpc": "2.0", "id": 1, "method": method}
        if params is not None:
            body["params"] = params
        return client.post("/mcp", json=body, headers={
            "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": LATEST_PROTOCOL_VERSION,
            **headers,
        })

    def test_rejects_missing_wrong_bearer_and_foreign_origin(self):
        with TestClient(self.app) as client:
            self.assertEqual(self.rpc(client, "tools/list").status_code, 401)
            self.assertEqual(self.rpc(client, "tools/list", Authorization="Bearer " + "b" * 43).status_code, 401)
            self.assertEqual(self.rpc(client, "tools/list", Origin="https://elsewhere.test", **self.auth).status_code, 403)

    def test_protocol_tools_are_read_only_and_scoped_to_configured_commerce(self):
        with TestClient(self.app) as client:
            initialized = self.rpc(client, "initialize", {
                "protocolVersion": LATEST_PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "PuntoCero test", "version": "1"},
            }, **self.auth)
            self.assertEqual(initialized.json()["result"]["serverInfo"]["name"], "PuntoCero")
            tools = self.rpc(client, "tools/list", **self.auth)
            self.assertEqual(tools.headers["cache-control"], "no-store")
            items = tools.json()["result"]["tools"]
            self.assertEqual({item["name"] for item in items}, {
                "estado_cuenta_codi", "resumen_ventas_hoy", "estado_venta",
            })
            self.assertTrue(all(item["annotations"]["readOnlyHint"] for item in items))

            for name, arguments, expected in (
                ("estado_cuenta_codi", {}, {"status": "ACTIVE"}),
                ("resumen_ventas_hoy", {}, {"total_ventas": 10}),
                ("estado_venta", {"referencia": self.reference}, {"encontrada": True, "amount": 10}),
                ("estado_venta", {"referencia": 2}, {"encontrada": False}),
            ):
                with self.subTest(name=name, arguments=arguments):
                    response = self.rpc(client, "tools/call", {"name": name, "arguments": arguments}, **self.auth)
                    self.assertEqual(response.json()["result"]["structuredContent"], expected)

    def test_environment_opt_in_requires_hash_and_user(self):
        with patch.dict(os.environ, {"PUNTOCERO_MCP_USER_ID": "", "PUNTOCERO_MCP_TOKEN_SHA256": ""}):
            self.assertIsNone(MCPAccess.from_env())
        with patch.dict(os.environ, {"PUNTOCERO_MCP_USER_ID": str(self.user_id), "PUNTOCERO_MCP_TOKEN_SHA256": "broken"}):
            with self.assertRaises(ValueError):
                MCPAccess.from_env()

    def test_puntocero_mount_aggregates_only_the_token_owners_sales(self):
        directory = self.enterContext(TemporaryDirectory())
        database = Path(directory) / "mcp.sqlite3"
        settings = Settings(
            database_path=database, supabase_url="https://fixture.supabase.co",
            supabase_publishable_key="fixture-publishable-key",
        )
        environment = {
            "PUNTOCERO_MCP_USER_ID": str(self.user_id),
            "PUNTOCERO_MCP_TOKEN_SHA256": sha256(self.token.encode()).hexdigest(),
        }
        foreign_sale = uuid4().hex
        with patch.dict(os.environ, environment), TestClient(create_app(settings)) as client:
            engine = create_engine(f"sqlite:///{database.as_posix()}", hide_parameters=True)
            try:
                with Session(engine) as session, session.begin():
                    for reference, user, sale, cents in (
                        (self.reference, self.user_id, self.sale_id, 2300), (2, uuid4(), foreign_sale, 900),
                    ):
                        session.add(Charge(
                            reference=reference, id=sale, user_id=user, public_token=uuid4().hex, amount_cents=cents,
                            status=COMPLETED, payment_method=CASH, concept="Venta de prueba", is_mock=False,
                            created_at=time(), completed_at=time(), request_id=uuid4(),
                        ))
            finally:
                engine.dispose()
            totals = self.rpc(client, "tools/call", {"name": "resumen_ventas_hoy", "arguments": {}}, **self.auth)
            self.assertEqual(totals.json()["result"]["structuredContent"]["total_efectivo"], 23)
            sale = self.rpc(client, "tools/call", {"name": "estado_venta", "arguments": {"referencia": 2}}, **self.auth)
            self.assertEqual(sale.json()["result"]["structuredContent"], {"encontrada": False})

        with patch.dict(os.environ, dict.fromkeys(environment, "")), TestClient(create_app(settings)) as client:
            self.assertEqual(self.rpc(client, "tools/list", **self.auth).status_code, 404)


if __name__ == "__main__":
    unittest.main()
