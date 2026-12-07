import sqlite3
import threading
import time
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx
import uvicorn
from fastapi.testclient import TestClient

from app import Settings, create_app
from tests.test_api import (
    ALFA,
    HOSTED_ORIGIN,
    SUPABASE_KEY,
    SUPABASE_URL,
    SUPABASE_USERS,
)
from tests.test_qr_expired_e2e import free_port, launch_browser, sync_playwright


class M3OfflineVoiceAndQrTests(unittest.TestCase):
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

    def test_permissions_policy_allows_self_microphone_and_public_page_shows_bank_guide(self):
        settings = Settings(
            mock_payment=True,
            public_base_url=HOSTED_ORIGIN,
            supabase_url=SUPABASE_URL,
            supabase_publishable_key=SUPABASE_KEY,
            database_path=self.database_path,
        )
        app = create_app(settings, auth_transport=self.make_auth_transport())
        with TestClient(app, base_url=HOSTED_ORIGIN) as client:
            home = client.get("/")
            self.assertEqual(home.status_code, 200)
            self.assertIn("microphone=(self)", home.headers.get("permissions-policy", ""))
            self.assertIn('id="voice-charge"', home.text)
            self.assertIn('id="flip-qr"', home.text)
            self.assertIn('id="bank-guide"', home.text)
            self.assertIn('id="offline-sync-bar"', home.text)

            self.sign_in(client)
            charge = client.post("/api/charges", json={"amount": 45.0, "concept": "Tacos"}).json()
            public_path = charge["payment_url"].removeprefix(HOSTED_ORIGIN)
            public_page = client.get(public_path)
            self.assertEqual(public_page.status_code, 200)
            self.assertIn("¿Cómo pago con mi banco?", public_page.text)
            self.assertIn("Banco Azteca", public_page.text)
            self.assertIn("BBVA", public_page.text)

    def test_browser_offline_cash_queue_and_auto_sync_e2e(self):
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

        page_errors: list[str] = []
        try:
            with sync_playwright() as pw:
                browser = launch_browser(pw)
                if browser is None:
                    self.skipTest("Chrome/Chromium no disponible.")
                try:
                    context = browser.new_context(viewport={"width": 360, "height": 780})
                    page = context.new_page()
                    page.on("pageerror", lambda err: page_errors.append(str(err)))

                    page.goto(origin, wait_until="networkidle")
                    page.fill("#auth-email", ALFA["email"])
                    page.fill("#auth-password", "clave-de-prueba-123")
                    page.click("#auth-submit")
                    page.wait_for_selector("#merchant-view:not([hidden])", timeout=8000)

                    # Simular pérdida total de red.
                    context.set_offline(True)
                    page.evaluate("window.dispatchEvent(new Event('offline'))")

                    # Venta 1 en efectivo offline: $60.00
                    page.click('button[data-add="5000"]')
                    page.click('button[data-add="1000"]')
                    page.click("#concept-details summary")
                    page.fill("#concept", "Tacos sin señal")
                    page.click("#submit-cash")
                    page.wait_for_selector("#payment-dialog[open]", timeout=5000)
                    self.assertIn("Efectivo guardado sin señal", page.text_content("#payment-title") or "")
                    page.click("#finish-payment")

                    # Venta 2 en efectivo offline: $25.00
                    page.click('button[data-key="2"]')
                    page.click('button[data-key="5"]')
                    page.click("#submit-cash")
                    page.wait_for_selector("#payment-dialog[open]", timeout=5000)
                    page.click("#finish-payment")

                    # Verificar barra de sincronización pendiente y visibilidad en Corte offline.
                    page.wait_for_selector("#offline-sync-bar:not([hidden])", timeout=5000)
                    self.assertEqual(page.text_content("#sales-badge"), "2")
                    self.assertIn("2 ventas en efectivo sin sincronizar", page.text_content("#offline-sync-text") or "")
                    self.assertIn("85.00", page.text_content("#offline-sync-text") or "")

                    page.click('button[data-section="ventas"]')
                    page.wait_for_selector('#transaction-list [data-status="OFFLINE_PENDING"]', timeout=5000)
                    self.assertEqual(page.locator('#transaction-list [data-status="OFFLINE_PENDING"]').count(), 2)

                    # Volver a estar en línea -> sincronización automática e idempotente.
                    context.set_offline(False)
                    page.evaluate("window.dispatchEvent(new Event('online'))")
                    page.wait_for_selector("#offline-sync-bar[hidden]", state="attached", timeout=8000)
                    self.assertTrue(page.locator("#sales-badge").is_hidden())
                    page.wait_for_function(
                        "() => (document.getElementById('total-cash')?.textContent || '').includes('85.00')",
                        timeout=8000,
                    )
                    self.assertEqual(page.text_content("#total-paid"), "2")

                    with closing(sqlite3.connect(self.database_path)) as conn:
                        rows = conn.execute(
                            "select amount_cents, payment_method, status from transactions order by reference"
                        ).fetchall()
                    self.assertEqual(rows, [(6000, "CASH", "COMPLETED"), (2500, "CASH", "COMPLETED")])
                    self.assertEqual(page_errors, [])
                finally:
                    browser.close()
        finally:
            server.should_exit = True
            thread.join(timeout=5)

    def test_browser_voice_charge_flip_qr_and_bank_guide_e2e(self):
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
                    context = browser.new_context(viewport={"width": 360, "height": 780})
                    context.add_init_script("""
                        window.__mockTranscripts = [
                            "ciento veinticinco pesos con cincuenta centavos de tacos al pastor",
                            "cobra dos cientos treinta pesos por fruta fresca",
                            "mil quinientos pesos"
                        ];
                        window.SpeechRecognition = class MockSpeechRecognition {
                            start() {
                                if (this.onstart) this.onstart();
                                const next = window.__mockTranscripts.shift() || "";
                                setTimeout(() => {
                                    if (this.onresult) {
                                        this.onresult({ results: [[{ transcript: next }]] });
                                    }
                                    if (this.onend) this.onend();
                                }, 30);
                            }
                            stop() { if (this.onend) this.onend(); }
                            abort() { if (this.onend) this.onend(); }
                        };
                    """)
                    page = context.new_page()
                    page.on("pageerror", lambda err: console_errors.append(str(err)))
                    page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)

                    page.goto(origin, wait_until="networkidle")
                    page.fill("#auth-email", ALFA["email"])
                    page.fill("#auth-password", "clave-de-prueba-123")
                    page.click("#auth-submit")
                    page.wait_for_selector("#merchant-view:not([hidden])", timeout=8000)

                    # 1) Voz: "ciento veinticinco pesos con cincuenta centavos de tacos al pastor"
                    page.click("#voice-charge")
                    page.wait_for_function(
                        "() => (document.getElementById('amount')?.textContent || '').includes('125.50')",
                        timeout=5000,
                    )
                    self.assertEqual(page.input_value("#concept"), "Tacos al pastor")
                    self.assertIn("$125.50", page.text_content("#voice-status") or "")

                    # 2) Voz: "cobra dos cientos treinta pesos por fruta fresca"
                    page.click("#voice-charge")
                    page.wait_for_function(
                        "() => (document.getElementById('amount')?.textContent || '').includes('230.00')",
                        timeout=5000,
                    )
                    self.assertEqual(page.input_value("#concept"), "Fruta fresca")

                    # 3) Voz: "mil quinientos pesos" -> abrir QR demo y probar Girar QR 180° + Guía de bancos.
                    page.click("#voice-charge")
                    page.wait_for_function(
                        "() => (document.getElementById('amount')?.textContent || '').includes('1,500.00')",
                        timeout=5000,
                    )
                    page.click("#submit-charge")
                    page.wait_for_selector("#payment-dialog[open]", timeout=5000)
                    page.wait_for_selector("#flip-qr:not([hidden])", timeout=5000)
                    self.assertEqual(page.get_attribute("#flip-qr", "aria-pressed"), "false")

                    page.click("#flip-qr")
                    self.assertEqual(page.get_attribute("#flip-qr", "aria-pressed"), "true")
                    self.assertIn("is-flipped", page.get_attribute("#payment-visual", "class") or "")
                    self.assertTrue(page.locator("#qr-customer-amount").is_visible())
                    self.assertIn("1,500.00", page.text_content("#qr-customer-amount") or "")

                    page.click("#flip-qr")
                    self.assertEqual(page.get_attribute("#flip-qr", "aria-pressed"), "false")
                    self.assertNotIn("is-flipped", page.get_attribute("#payment-visual", "class") or "")

                    # Guía rápida por banco
                    page.wait_for_selector("#bank-guide:not([hidden])", timeout=5000)
                    page.click("#bank-guide summary")
                    self.assertTrue(page.locator("#bank-guide ul").is_visible())
                    self.assertIn("Banco Azteca", page.text_content("#bank-guide") or "")
                    self.assertEqual(console_errors, [])
                finally:
                    browser.close()
        finally:
            server.should_exit = True
            thread.join(timeout=5)


if __name__ == "__main__":
    unittest.main()
