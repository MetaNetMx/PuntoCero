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

from app import Settings, create_app


TEST_WEBHOOK_KEY = b"puntocero-test-fixture-key-only"
TEST_WEBHOOK_SECRET = "whsec_" + base64.b64encode(TEST_WEBHOOK_KEY).decode()
POS_PASSWORD = "puntocero-test-fixture-password"
POS_AUTH = ("puntocero", POS_PASSWORD)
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

    def mock_app(self, **settings):
        return create_app(
            Settings(database_path=self.database_path, mock_payment=True, **settings)
        )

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

        settings = Settings(
            database_path=self.database_path,
            mock_payment=False,
            pey_api_key="pey-test-only",
            pey_webhook_secret=TEST_WEBHOOK_SECRET,
            pos_access_password=POS_PASSWORD,
            public_base_url="https://puntocero.example",
        )
        return create_app(settings, pey_transport=httpx.MockTransport(pey_stub))

    def create_charge(self, client, amount=150.25, *, auth=None):
        response = client.post(
            "/api/charges", json={"amount": amount, "concept": "Pedido 42"}, auth=auth
        )
        self.assertTrue(response.is_success, response.text)
        charge = response.json()
        self.assertEqual(charge["amount"], amount)
        self.assertEqual(charge["status"], "PENDING")
        return charge

    def test_hosted_demo_requires_https_and_protects_the_register(self):
        origin = "https://puntocero.example"
        with self.assertRaises(ValueError):
            self.mock_app(public_base_url=origin)
        with self.assertRaises(ValueError):
            self.mock_app(public_base_url=origin.replace("https", "http"), pos_access_password=POS_PASSWORD)

        with TestClient(self.mock_app(public_base_url=origin, pos_access_password=POS_PASSWORD)) as client:
            self.assertEqual(client.get("/salud").json(), {"status": "ok"})
            for path in ("/", "/api/config", "/api/transactions"):
                self.assertEqual(client.get(path).status_code, 401)
            self.assertIs(client.get("/api/config", auth=POS_AUTH).json()["mock_payment"], True)
            response = client.post(
                "/api/charges", json={"amount": 1}, auth=POS_AUTH, headers={"Origin": "https://otro.example"}
            )
            self.assertEqual(response.status_code, 403)
            charge = self.create_charge(client, amount=1, auth=POS_AUTH)
            self.assertTrue(charge["payment_url"].startswith(f"{origin}/pago/"))

    def test_demo_stream_confirms_sale_and_persists_daily_totals(self):
        with TestClient(self.mock_app()) as client:
            self.assertIs(client.get("/api/config").json()["mock_payment"], True)
            for invalid_amount in (0, 0.99, -1, 10.001):
                with self.subTest(invalid_amount=invalid_amount):
                    response = client.post(
                        "/api/charges", json={"amount": invalid_amount, "concept": "Pedido 42"}
                    )
                    self.assertEqual(response.status_code, 422, response.text)

            charge = self.create_charge(client)
            charge_path = f"/api/charges/{charge['id']}"
            qr = client.get(f"{charge_path}/qr")
            self.assertEqual(qr.status_code, 200)
            self.assertTrue(qr.headers["Content-Type"].startswith("image/"))
            self.assertTrue(qr.content)
            share_path = urlsplit(charge["payment_url"]).path
            self.assertEqual(share_path, f"/pago/{charge['id']}")
            self.assertEqual(client.get(share_path).status_code, 200)

            stream = client.get(f"{charge_path}/stream")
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

        with TestClient(self.mock_app(mock_delay=60)) as client:
            self.assertEqual(client.get(charge_path).json()["status"], "COMPLETED")
            pending = self.create_charge(client, amount=50)
            daily = client.get("/api/transactions").json()
            self.assertEqual(daily["total_ventas"], 150.25)
            self.assertEqual(daily["total_ahorrado_comisiones"], 6.10)
            self.assertEqual(daily["transacciones_exitosas"], 1)
            statuses = {sale["id"]: sale["status"] for sale in daily["transactions"]}
            self.assertEqual(statuses, {charge["id"]: "COMPLETED", pending["id"]: "PENDING"})

    def test_daily_summary_uses_mexico_city_midnight(self):
        with TestClient(self.mock_app(mock_delay=60)) as client:
            yesterday = self.create_charge(client, amount=10)
            today = self.create_charge(client, amount=20)
            tomorrow = self.create_charge(client, amount=30)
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

            daily = client.get("/api/transactions").json()
            self.assertEqual([sale["id"] for sale in daily["transactions"]], [today["id"]])
            self.assertEqual(daily["total_ventas"], 20.0)
            self.assertEqual(daily["total_ahorrado_comisiones"], 0.81)
            self.assertEqual(daily["transacciones_exitosas"], 1)

    def test_pey_webhook_validates_signature_and_amount_and_is_idempotent(self):
        with TestClient(self.mock_app(mock_delay=0.01)) as demo:
            previous_demo = self.create_charge(demo)
            self.assertIn("COMPLETED", demo.get(f"/api/charges/{previous_demo['id']}/stream").text)

        with TestClient(self.real_app()) as client:
            self.assertEqual(client.get("/api/transactions").status_code, 401)
            self.assertIs(client.get("/api/config", auth=POS_AUTH).json()["mock_payment"], False)
            self.assertEqual(client.get("/api/transactions", auth=POS_AUTH).json()["transactions"], [])

            amount = 150.25
            blocked = client.post(
                "/api/charges",
                json={"amount": amount, "concept": "Pedido 42"},
                auth=POS_AUTH,
                headers={"Origin": "https://otro-sitio.example"},
            )
            self.assertEqual(blocked.status_code, 403, blocked.text)
            charge = self.create_charge(client, amount=amount, auth=POS_AUTH)
            charge_path = f"/api/charges/{charge['id']}"
            self.assertEqual(charge["qr_data"], PEY_QR_PAYLOAD)
            self.assertEqual(charge["payment_url"], f"https://puntocero.example/pago/{charge['id']}")
            self.assertEqual(client.get(f"{charge_path}/qr").status_code, 200)
            self.assertEqual(client.get(f"/pago/{charge['id']}").status_code, 200)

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
            self.assertEqual(client.get(charge_path, auth=POS_AUTH).json()["status"], "PENDING")

            paid = client.post(webhook_path, content=body, headers=headers)
            self.assertEqual(paid.status_code, 200, paid.text)
            completed = client.get(charge_path, auth=POS_AUTH).json()
            self.assertEqual(completed["status"], "COMPLETED")
            self.assertIsNotNone(completed["completed_at"])

            duplicate = client.post(webhook_path, content=body, headers=headers)
            self.assertEqual(duplicate.status_code, 200, duplicate.text)
            self.assertEqual(client.get(charge_path, auth=POS_AUTH).json(), completed)
            daily = client.get("/api/transactions", auth=POS_AUTH).json()
            self.assertEqual(daily["total_ventas"], amount)
            self.assertEqual(daily["transacciones_exitosas"], 1)
            self.assertEqual([sale["id"] for sale in daily["transactions"]], [charge["id"]])
