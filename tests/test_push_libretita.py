import socket
import sqlite3
import threading
import time
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import httpx
import uvicorn
from fastapi.testclient import TestClient

from app import LOCAL_ORIGIN, Settings, create_app
from tests.test_api import (
    ALFA,
    ALFA_BANK_ID,
    ALFA_CLABE,
    BETA,
    BETA_BANK_ID,
    HOSTED_ORIGIN,
    PEY_QR_ID,
    PEY_QR_PAYLOAD,
    SUPABASE_KEY,
    SUPABASE_URL,
    SUPABASE_USERS,
    TEST_WEBHOOK_SECRET,
    signed_webhook,
)
from tests.test_qr_expired_e2e import free_port, launch_browser, sync_playwright


class CoDiPushAndLibretitaTests(unittest.TestCase):
    def setUp(self):
        database_directory = self.enterContext(TemporaryDirectory())
        self.database_path = Path(database_directory) / "sales.sqlite3"

    def make_auth_transport(self):
        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/auth/v1/token" and request.url.params.get("grant_type") == "password":
                return httpx.Response(200, json={
                    "access_token": "fixture-access-alfa",
                    "refresh_token": "fixture-refresh-alfa",
                    "expires_in": 3600,
                })
            token = request.headers.get("Authorization", "").removeprefix("Bearer ")
            user = SUPABASE_USERS.get(token)
            if request.url.path == "/auth/v1/user" and user is not None:
                return httpx.Response(200, json=user)
            return httpx.Response(401, json={"message": "invalid"})

        return httpx.MockTransport(handler)

    def sign_in(self, client: TestClient, access_token: str = "fixture-access-alfa") -> None:
        client.cookies.set("__Host-puntocero_access", access_token)
        client.cookies.set("__Host-puntocero_refresh", f"refresh-{access_token}")

    def test_real_codi_push_sends_to_pey_pn_and_settles_on_webhook(self):
        pey_calls = []

        def pey_handler(request: httpx.Request) -> httpx.Response:
            body = request.read()
            pey_calls.append((request.method, request.url.path, body.decode()))
            if request.method == "POST" and request.url.path == "/bank-account":
                return httpx.Response(201, json={"id": ALFA_BANK_ID, "codiStatus": "ACTIVE", "clabe": ALFA_CLABE})
            if request.method == "POST" and request.url.path == "/codi/pn":
                return httpx.Response(200, json={"id": "01HPUSH_TEST_1", "status": "PENDING"})
            return httpx.Response(404, json={"message": "unexpected"})

        settings = Settings(
            mock_payment=False,
            pey_platform_enabled=True,
            pey_api_key="fixture-pey-key",
            pey_webhook_secret=TEST_WEBHOOK_SECRET,
            public_base_url=HOSTED_ORIGIN,
            supabase_url=SUPABASE_URL,
            supabase_publishable_key=SUPABASE_KEY,
            database_path=self.database_path,
        )
        app = create_app(settings, pey_transport=httpx.MockTransport(pey_handler), auth_transport=self.make_auth_transport())
        with TestClient(app, base_url=HOSTED_ORIGIN) as client:
            self.sign_in(client, "fixture-access-alfa")
            self.assertEqual(client.post("/api/bank-account", json={
                "holder_name": "Comercio Alfa", "clabe": ALFA_CLABE, "consent": True, "entity": "PERSON",
            }).status_code, 201)

            req_id = str(uuid4())
            res = client.post("/api/charges/push", json={
                "amount": 150.0,
                "phone_number": "+52 33-1234-5678",
                "concept": "Tacos don Pedro",
                "request_id": req_id,
            })
            self.assertEqual(res.status_code, 201)
            charge = res.json()
            self.assertEqual(charge["payment_method"], "CODI_PUSH")
            self.assertEqual(charge["customer_phone_last4"], "5678")
            self.assertIsNone(charge["payment_url"])
            self.assertIsNone(charge["qr_data"])

            # Idempotencia: reintentar con mismo request_id devuelve 200 y NO reenvía a Pey.
            retry = client.post("/api/charges/push", json={
                "amount": 150.0,
                "phone_number": "3312345678",
                "concept": "Tacos don Pedro",
                "request_id": req_id,
            })
            self.assertEqual(retry.status_code, 200)
            self.assertEqual(retry.json()["id"], charge["id"])
            pn_calls = [c for c in pey_calls if c[1] == "/codi/pn"]
            self.assertEqual(len(pn_calls), 1)
            self.assertIn('"phoneNumber":"3312345678"', pn_calls[0][2].replace(" ", ""))
            self.assertIn(f'"bankAccountId":"{ALFA_BANK_ID}"', pn_calls[0][2].replace(" ", ""))

            # Webhook con monto distinto -> rechazado (200 + registro en pey_webhook_rejections).
            bad_body, bad_headers = signed_webhook({
                "type": "codi.pn.payment_received",
                "transactionId": "TXN-PN-BAD-AMT",
                "numRef": charge["reference"],
                "amount": 149,
                "datePaid": int(time.time()),
                "bankAccountId": ALFA_BANK_ID,
            }, "msg_pn_bad_amt")
            self.assertEqual(client.post("/api/webhooks/pey", content=bad_body, headers=bad_headers).json(), {"status": "rejected"})

            # Webhook con cuenta bancaria distinta -> rechazado.
            bad_bank_body, bad_bank_headers = signed_webhook({
                "type": "codi.pn.payment_received",
                "transactionId": "TXN-PN-BAD-BANK",
                "numRef": charge["reference"],
                "amount": 150,
                "datePaid": int(time.time()),
                "bankAccountId": BETA_BANK_ID,
            }, "msg_pn_bad_bank")
            self.assertEqual(client.post("/api/webhooks/pey", content=bad_bank_body, headers=bad_bank_headers).json(), {"status": "rejected"})

            with closing(sqlite3.connect(self.database_path)) as conn:
                rejections = conn.execute("select count(*) from pey_webhook_rejections").fetchone()[0]
            self.assertEqual(rejections, 2)

            # Webhook válido -> COMPLETED y sumado a total_codi + ahorro.
            ok_body, ok_headers = signed_webhook({
                "type": "codi.pn.payment_received",
                "transactionId": "TXN-PN-OK-1",
                "numRef": charge["reference"],
                "amount": 150,
                "datePaid": int(time.time()),
                "bankAccountId": ALFA_BANK_ID,
            }, "msg_pn_ok_1")
            self.assertEqual(client.post("/api/webhooks/pey", content=ok_body, headers=ok_headers).json(), {"status": "ok"})
            # Deduplicación idempotente.
            self.assertEqual(client.post("/api/webhooks/pey", content=ok_body, headers=ok_headers).json(), {"status": "ok"})

            daily = client.get("/api/transactions").json()
            self.assertEqual(daily["total_ventas"], 150.0)
            self.assertEqual(daily["total_codi"], 150.0)
            self.assertGreater(daily["total_ahorrado_comisiones"], 6.0)
            self.assertEqual(daily["transacciones_exitosas"], 1)

    def test_credit_tab_isolation_push_qr_and_cash_settlement(self):
        def pey_handler(request: httpx.Request) -> httpx.Response:
            if request.method == "POST" and request.url.path == "/bank-account":
                return httpx.Response(201, json={"id": ALFA_BANK_ID, "codiStatus": "ACTIVE", "clabe": ALFA_CLABE})
            if request.method == "POST" and request.url.path == "/codi/pn":
                return httpx.Response(200, json={"id": "01HPUSH_TAB_1"})
            if request.method == "POST" and request.url.path == "/codi/qr":
                return httpx.Response(201, json={"id": PEY_QR_ID, "qrString": PEY_QR_PAYLOAD})
            return httpx.Response(404, json={"message": "unexpected"})

        settings = Settings(
            mock_payment=False,
            pey_platform_enabled=True,
            pey_api_key="fixture-pey-key",
            pey_webhook_secret=TEST_WEBHOOK_SECRET,
            public_base_url=HOSTED_ORIGIN,
            supabase_url=SUPABASE_URL,
            supabase_publishable_key=SUPABASE_KEY,
            database_path=self.database_path,
        )
        app = create_app(settings, pey_transport=httpx.MockTransport(pey_handler), auth_transport=self.make_auth_transport())
        with TestClient(app, base_url=HOSTED_ORIGIN) as client_alfa, TestClient(app, base_url=HOSTED_ORIGIN) as client_beta:
            self.sign_in(client_alfa, "fixture-access-alfa")
            self.sign_in(client_beta, "fixture-access-beta")

            self.assertEqual(client_alfa.post("/api/bank-account", json={
                "holder_name": "Comercio Alfa", "clabe": ALFA_CLABE, "consent": True, "entity": "PERSON",
            }).status_code, 201)

            # 1) Crear fiado de Doña Lupita ($185) y verificar aislamiento ante Beta.
            tab_res = client_alfa.post("/api/credit-tabs", json={
                "customer_name": "Doña Lupita",
                "phone": "33 1111 2222",
                "amount": 185,
                "concept": "Despensa semanal",
            })
            self.assertEqual(tab_res.status_code, 201)
            tab1 = tab_res.json()["tab"]
            self.assertEqual(tab1["phone_last4"], "2222")

            self.assertEqual(client_beta.get("/api/credit-tabs").json()["open_count"], 0)
            self.assertEqual(client_beta.post(f"/api/credit-tabs/{tab1['id']}/cancel", json={}).status_code, 404)
            self.assertEqual(client_beta.post(f"/api/credit-tabs/{tab1['id']}/charge-push", json={}).status_code, 404)

            # 2) Cobrar fiado 1 vía CoDi Push y liquidar vía webhook codi.pn.payment_received.
            push_res = client_alfa.post(f"/api/credit-tabs/{tab1['id']}/charge-push", json={"request_id": str(uuid4())})
            self.assertEqual(push_res.status_code, 201)
            push_charge = push_res.json()
            self.assertEqual(push_charge["credit_tab_id"], tab1["id"])

            body, headers = signed_webhook({
                "type": "codi.pn.payment_received",
                "transactionId": "TXN-TAB-PUSH-1",
                "numRef": push_charge["reference"],
                "amount": 185,
                "datePaid": int(time.time()),
                "bankAccountId": ALFA_BANK_ID,
            }, "msg_tab_push_1")
            self.assertEqual(client_alfa.post("/api/webhooks/pey", content=body, headers=headers).status_code, 200)

            tabs_after = client_alfa.get("/api/credit-tabs").json()
            self.assertEqual(tabs_after["open_count"], 0)
            self.assertEqual(tabs_after["open_total"], 0.0)
            self.assertEqual(tabs_after["tabs"][0]["status"], "PAID")

            # 3) Crear fiado 2 ($75) y liquidar vía QR CoDi webhook (codi.qr.payment_received).
            tab2 = client_alfa.post("/api/credit-tabs", json={
                "customer_name": "Don Beto", "phone": "3355556666", "amount": 75, "concept": "Fruta",
            }).json()["tab"]
            qr_charge = client_alfa.post(f"/api/credit-tabs/{tab2['id']}/charge-qr", json={"request_id": str(uuid4())}).json()
            self.assertEqual(qr_charge["payment_method"], "CODI")
            qr_body, qr_headers = signed_webhook({
                "type": "codi.qr.payment_received",
                "codiQrId": PEY_QR_ID,
                "transactionId": "TXN-TAB-QR-2",
                "amount": 75,
                "datePaid": int(time.time()),
                "bankAccountId": ALFA_BANK_ID,
            }, "msg_tab_qr_2")
            self.assertEqual(client_alfa.post("/api/webhooks/pey", content=qr_body, headers=qr_headers).status_code, 200)
            self.assertEqual(client_alfa.get("/api/credit-tabs").json()["open_count"], 0)

            # 4) Crear fiado 3 ($90) y liquidar en efectivo con idempotencia.
            tab3 = client_alfa.post("/api/credit-tabs", json={
                "customer_name": "Señora Rosa", "phone": "3377778888", "amount": 90, "concept": "Queso",
            }).json()["tab"]
            cash_req = str(uuid4())
            pay1 = client_alfa.post(f"/api/credit-tabs/{tab3['id']}/pay-cash", json={"request_id": cash_req})
            self.assertEqual(pay1.status_code, 201)
            self.assertEqual(pay1.json()["tab"]["status"], "PAID")
            pay_replay = client_alfa.post(f"/api/credit-tabs/{tab3['id']}/pay-cash", json={"request_id": cash_req})
            self.assertEqual(pay_replay.status_code, 200)
            self.assertEqual(client_alfa.post(f"/api/credit-tabs/{tab3['id']}/pay-cash", json={"request_id": str(uuid4())}).status_code, 409)

            daily = client_alfa.get("/api/transactions").json()
            self.assertEqual(daily["total_codi"], 260.0)
            self.assertEqual(daily["total_efectivo"], 90.0)
            self.assertEqual(daily["total_ventas"], 350.0)

    def test_browser_libretita_and_push_demo_e2e(self):
        if sync_playwright is None:
            self.skipTest("Playwright no está instalado.")

        port = free_port()
        origin = f"http://127.0.0.1:{port}"
        settings = Settings(
            mock_payment=True,
            mock_delay=0.6,
            public_base_url=origin,
            supabase_url=SUPABASE_URL,
            supabase_publishable_key=SUPABASE_KEY,
            database_path=self.database_path,
        )
        app_instance = create_app(settings, auth_transport=self.make_auth_transport())
        server = uvicorn.Server(uvicorn.Config(app_instance, host="127.0.0.1", port=port, log_level="error"))
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        deadline = time.time() + 10
        while not server.started and time.time() < deadline:
            time.sleep(0.05)
        self.assertTrue(server.started)

        console_errors: list[str] = []
        try:
            with sync_playwright() as pw:
                browser = launch_browser(pw)
                if browser is None:
                    self.skipTest("Chrome/Chromium no disponible.")
                try:
                    page = browser.new_context(viewport={"width": 360, "height": 780}).new_page()
                    page.on("pageerror", lambda err: console_errors.append(str(err)))
                    page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)

                    page.goto(origin, wait_until="networkidle")
                    page.fill("#auth-email", ALFA["email"])
                    page.fill("#auth-password", "clave-de-prueba-123")
                    page.click("#auth-submit")
                    page.wait_for_selector("#merchant-view:not([hidden])", timeout=8000)

                    # Capturar $120 en Caja y enviarlo a La Libretita con 1 toque.
                    page.click('button[data-add="10000"]')
                    page.click('button[data-add="1000"]')
                    page.click('button[data-add="1000"]')
                    page.click("#open-tab-from-charge")

                    page.wait_for_selector("#libretita:not([hidden])", timeout=5000)
                    self.assertEqual(page.input_value("#tab-amount"), "120.00")
                    page.fill("#tab-customer", "Don José")
                    page.fill("#tab-phone", "33 9876 5432")
                    page.fill("#tab-concept", "Fruta del lunes")
                    page.click("#tab-submit")

                    page.wait_for_selector("#open-tabs-list .tab-card", timeout=5000)
                    self.assertEqual(page.text_content("#tab-badge"), "1")
                    self.assertIn("120.00", page.text_content("#tabs-open-total") or "")

                    # Disparar Push demo desde La Libretita y confirmar liquidación automática.
                    page.click("#open-tabs-list .tab-card .button-primary")
                    page.wait_for_selector("#payment-dialog[open]", timeout=5000)
                    page.wait_for_selector('#payment-dialog[data-status="COMPLETED"]', timeout=6000)
                    page.click("#finish-payment")

                    page.wait_for_selector("#paid-tabs-details:not([hidden])", timeout=5000)
                    self.assertTrue(page.locator("#tab-badge").is_hidden())
                    self.assertIn("Cuentas liquidadas (1)", page.text_content("#paid-tabs-summary") or "")
                    self.assertEqual(console_errors, [])
                finally:
                    browser.close()
        finally:
            server.should_exit = True
            thread.join(timeout=5)

    def test_pey_push_stores_codi_folio_sanitizes_concept_and_logs_safe_errors(self):
        import json as jsonlib

        pey_payloads = []
        pn_mode = {"mode": "ok"}

        def pey_handler(request: httpx.Request) -> httpx.Response:
            body = jsonlib.loads(request.read().decode())
            if request.method == "POST" and request.url.path == "/bank-account":
                return httpx.Response(201, json={"id": ALFA_BANK_ID, "codiStatus": "ACTIVE", "clabe": ALFA_CLABE})
            if request.method == "POST" and request.url.path == "/codi/pn":
                pey_payloads.append(body)
                if pn_mode["mode"] == "ok":
                    return httpx.Response(200, json={
                        "transactionId": "01M9724YTMVK9WKHA6F53DB9TZ",
                        "codiId": "12345678901234567890",
                    })
                if pn_mode["mode"] == "bad_phone":
                    return httpx.Response(400, json={
                        "error": {
                            "type": "INVALID_PARAMETER",
                            "message": "Phone 3322450793 is not registered in CoDi",
                        }
                    })
                return httpx.Response(400, json={
                    "error": {
                        "type": "INVALID_STATE",
                        "message": "API key does not have CoDi enabled",
                    }
                })
            return httpx.Response(404, json={"message": "unexpected"})

        settings = Settings(
            mock_payment=False,
            pey_platform_enabled=True,
            pey_api_key="fixture-pey-key",
            pey_webhook_secret=TEST_WEBHOOK_SECRET,
            public_base_url=HOSTED_ORIGIN,
            supabase_url=SUPABASE_URL,
            supabase_publishable_key=SUPABASE_KEY,
            database_path=self.database_path,
        )
        app = create_app(settings, pey_transport=httpx.MockTransport(pey_handler), auth_transport=self.make_auth_transport())
        with TestClient(app, base_url=HOSTED_ORIGIN) as client:
            self.sign_in(client, "fixture-access-alfa")
            self.assertEqual(client.post("/api/bank-account", json={
                "holder_name": "Comercio Alfa", "clabe": ALFA_CLABE, "consent": True, "entity": "PERSON",
            }).status_code, 201)

            tab = client.post("/api/credit-tabs", json={
                "customer_name": "Doña Lupita: Piña #3",
                "phone": "3311112222",
                "amount": 55,
                "concept": "Fruta",
            }).json()["tab"]

            res = client.post(f"/api/credit-tabs/{tab['id']}/charge-push", json={"request_id": str(uuid4())})
            self.assertEqual(res.status_code, 201)
            charge = res.json()
            self.assertEqual(charge["codi_folio"], "12345678901234567890")
            self.assertEqual(pey_payloads[0]["concept"], "Libretita Dona Lupita Pina 3")

            with closing(sqlite3.connect(self.database_path)) as conn:
                stored_folio = conn.execute("select pey_qr_id from transactions where id = ?", (charge["id"],)).fetchone()[0]
            self.assertEqual(stored_folio, "12345678901234567890")

            # Error 400 de Pey: se registra tipo/mensaje en log SIN exponer teléfonos.
            pn_mode["mode"] = "bad_phone"
            with self.assertLogs("app", level="WARNING") as logs:
                fail1 = client.post("/api/charges/push", json={
                    "amount": 10.0, "phone_number": "3322450793", "concept": "Café #1", "request_id": str(uuid4()),
                })
            self.assertEqual(fail1.status_code, 422)
            self.assertEqual(pey_payloads[1]["concept"], "Cafe 1")
            joined_logs = "\n".join(logs.output)
            self.assertIn("INVALID_PARAMETER", joined_logs)
            self.assertIn("[REDACTED]", joined_logs)
            self.assertNotIn("3322450793", joined_logs)

            pn_mode["mode"] = "invalid_state"
            with self.assertLogs("app", level="WARNING"):
                fail2 = client.post("/api/charges/push", json={
                    "amount": 10.0, "phone_number": "3322450793", "concept": "Prueba", "request_id": str(uuid4()),
                })
            self.assertEqual(fail2.status_code, 422)
            self.assertIn("CoDi Push habilitado", fail2.json()["detail"])

    def test_browser_push_rescue_and_fallback_to_qr_e2e(self):
        if sync_playwright is None:
            self.skipTest("Playwright no está instalado.")

        port = free_port()
        origin = f"http://127.0.0.1:{port}"
        settings = Settings(
            mock_payment=True,
            mock_delay=12.0,
            public_base_url=origin,
            supabase_url=SUPABASE_URL,
            supabase_publishable_key=SUPABASE_KEY,
            database_path=self.database_path,
        )
        app_instance = create_app(settings, auth_transport=self.make_auth_transport())
        server = uvicorn.Server(uvicorn.Config(app_instance, host="127.0.0.1", port=port, log_level="error"))
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        deadline = time.time() + 10
        while not server.started and time.time() < deadline:
            time.sleep(0.05)
        self.assertTrue(server.started)

        console_errors: list[str] = []
        try:
            with sync_playwright() as pw:
                browser = launch_browser(pw)
                if browser is None:
                    self.skipTest("Chrome/Chromium no disponible.")
                try:
                    page = browser.new_context(viewport={"width": 360, "height": 780}).new_page()
                    page.on("pageerror", lambda err: console_errors.append(str(err)))
                    page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)

                    page.goto(origin, wait_until="networkidle")
                    page.fill("#auth-email", ALFA["email"])
                    page.fill("#auth-password", "clave-de-prueba-123")
                    page.click("#auth-submit")
                    page.wait_for_selector("#merchant-view:not([hidden])", timeout=8000)

                    page.click('button[data-add="5000"]')
                    page.click("#open-push-dialog")
                    page.wait_for_selector("#push-dialog[open]", timeout=5000)
                    page.fill("#push-phone", "3322450793")
                    page.click("#submit-push")

                    page.wait_for_selector("#payment-dialog[open]", timeout=5000)
                    page.wait_for_selector("#push-rescue:not([hidden])", timeout=5000)
                    self.assertTrue(page.locator("#share-push-guide").is_visible())
                    self.assertTrue(page.locator("#fallback-push-qr").is_visible())
                    push_wa_href = page.get_attribute("#share-push-guide", "href") or ""
                    self.assertTrue(push_wa_href.startswith("https://wa.me/523322450793?text="))
                    self.assertEqual(page.get_attribute("#share-push-guide", "target"), "_blank")

                    # 1-tap fallback a QR CoDi sin perder la venta.
                    page.click("#fallback-push-qr")
                    page.wait_for_selector("#payment-visual:not([hidden])", timeout=5000)
                    self.assertTrue(page.locator("#push-rescue").is_hidden())
                    self.assertTrue(page.locator("#payment-share").is_visible())
                    qr_wa_href = page.get_attribute("#share-payment", "href") or ""
                    self.assertTrue(qr_wa_href.startswith("https://wa.me/523322450793?text="))
                    self.assertEqual(page.get_attribute("#share-payment", "target"), "_blank")
                    self.assertIn("%2Fpago%2F", qr_wa_href)
                    self.assertEqual(console_errors, [])
                finally:
                    browser.close()
        finally:
            server.should_exit = True
            thread.join(timeout=5)


if __name__ == "__main__":
    unittest.main()
