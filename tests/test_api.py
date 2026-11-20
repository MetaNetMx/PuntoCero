import base64
import hmac
import json
import sqlite3
import time
import unittest
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import httpx
from fastapi.testclient import TestClient

from app import LOCAL_ORIGIN, Settings, create_app


TEST_WEBHOOK_KEY = b"puntocero-test-fixture-key-only"
TEST_WEBHOOK_SECRET = "whsec_" + base64.b64encode(TEST_WEBHOOK_KEY).decode()
SUPABASE_URL = "https://demo.supabase.co"
SUPABASE_KEY = "sb_publishable_fixture_only"
HOSTED_ORIGIN = "https://puntocero.example"
ALFA = {
    "id": "7e23b7d6-0ae4-4817-96dc-77aa6d4c30e1",
    "email": "alfa@example.invalid",
    "user_metadata": {"name": "Comercio Alfa"},
}
BETA = {
    "id": "564f36b9-1ba8-4409-8134-f26d89e19fc3",
    "email": "beta@example.invalid",
    "user_metadata": {"name": "Comercio Beta"},
}
SUPABASE_USERS = {"fixture-access-alfa": ALFA, "fixture-access-beta": BETA}
PEY_QR_ID = "AB12CD34EF"
PEY_QR_PAYLOAD = '{"TYP":1,"v":"01","IDC":"AB12CD34EF"}'


def signed_webhook(payload, event_id):
    body = json.dumps(payload, separators=(",", ":")).encode()
    timestamp = str(int(time.time()))
    signed_message = f"{event_id}.{timestamp}.".encode() + body
    signature = base64.b64encode(hmac.digest(TEST_WEBHOOK_KEY, signed_message, "sha256"))
    return body, {
        "Content-Type": "application/json",
        "webhook-id": event_id,
        "webhook-timestamp": timestamp,
        "webhook-signature": f"v1,{signature.decode()}",
    }


