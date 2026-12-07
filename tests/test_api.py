import base64
import hmac
import json
import re
import sqlite3
import time
import unittest
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import urlsplit
from uuid import uuid4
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
BETA_QR_ID = "CD34EF56AB"
ALFA_CLABE = "002000123456789009"
BETA_CLABE = "012000111222333445"
ALFA_BANK_ID = "01JCVZ5WJF29FX4N6RBQ9GEK1A"
BETA_BANK_ID = "01JCVZ5WJF29FX4N6RBQ9GEK1B"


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
        return create_app(
            self.settings(**options),
            auth_transport=httpx.MockTransport(self.auth_stub),
            pey_transport=httpx.MockTransport(self.unexpected_pey_request),
        )

    def unexpected_pey_request(self, request):
        self.fail(f"Petición inesperada a Pey: {request.method} {request.url.path}")

    def test_page_uses_versioned_assets_and_rejects_unknown_revisions(self):
        with TestClient(self.mock_app()) as client:
            page = client.get("/")
            self.assertEqual(page.headers["Cache-Control"], "no-store")
            assets = re.findall(r'/assets/([0-9a-f]{16})/(app\.js|styles\.css|tailwind\.css)', page.text)
            self.assertEqual({name for _, name in assets}, {"app.js", "styles.css", "tailwind.css"})
            self.assertEqual(len({version for version, _ in assets}), 1)
            for version, name in assets:
                response = client.get(f"/assets/{version}/{name}")
                self.assertEqual(response.status_code, 200)
                self.assertIn("immutable", response.headers["Cache-Control"])
                self.assertEqual(response.content, client.get(f"/static/{name}").content)
            missing = client.get("/assets/old/app.js")
            self.assertEqual(missing.status_code, 404)
            self.assertEqual(missing.headers["Cache-Control"], "no-store")

    def real_app(self, *, pilot_owner_id=""):
        provider_accounts = {}
        candidate_ids = {ALFA_CLABE: ALFA_BANK_ID, BETA_CLABE: BETA_BANK_ID}
        self.qr_requests = {}

        def pey_stub(request):
            self.assertEqual(request.url.host, "api.pey.mx")
            self.assertEqual(request.headers["Authorization"], "Bearer pey-test-only")
            if request.url.path == "/bank-account" and request.method == "POST":
                data = json.loads(request.content)
                self.assertTrue(data["alias"])
                self.assertEqual(data["entity"], "PERSON")
                account_id = candidate_ids[data["clabe"]]
                provider_accounts[account_id] = {"id": account_id, "clabe": data["clabe"], "name": data["name"]}
                return httpx.Response(201, json={"id": account_id, "codiStatus": "PENDING"})
            if request.url.path.startswith("/bank-account/") and request.method == "GET":
                account_id = request.url.path.rsplit("/", 1)[-1]
                return httpx.Response(200, json={**provider_accounts[account_id], "codiStatus": "ACTIVE"})

            self.assertEqual(request.url.path, "/codi/qr")
            self.assertEqual(request.method, "POST")
            payload = json.loads(request.content)
            amount, qr_id = {ALFA_BANK_ID: (150.25, PEY_QR_ID), BETA_BANK_ID: (80.50, BETA_QR_ID)}[payload["bankAccountId"]]
            self.assertEqual(payload["amount"], amount)
            self.assertEqual(payload["concept"], "Pedido 42")
            self.assertEqual(payload["expiration"], 600)
            self.assertRegex(payload["numRef"], r"^[0-9]{1,7}$")
            # Pey entrega un id distinto por QR; el primero de cada cuenta conserva el id fijo de las pruebas.
            issued = self.qr_requests.get(qr_id, 0)
            self.qr_requests[qr_id] = issued + 1
            qr_id = qr_id if not issued else f"{qr_id}-{issued}"
            return httpx.Response(201, json={"id": qr_id, "qrString": PEY_QR_PAYLOAD.replace(PEY_QR_ID, qr_id)})

        settings = self.settings(
            mock_payment=False,
            pey_platform_enabled=not pilot_owner_id,
            pilot_owner_id=pilot_owner_id,
            pey_api_key="pey-test-only",
            pey_webhook_secret=TEST_WEBHOOK_SECRET,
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

    def register_bank_account(self, client, *, headers, holder_name, clabe):
        result = client.post("/api/bank-account", headers=headers, json={
            "holder_name": holder_name, "clabe": clabe, "consent": True,
        })
        self.assertEqual(result.status_code, 201, result.text)
        return result.json()["account"]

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
            self.assertEqual(daily["total_ventas"], 0)
            self.assertEqual(daily["total_simulado"], 150.25)
            self.assertEqual(daily["total_ahorrado_comisiones"], 0)
            self.assertEqual(daily["total_ahorrado_simulado"], 6.10)
            self.assertEqual(daily["transacciones_exitosas"], 0)
            self.assertEqual(daily["transacciones_simuladas"], 1)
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
            self.assertEqual(daily["total_ventas"], 0)
            self.assertEqual(daily["total_simulado"], 20.0)
            self.assertEqual(daily["total_ahorrado_simulado"], 0.81)
            self.assertEqual(daily["transacciones_simuladas"], 1)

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
                self.assertEqual(daily["total_ventas"], 0)
                self.assertEqual(daily["total_simulado"], own_charge["amount"])
                self.assertEqual(daily["transacciones_simuladas"], 1)

    def test_demo_accounts_validate_clabe_and_are_visible_only_to_their_owners(self):
        alfa_headers = self.session_headers("alfa")
        beta_headers = self.session_headers("beta")
        with TestClient(self.mock_app(), base_url=LOCAL_ORIGIN) as client:
            path = "/api/bank-account"
            self.assertEqual(client.get(path).status_code, 401)
            self.assertIsNone(client.get(path, headers=alfa_headers).json()["account"])
            for clabe, consent in ((ALFA_CLABE[:-1] + "0", True), (ALFA_CLABE, False), ("1234", True)):
                with self.subTest(clabe=clabe, consent=consent):
                    rejected = client.post(path, headers=alfa_headers, json={
                        "holder_name": "Tienda Alfa", "clabe": clabe, "consent": consent,
                    })
                    self.assertEqual(rejected.status_code, 422, rejected.text)
                    self.assertNotIn(clabe, rejected.text)

            alfa = self.register_bank_account(client, headers=alfa_headers, holder_name="Tienda Alfa", clabe=ALFA_CLABE)
            self.assertEqual(alfa["holder_name"], "Tienda Alfa")
            self.assertEqual(alfa["clabe_last4"], ALFA_CLABE[-4:])
            self.assertEqual(alfa["status"], "ACTIVE")
            self.assertIs(alfa["is_mock"], True)
            self.assertIsNotNone(alfa["consented_at"])
            self.assertNotIn(ALFA_CLABE, client.get(path, headers=alfa_headers).text)
            self.assertIsNone(client.get(path, headers=beta_headers).json()["account"])

            beta = self.register_bank_account(client, headers=beta_headers, holder_name="Tienda Beta", clabe=BETA_CLABE)
            self.assertEqual(beta["clabe_last4"], BETA_CLABE[-4:])
            self.assertEqual(beta["status"], "ACTIVE")
            self.assertEqual(client.get(path, headers=alfa_headers).json()["account"], alfa)
            self.assertEqual(client.get(path, headers=beta_headers).json()["account"], beta)

            with closing(sqlite3.connect(self.database_path)) as database:
                contents = "\n".join(database.iterdump())
            self.assertNotIn(ALFA_CLABE, contents)
            self.assertNotIn(BETA_CLABE, contents)

    def test_cash_sale_replays_once_per_merchant_and_never_inflates_mock_codi(self):
        alfa_headers = self.session_headers("alfa")
        beta_headers = self.session_headers("beta")
        cash = {"amount": 25.75, "concept": "Compra en efectivo", "request_id": "a99a7558-fca0-4176-b08a-bae0ad48ea3f"}
        with TestClient(self.mock_app(mock_delay=0.01), base_url=LOCAL_ORIGIN) as client:
            path = "/api/cash-sales"
            self.assertEqual(client.post(path, json=cash).status_code, 401)
            first = client.post(path, headers=alfa_headers, json=cash)
            self.assertEqual(first.status_code, 201, first.text)
            sale = first.json()
            self.assertEqual(sale["payment_method"], "CASH")
            self.assertEqual(sale["status"], "COMPLETED")
            self.assertIs(sale["is_mock"], False)
            self.assertEqual(sale["commission_saved"], 0)
            self.assertIsNone(sale.get("qr_data"))
            self.assertIsNone(sale.get("payment_url"))
            self.assertIsNotNone(sale["completed_at"])

            replay = client.post(path, headers=alfa_headers, json=cash)
            self.assertEqual(replay.status_code, 200, replay.text)
            self.assertEqual(replay.json()["id"], sale["id"])
            changed = client.post(path, headers=alfa_headers, json={**cash, "amount": 25.76})
            self.assertEqual(changed.status_code, 409, changed.text)
            other = client.post(path, headers=beta_headers, json={**cash, "amount": 11.00})
            self.assertEqual(other.status_code, 201, other.text)
            self.assertNotEqual(other.json()["id"], sale["id"])

            mock_charge = self.create_charge(client, amount=20, headers=alfa_headers)
            stream = client.get(f"/api/charges/{mock_charge['id']}/stream", headers=alfa_headers)
            self.assertIn("COMPLETED", stream.text)
            daily = client.get("/api/transactions", headers=alfa_headers).json()
            self.assertEqual(daily["total_ventas"], 25.75)
            self.assertEqual(daily["total_efectivo"], 25.75)
            self.assertEqual(daily["total_codi"], 0)
            self.assertEqual(daily["total_simulado"], 20)
            self.assertEqual(daily["total_ahorrado_comisiones"], 0)
            self.assertEqual(daily["transacciones_exitosas"], 1)
            self.assertEqual(daily["transacciones_simuladas"], 1)
            self.assertEqual({row["id"] for row in daily["transactions"]}, {sale["id"], mock_charge["id"]})

    def test_unconfirmed_pey_platform_keeps_new_real_qr_disabled(self):
        app = self.mock_app(
            mock_payment=False,
            pey_api_key="pey-test-only",
            pey_webhook_secret=TEST_WEBHOOK_SECRET,
            real_owner_id=ALFA["id"],
            public_base_url=HOSTED_ORIGIN,
        )
        headers = self.session_headers(hosted=True)
        with TestClient(app, base_url=HOSTED_ORIGIN) as client:
            config = client.get("/api/config", headers=headers).json()
            self.assertEqual(config["codi_mode"], "DISABLED")
            self.assertIs(config["codi_available"], False)
            unavailable = client.post("/api/charges", headers=headers, json={"amount": 10})
            self.assertEqual(unavailable.status_code, 503, unavailable.text)

    def test_pilot_keeps_other_commerces_in_demo_and_requires_owner_bank_activation(self):
        owner_headers = self.session_headers("alfa", hosted=True)
        other_headers = self.session_headers("beta", hosted=True)
        with TestClient(self.real_app(pilot_owner_id=ALFA["id"]), base_url=HOSTED_ORIGIN) as client:
            self.assertEqual(client.get("/api/config", headers=owner_headers).json(), {
                "mock_payment": False, "codi_mode": "REAL", "codi_available": False,
            })
            self.assertEqual(client.get("/api/config", headers=other_headers).json(), {
                "mock_payment": True, "codi_mode": "DEMO", "codi_available": True,
            })
            self.assertEqual(client.post("/api/charges", headers=owner_headers, json={"amount": 10}).status_code, 409)

            other = self.register_bank_account(client, headers=other_headers, holder_name="Otro comercio", clabe=BETA_CLABE)
            self.assertTrue(other["is_mock"])
            self.assertTrue(self.create_charge(client, headers=other_headers)["is_mock"])

            owner = self.register_bank_account(client, headers=owner_headers, holder_name="Tienda piloto", clabe=ALFA_CLABE)
            self.assertFalse(owner["is_mock"])
            self.assertEqual(owner["status"], "PENDING")
            self.assertEqual(client.post("/api/charges", headers=owner_headers, json={"amount": 10}).status_code, 409)

            refreshed = client.post("/api/bank-account/refresh", headers=owner_headers, json={})
            self.assertEqual(refreshed.json()["account"]["status"], "ACTIVE")
            self.assertFalse(self.create_charge(client, headers=owner_headers)["is_mock"])

    def test_bank_registration_reports_save_conflict_without_resubmitting_to_pey(self):
        headers = self.session_headers("alfa", hosted=True)
        payload = {"holder_name": "Tienda Alfa", "clabe": ALFA_CLABE, "consent": True}
        with TestClient(self.real_app(), base_url=HOSTED_ORIGIN) as client:
            with patch("app.update_bank_registration") as save_account:
                save_account.side_effect = lambda engine, account, status, bank_id: account
                response = client.post("/api/bank-account", headers=headers, json=payload)
                self.assertEqual(response.status_code, 503)
                save_account.assert_called_once()

            account = client.get("/api/bank-account", headers=headers).json()["account"]
            self.assertEqual(account["status"], "REGISTERING")
            self.assertIs(account["can_retry"], False)
            retry = client.post("/api/bank-account", headers=headers, json=payload)
            self.assertEqual(retry.status_code, 409)

    def test_pey_qr_uses_the_active_account_and_webhook_requires_its_bank_qr_and_amount(self):
        mock_headers = self.session_headers()
        with TestClient(self.mock_app(mock_delay=0.01), base_url=LOCAL_ORIGIN) as demo:
            previous_demo = self.create_charge(demo, headers=mock_headers)
            self.assertIn("COMPLETED", demo.get(f"/api/charges/{previous_demo['id']}/stream", headers=mock_headers).text)

        owner_headers = self.session_headers("alfa", hosted=True)
        beta_headers = self.session_headers("beta", hosted=True)
        with TestClient(self.real_app(), base_url=HOSTED_ORIGIN) as client:
            self.assertEqual(client.get("/api/transactions").status_code, 401)
            config = client.get("/api/config", headers=owner_headers).json()
            self.assertIs(config["mock_payment"], False)
            self.assertIs(config["codi_available"], False)
            no_account = client.post("/api/charges", headers=owner_headers, json={"amount": 10})
            self.assertEqual(no_account.status_code, 409, no_account.text)

            alfa = self.register_bank_account(client, headers=owner_headers, holder_name="Tienda Alfa", clabe=ALFA_CLABE)
            self.assertEqual(alfa["status"], "PENDING")
            self.assertIs(alfa["is_mock"], False)
            self.assertIsNone(client.get("/api/bank-account", headers=beta_headers).json()["account"])
            beta = self.register_bank_account(client, headers=beta_headers, holder_name="Tienda Beta", clabe=BETA_CLABE)
            self.assertEqual(beta["status"], "PENDING")
            not_active = client.post("/api/charges", headers=owner_headers, json={"amount": 10})
            self.assertEqual(not_active.status_code, 409, not_active.text)

            for headers, clabe in ((owner_headers, ALFA_CLABE), (beta_headers, BETA_CLABE)):
                refreshed = client.post("/api/bank-account/refresh", headers=headers, json={})
                self.assertEqual(refreshed.status_code, 200, refreshed.text)
                account = refreshed.json()["account"]
                self.assertEqual(account["status"], "ACTIVE")
                self.assertEqual(account["clabe_last4"], clabe[-4:])
                self.assertNotIn(clabe, refreshed.text)
                config = client.get("/api/config", headers=headers).json()
                self.assertEqual(config["codi_mode"], "REAL")
                self.assertIs(config["codi_available"], True)

            amount = 150.25
            blocked = client.post(
                "/api/charges",
                json={"amount": amount, "concept": "Pedido 42"},
                headers={**owner_headers, "Origin": "https://otro-sitio.example"},
            )
            self.assertEqual(blocked.status_code, 403, blocked.text)
            injected_account = client.post(
                "/api/charges", headers=owner_headers, json={"amount": amount, "bankAccountId": BETA_BANK_ID}
            )
            self.assertEqual(injected_account.status_code, 422, injected_account.text)
            charge = self.create_charge(client, amount=amount, headers=owner_headers)
            beta_charge = self.create_charge(client, amount=80.50, headers=beta_headers)
            charge_path = f"/api/charges/{charge['id']}"
            beta_charge_path = f"/api/charges/{beta_charge['id']}"
            self.assertEqual(charge["qr_data"], PEY_QR_PAYLOAD)
            self.assertIn(BETA_QR_ID, beta_charge["qr_data"])
            self.assertTrue(charge["payment_url"].startswith(f"{HOSTED_ORIGIN}/pago/"))
            self.assertEqual(client.get(f"{charge_path}/qr", headers=owner_headers).status_code, 200)
            self.assertEqual(client.get(f"{charge_path}/qr", headers=beta_headers).status_code, 404)
            self.assert_shareable(client, charge)

            pey_event = {
                "amount": amount,
                "apiKeyId": "01M3QMMR6X9CBVDY1SF3G8QWNW",
                "bankAccountId": ALFA_BANK_ID,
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

            # Un rechazo definitivo se confirma con 200 para que Pey no reintente sin fin, pero queda
            # registrado para conciliar a mano. Un QR todavía desconocido sigue pidiendo reintento (503).
            for field, value, status in (
                ("amount", 140, 200),
                ("bankAccountId", BETA_BANK_ID, 200),
                ("bankAccountId", None, 200),
                ("codiQrId", "QR_NOT_REGISTERED", 503),
            ):
                with self.subTest(field=field, value=value):
                    altered = {**pey_event, field: value}
                    if value is None:
                        altered.pop(field)
                    wrong_body, wrong_headers = signed_webhook(altered, f"evt_mismatch_{field}_{value}")
                    mismatch = client.post(webhook_path, content=wrong_body, headers=wrong_headers)
                    self.assertEqual(mismatch.status_code, status, mismatch.text)
                    if status == 200:
                        self.assertEqual(mismatch.json(), {"status": "rejected"})
            with closing(sqlite3.connect(self.database_path)) as database:
                rejections = database.execute(
                    "SELECT webhook_id, codi_qr_id, bank_account_id, amount_cents "
                    "FROM pey_webhook_rejections ORDER BY webhook_id"
                ).fetchall()
            self.assertEqual(rejections, [
                ("evt_mismatch_amount_140", PEY_QR_ID, ALFA_BANK_ID, 14000),
                (f"evt_mismatch_bankAccountId_{BETA_BANK_ID}", PEY_QR_ID, BETA_BANK_ID, 15025),
                ("evt_mismatch_bankAccountId_None", PEY_QR_ID, None, 15025),
            ])
            self.assertEqual(client.get(charge_path, headers=owner_headers).json()["status"], "PENDING")
            self.assertEqual(client.get(beta_charge_path, headers=beta_headers).json()["status"], "PENDING")

            paid = client.post(webhook_path, content=body, headers=headers)
            self.assertEqual(paid.status_code, 200, paid.text)
            completed = client.get(charge_path, headers=owner_headers).json()
            self.assertEqual(completed["status"], "COMPLETED")
            self.assertIsNotNone(completed["completed_at"])

            duplicate = client.post(webhook_path, content=body, headers=headers)
            self.assertEqual(duplicate.status_code, 200, duplicate.text)
            retry_body, retry_headers = signed_webhook(pey_event, "evt_paid_second_delivery")
            retry = client.post(webhook_path, content=retry_body, headers=retry_headers)
            self.assertEqual(retry.status_code, 200, retry.text)
            self.assertEqual(client.get(charge_path, headers=owner_headers).json(), completed)
            self.assertEqual(client.get(beta_charge_path, headers=beta_headers).json()["status"], "PENDING")
            daily = client.get("/api/transactions", headers=owner_headers).json()
            self.assertEqual(daily["total_ventas"], amount)
            self.assertEqual(daily["total_codi"], amount)
            self.assertEqual(daily["total_simulado"], previous_demo["amount"])
            self.assertEqual(daily["transacciones_exitosas"], 1)
            self.assertEqual({sale["id"] for sale in daily["transactions"]}, {charge["id"], previous_demo["id"]})
            with closing(sqlite3.connect(self.database_path)) as database:
                self.assertEqual(database.execute("SELECT count(*) FROM pey_payments").fetchone()[0], 1)

    # --- Auditoría 2026-11: flujo de dinero ---------------------------------------------------

    def activate_alfa(self, client, headers):
        self.register_bank_account(client, headers=headers, holder_name="Tienda Alfa", clabe=ALFA_CLABE)
        refreshed = client.post("/api/bank-account/refresh", headers=headers, json={})
        self.assertEqual(refreshed.json()["account"]["status"], "ACTIVE", refreshed.text)

    def move_expiration(self, charge_id, seconds_ago):
        with closing(sqlite3.connect(self.database_path)) as database, database:
            database.execute(
                "UPDATE transactions SET expires_at = ? WHERE id = ?", (time.time() - seconds_ago, charge_id)
            )

    def payment_event(self, charge, qr_id, transaction_id):
        return {
            "amount": charge["amount"], "bankAccountId": ALFA_BANK_ID, "codiQrId": qr_id,
            "datePaid": int(time.time()), "transactionId": transaction_id, "type": "codi.qr.payment_received",
        }

    def test_payment_after_qr_expiry_is_still_accepted_and_never_shown_as_failed_too_early(self):
        headers = self.session_headers("alfa", hosted=True)
        with TestClient(self.real_app(), base_url=HOSTED_ORIGIN) as client:
            self.activate_alfa(client, headers)
            charge = self.create_charge(client, headers=headers)
            path = f"/api/charges/{charge['id']}"
            self.assertIs(charge["qr_expired"], False)

            # El QR venció hace 30 s: ya no se muestra, pero el cobro espera un aviso tardío.
            self.move_expiration(charge["id"], 30)
            waiting = client.get(path, headers=headers).json()
            self.assertEqual(waiting["status"], "PENDING")
            self.assertIs(waiting["qr_expired"], True)
            self.assertEqual(client.get(f"{path}/qr", headers=headers).status_code, 409)
            public = client.get(urlsplit(charge["payment_url"]).path)
            self.assertIn("venció", public.text)
            self.assertIn('http-equiv="refresh"', public.text)

            body, signed = signed_webhook(self.payment_event(charge, PEY_QR_ID, "TX_LATE_1"), "evt_late_1")
            self.assertEqual(client.post("/api/webhooks/pey", content=body, headers=signed).status_code, 200)
            self.assertEqual(client.get(path, headers=headers).json()["status"], "COMPLETED")

            # Pasado el periodo de gracia sí se da por no completado; un pago aún más tardío se registra igual.
            late = self.create_charge(client, headers=headers)
            late_path = f"/api/charges/{late['id']}"
            self.move_expiration(late["id"], 121)
            self.assertEqual(client.get(late_path, headers=headers).json()["status"], "FAILED")
            body, signed = signed_webhook(self.payment_event(late, f"{PEY_QR_ID}-1", "TX_LATE_2"), "evt_late_2")
            self.assertEqual(client.post("/api/webhooks/pey", content=body, headers=signed).status_code, 200)
            self.assertEqual(client.get(late_path, headers=headers).json()["status"], "COMPLETED")
            self.assertEqual(client.get("/api/transactions", headers=headers).json()["total_codi"], 300.50)

    def test_codi_request_id_makes_retries_reuse_the_same_qr(self):
        headers = self.session_headers("alfa", hosted=True)
        with TestClient(self.real_app(), base_url=HOSTED_ORIGIN) as client:
            self.activate_alfa(client, headers)
            request = {"amount": 150.25, "concept": "Pedido 42", "request_id": "1f0c6f7a-2b8d-4c51-9a33-3c1f5d7e9b20"}
            first = client.post("/api/charges", headers=headers, json=request)
            self.assertEqual(first.status_code, 201, first.text)
            retry = client.post("/api/charges", headers=headers, json=request)
            self.assertEqual(retry.status_code, 200, retry.text)
            self.assertEqual(retry.json()["id"], first.json()["id"])
            self.assertEqual(self.qr_requests, {PEY_QR_ID: 1})
            changed = client.post("/api/charges", headers=headers, json={**request, "amount": 99})
            self.assertEqual(changed.status_code, 409, changed.text)

    def test_merchant_can_cancel_a_pending_qr_but_not_someone_elses_or_a_cash_sale(self):
        alfa = self.session_headers("alfa")
        beta = self.session_headers("beta")
        with TestClient(self.mock_app(mock_delay=60), base_url=LOCAL_ORIGIN) as client:
            charge = self.create_charge(client, headers=alfa)
            cancel_path = f"/api/charges/{charge['id']}/cancel"
            self.assertEqual(client.post(cancel_path, headers=beta, json={}).status_code, 404)
            cancelled = client.post(cancel_path, headers=alfa, json={})
            self.assertEqual(cancelled.status_code, 200, cancelled.text)
            self.assertEqual(cancelled.json()["status"], "FAILED")
            again = client.post(cancel_path, headers=alfa, json={})
            self.assertEqual(again.json()["status"], "FAILED")

            cash = client.post("/api/cash-sales", headers=alfa, json={
                "amount": 20, "request_id": "8a1d2c3e-4f50-4a6b-9c7d-8e9f0a1b2c3d",
            }).json()
            self.assertEqual(client.post(f"/api/charges/{cash['id']}/cancel", headers=alfa, json={}).status_code, 409)
            daily = client.get("/api/transactions", headers=alfa).json()
            self.assertEqual(daily["total_ventas"], 20)
            self.assertEqual(daily["total_simulado"], 0)

    def test_bank_account_errors_from_pey_are_stored_and_can_be_retried(self):
        headers = self.session_headers("alfa", hosted=True)
        with TestClient(self.real_app(), base_url=HOSTED_ORIGIN) as client:
            self.register_bank_account(client, headers=headers, holder_name="Tienda Alfa", clabe=ALFA_CLABE)
            for status in ("PROCESSING", "ERROR"):
                event = {"type": "bank.account.updated", "bankAccountId": ALFA_BANK_ID, "codiStatus": status}
                body, signed = signed_webhook(event, f"evt_bank_{status}")
                response = client.post("/api/webhooks/pey", content=body, headers=signed)
                self.assertEqual(response.status_code, 200, response.text)
            account = client.get("/api/bank-account", headers=headers).json()["account"]
            self.assertEqual(account["status"], "ERROR")
            self.assertIs(account["can_retry"], True)
            retried = self.register_bank_account(client, headers=headers, holder_name="Tienda Alfa", clabe=ALFA_CLABE)
            self.assertEqual(retried["status"], "PENDING")

    def test_register_page_sends_protective_headers(self):
        with TestClient(self.mock_app(public_base_url=HOSTED_ORIGIN), base_url=HOSTED_ORIGIN) as client:
            page = client.get("/")
            self.assertEqual(page.status_code, 200)
            self.assertIn("frame-ancestors 'none'", page.headers["Content-Security-Policy"])
            self.assertEqual(page.headers["X-Frame-Options"], "DENY")
            self.assertIn("max-age=", page.headers["Strict-Transport-Security"])
            self.assertEqual(client.get("/static/app.js").headers["Cache-Control"], "no-cache")

    def test_sales_are_rate_limited_per_merchant(self):
        alfa = self.session_headers("alfa")
        with TestClient(self.mock_app(), base_url=LOCAL_ORIGIN) as client:
            statuses = [
                client.post("/api/cash-sales", headers=alfa, json={"amount": 1, "request_id": str(uuid4())}).status_code
                for _ in range(61)
            ]
            self.assertEqual(statuses[:60], [201] * 60)
            self.assertEqual(statuses[60], 429)
            beta = client.post("/api/cash-sales", headers=self.session_headers("beta"),
                               json={"amount": 1, "request_id": str(uuid4())})
            self.assertEqual(beta.status_code, 201)