class PuntoCeroApiTests(unittest.TestCase):
    def setUp(self):
        database_directory = self.enterContext(TemporaryDirectory())
        self.database_path = Path(database_directory) / "sales.sqlite3"

    def settings(self, **options):
        return Settings(
            database_path=self.database_path,
            supabase_url=SUPABASE_URL,
            supabase_publishable_key=SUPABASE_KEY,
            **options,
        )

    def auth_stub(self, request):
        self.assertEqual(request.method, "GET")
        self.assertEqual(str(request.url), f"{SUPABASE_URL}/auth/v1/user")
        self.assertEqual(request.headers["apikey"], SUPABASE_KEY)
        token = request.headers["Authorization"].removeprefix("Bearer ")
        user = SUPABASE_USERS.get(token)
        return httpx.Response(200, json=user) if user else httpx.Response(401)

    def mock_app(self, **options):
        return create_app(self.settings(**options), auth_transport=httpx.MockTransport(self.auth_stub))

    def real_app(self):
        def pey_stub(request):
            self.assertEqual(str(request.url), "https://api.pey.mx/codi/qr")
            self.assertEqual(request.method, "POST")
            self.assertEqual(request.headers["Authorization"], "Bearer pey-test-only")
            payload = json.loads(request.content)
            self.assertEqual(payload["amount"], 150.25)
            self.assertEqual(payload["concept"], "Pedido 42")
            self.assertEqual(payload["expiration"], 600)
            self.assertRegex(payload["numRef"], r"^[0-9]{1,7}$")
            return httpx.Response(201, json={"id": PEY_QR_ID, "qrString": PEY_QR_PAYLOAD})

        settings = self.settings(
            mock_payment=False,
            pey_api_key="pey-test-only",
            pey_webhook_secret=TEST_WEBHOOK_SECRET,
            real_owner_id=ALFA["id"],
            public_base_url=HOSTED_ORIGIN,
        )
        return create_app(
            settings,
            pey_transport=httpx.MockTransport(pey_stub),
            auth_transport=httpx.MockTransport(self.auth_stub),
        )

    @staticmethod
    def session_headers(user="alfa", *, hosted=False):
        prefix = "__Host-" if hosted else ""
        return {"Cookie": f"{prefix}puntocero_access=fixture-access-{user}"}

    def create_charge(self, client, amount=150.25, *, headers):
        response = client.post(
            "/api/charges", json={"amount": amount, "concept": "Pedido 42"}, headers=headers
        )
        self.assertTrue(response.is_success, response.text)
        charge = response.json()
        self.assertEqual(charge["amount"], amount)
        self.assertEqual(charge["status"], "PENDING")
        return charge

    def assert_shareable(self, client, charge):
        share_path = urlsplit(charge["payment_url"]).path
        self.assertRegex(share_path, r"^/pago/[0-9a-f]{32}$")
        self.assertNotEqual(share_path, f"/pago/{charge['id']}")
        self.assertEqual(client.get(f"/pago/{charge['id']}").status_code, 404)
        public_page = client.get(share_path)
        self.assertEqual(public_page.status_code, 200)
        self.assertNotIn(charge["id"], public_page.text)
        self.assertNotIn(charge["concept"], public_page.text)
        qr = client.get(f"{share_path}/qr")
        self.assertEqual(qr.status_code, 200)
        self.assertTrue(qr.headers["Content-Type"].startswith("image/"))

    def test_hosted_demo_requires_https_and_protects_the_register(self):
        with self.assertRaises(ValueError):
            self.mock_app(public_base_url=HOSTED_ORIGIN.replace("https", "http"))

        with TestClient(self.mock_app(public_base_url=HOSTED_ORIGIN), base_url=HOSTED_ORIGIN) as client:
            self.assertEqual(client.get("/").status_code, 200)
            self.assertEqual(client.get("/salud").json(), {"status": "ok"})
            for path in ("/api/config", "/api/transactions"):
                self.assertEqual(client.get(path).status_code, 401)
            self.assertEqual(client.post("/api/charges", json={"amount": 1}).status_code, 401)
            self.assertEqual(client.get("/api/config", headers=self.session_headers()).status_code, 401)
            invalid_headers = self.session_headers("desconocido", hosted=True)
            self.assertEqual(client.get("/api/config", headers=invalid_headers).status_code, 401)
            headers = self.session_headers(hosted=True)
            self.assertIs(client.get("/api/config", headers=headers).json()["mock_payment"], True)
            response = client.post(
                "/api/charges", json={"amount": 1}, headers={**headers, "Origin": "https://otro.example"}
            )
            self.assertEqual(response.status_code, 403)
            charge = self.create_charge(client, amount=1, headers={**headers, "Origin": HOSTED_ORIGIN})
            self.assertTrue(charge["payment_url"].startswith(f"{HOSTED_ORIGIN}/pago/"))

    def test_demo_stream_confirms_sale_and_persists_daily_totals(self):
        headers = self.session_headers()
        with TestClient(self.mock_app(), base_url=LOCAL_ORIGIN) as client:
            self.assertIs(client.get("/api/config", headers=headers).json()["mock_payment"], True)
            for invalid_amount in (0, 0.99, -1, 10.001):
                with self.subTest(invalid_amount=invalid_amount):
                    response = client.post(
                        "/api/charges", json={"amount": invalid_amount, "concept": "Pedido 42"}, headers=headers
                    )
                    self.assertEqual(response.status_code, 422, response.text)

            charge = self.create_charge(client, headers=headers)
            self.assertNotIn(charge["id"], charge["qr_data"])
            charge_path = f"/api/charges/{charge['id']}"
            self.assertEqual(client.get(f"{charge_path}/qr").status_code, 401)
            qr = client.get(f"{charge_path}/qr", headers=headers)
            self.assertEqual(qr.status_code, 200)
            self.assertTrue(qr.headers["Content-Type"].startswith("image/"))
            self.assertTrue(qr.content)
            self.assert_shareable(client, charge)

            stream = client.get(f"{charge_path}/stream", headers=headers)
            self.assertEqual(stream.status_code, 200)
            self.assertIn("text/event-stream", stream.headers["Content-Type"])
            self.assertIn("event: charge", stream.text)
            events = [
                json.loads(line.removeprefix("data: "))
                for line in stream.text.splitlines()
                if line.startswith("data: ")
            ]
            self.assertEqual(events[-1]["id"], charge["id"])
            self.assertEqual(events[-1]["status"], "COMPLETED")
            self.assertEqual(events[-1]["commission_saved"], 6.10)
            self.assertIsNotNone(events[-1]["completed_at"])

        with TestClient(self.mock_app(mock_delay=60), base_url=LOCAL_ORIGIN) as client:
            self.assertEqual(client.get(charge_path, headers=headers).json()["status"], "COMPLETED")
            pending = self.create_charge(client, amount=50, headers=headers)
            daily = client.get("/api/transactions", headers=headers).json()
            self.assertEqual(daily["total_ventas"], 150.25)
            self.assertEqual(daily["total_ahorrado_comisiones"], 6.10)
            self.assertEqual(daily["transacciones_exitosas"], 1)
            statuses = {sale["id"]: sale["status"] for sale in daily["transactions"]}
            self.assertEqual(statuses, {charge["id"]: "COMPLETED", pending["id"]: "PENDING"})

    def test_daily_summary_uses_mexico_city_midnight(self):
        headers = self.session_headers()
        with TestClient(self.mock_app(mock_delay=60), base_url=LOCAL_ORIGIN) as client:
            yesterday = self.create_charge(client, amount=10, headers=headers)
            today = self.create_charge(client, amount=20, headers=headers)
            tomorrow = self.create_charge(client, amount=30, headers=headers)
            midnight = datetime.now(ZoneInfo("America/Mexico_City")).replace(
                hour=0, minute=0, second=0, microsecond=0
            )
            start = midnight.timestamp()
            end = (midnight + timedelta(days=1)).timestamp()

            with closing(sqlite3.connect(self.database_path)) as database, database:
                database.executemany(
                    """UPDATE transactions SET status = 'COMPLETED', created_at = ?,
                    completed_at = ?, commission_saved_cents = ? WHERE id = ?""",
                    [
                        (start - 3, start - 1, 41, yesterday["id"]),
                        (start - 1, start, 81, today["id"]),
                        (end, end + 1, 122, tomorrow["id"]),
                    ],
                )

            daily = client.get("/api/transactions", headers=headers).json()
            self.assertEqual([sale["id"] for sale in daily["transactions"]], [today["id"]])
            self.assertEqual(daily["total_ventas"], 20.0)
            self.assertEqual(daily["total_ahorrado_comisiones"], 0.81)
            self.assertEqual(daily["transacciones_exitosas"], 1)

    def test_mock_register_isolates_private_charge_and_cutoff_per_user(self):
        alfa_headers = self.session_headers("alfa")
        beta_headers = self.session_headers("beta")
        with TestClient(self.mock_app(mock_delay=0.01), base_url=LOCAL_ORIGIN) as client:
            alfa_charge = self.create_charge(client, amount=11, headers=alfa_headers)
            beta_charge = self.create_charge(client, amount=22, headers=beta_headers)
            for own_charge, headers, other_charge in (
                (alfa_charge, alfa_headers, beta_charge),
                (beta_charge, beta_headers, alfa_charge),
            ):
                own_path = f"/api/charges/{own_charge['id']}"
                other_path = f"/api/charges/{other_charge['id']}"
                for resource in (other_path, f"{other_path}/stream", f"{other_path}/qr"):
                    self.assertEqual(client.get(resource, headers=headers).status_code, 404)
                stream = client.get(f"{own_path}/stream", headers=headers)
                self.assertEqual(stream.status_code, 200)
                self.assertIn("COMPLETED", stream.text)
                daily = client.get("/api/transactions", headers=headers).json()
                self.assertEqual([sale["id"] for sale in daily["transactions"]], [own_charge["id"]])
                self.assertEqual(daily["total_ventas"], own_charge["amount"])
                self.assertEqual(daily["transacciones_exitosas"], 1)

    def test_pey_webhook_validates_signature_and_amount_and_is_idempotent(self):
        mock_headers = self.session_headers()
        with TestClient(self.mock_app(mock_delay=0.01), base_url=LOCAL_ORIGIN) as demo:
            previous_demo = self.create_charge(demo, headers=mock_headers)
            self.assertIn("COMPLETED", demo.get(f"/api/charges/{previous_demo['id']}/stream", headers=mock_headers).text)

        owner_headers = self.session_headers("alfa", hosted=True)
        visitor_headers = self.session_headers("beta", hosted=True)
        with TestClient(self.real_app(), base_url=HOSTED_ORIGIN) as client:
            self.assertEqual(client.get("/api/transactions").status_code, 401)
            self.assertIs(client.get("/api/config", headers=owner_headers).json()["mock_payment"], False)
            self.assertIs(client.get("/api/config", headers=visitor_headers).json()["mock_payment"], True)
            visitor_demo = self.create_charge(client, amount=1, headers=visitor_headers)
            self.assertTrue(visitor_demo["qr_data"].startswith("PUNTOCERO:DEMO:"))
            self.assertEqual(client.get("/api/transactions", headers=owner_headers).json()["transactions"], [])

            amount = 150.25
            blocked = client.post(
                "/api/charges",
                json={"amount": amount, "concept": "Pedido 42"},
                headers={**owner_headers, "Origin": "https://otro-sitio.example"},
            )
            self.assertEqual(blocked.status_code, 403, blocked.text)
            charge = self.create_charge(client, amount=amount, headers=owner_headers)
            charge_path = f"/api/charges/{charge['id']}"
            self.assertEqual(charge["qr_data"], PEY_QR_PAYLOAD)
            self.assertTrue(charge["payment_url"].startswith(f"{HOSTED_ORIGIN}/pago/"))
            self.assertEqual(client.get(f"{charge_path}/qr", headers=owner_headers).status_code, 200)
            self.assertEqual(client.get(f"{charge_path}/qr", headers=visitor_headers).status_code, 404)
            self.assert_shareable(client, charge)

            pey_event = {
                "amount": amount,
                "apiKeyId": "01M3QMMR6X9CBVDY1SF3G8QWNW",
                "codiQrId": PEY_QR_ID,
                "concept": "Pedido 42",
                "datePaid": int(time.time()),
                "numRef": charge["reference"],
                "transactionId": "01M3QR8H0RH0XBCKYYD242YXNV",
                "type": "codi.qr.payment_received",
            }
            webhook_path = "/api/webhooks/pey"
            body, headers = signed_webhook(pey_event, "evt_paid")
            bad_headers = {**headers, "webhook-signature": "v1,invalid"}
            response = client.post(webhook_path, content=body, headers=bad_headers)
            self.assertEqual(response.status_code, 401, response.text)

            wrong_body, wrong_headers = signed_webhook({**pey_event, "amount": 140}, "evt_wrong_amount")
            mismatch = client.post(webhook_path, content=wrong_body, headers=wrong_headers)
            self.assertEqual(mismatch.status_code, 409, mismatch.text)
            self.assertEqual(client.get(charge_path, headers=owner_headers).json()["status"], "PENDING")

            paid = client.post(webhook_path, content=body, headers=headers)
            self.assertEqual(paid.status_code, 200, paid.text)
            completed = client.get(charge_path, headers=owner_headers).json()
            self.assertEqual(completed["status"], "COMPLETED")
            self.assertIsNotNone(completed["completed_at"])

            duplicate = client.post(webhook_path, content=body, headers=headers)
            self.assertEqual(duplicate.status_code, 200, duplicate.text)
            self.assertEqual(client.get(charge_path, headers=owner_headers).json(), completed)
            daily = client.get("/api/transactions", headers=owner_headers).json()
            self.assertEqual(daily["total_ventas"], amount)
            self.assertEqual(daily["transacciones_exitosas"], 1)
            self.assertEqual([sale["id"] for sale in daily["transactions"]], [charge["id"]])
