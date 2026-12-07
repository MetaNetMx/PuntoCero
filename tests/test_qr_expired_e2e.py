import socket
import threading
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import httpx
import uvicorn

import app as puntocero_app
from app import Settings, create_app
from tests.test_api import (
    ALFA,
    ALFA_BANK_ID,
    ALFA_CLABE,
    PEY_QR_ID,
    PEY_QR_PAYLOAD,
    SUPABASE_KEY,
    SUPABASE_URL,
    TEST_WEBHOOK_SECRET,
    signed_webhook,
)

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def launch_browser(playwright):
    for kwargs in ({"channel": "chrome"}, {}):
        try:
            return playwright.chromium.launch(**kwargs)
        except Exception:
            continue
    return None


class QRExpiredBrowserE2ETests(unittest.TestCase):
    def test_expired_qr_shows_grace_state_and_confirms_late_webhook_live(self):
        if sync_playwright is None:
            self.skipTest("Playwright no está instalado en este entorno.")

        temp_dir = self.enterContext(TemporaryDirectory())
        db_path = Path(temp_dir) / "e2e.sqlite3"
        port = free_port()
        origin = f"http://127.0.0.1:{port}"

        def auth_handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/auth/v1/token" and request.url.params.get("grant_type") == "password":
                return httpx.Response(200, json={
                    "access_token": "fixture-access-alfa",
                    "refresh_token": "fixture-refresh-alfa",
                    "expires_in": 3600,
                })
            if request.url.path == "/auth/v1/user" and request.headers.get("Authorization") == "Bearer fixture-access-alfa":
                return httpx.Response(200, json=ALFA)
            return httpx.Response(401, json={"message": "invalid"})

        def pey_handler(request: httpx.Request) -> httpx.Response:
            if request.method == "POST" and request.url.path == "/bank-account":
                return httpx.Response(201, json={"id": ALFA_BANK_ID, "codiStatus": "ACTIVE", "clabe": ALFA_CLABE})
            if request.method == "POST" and request.url.path == "/codi/qr":
                return httpx.Response(201, json={"id": PEY_QR_ID, "qrString": PEY_QR_PAYLOAD})
            return httpx.Response(404, json={"message": "unexpected"})

        settings = Settings(
            mock_payment=False,
            pey_platform_enabled=True,
            pey_api_key="fixture-pey-key",
            pey_webhook_secret=TEST_WEBHOOK_SECRET,
            public_base_url=origin,
            supabase_url=SUPABASE_URL,
            supabase_publishable_key=SUPABASE_KEY,
            database_path=db_path,
        )

        # QR de 2 segundos + ventana de gracia activa para probar la transición real en navegador.
        # En prueba local HTTP sobre 127.0.0.1 omitimos sólo el chequeo HTTPS de Settings.validate().
        with patch.object(puntocero_app, "QR_DURATION", 2), patch.object(Settings, "validate", lambda self: None):
            app_instance = create_app(
                settings,
                pey_transport=httpx.MockTransport(pey_handler),
                auth_transport=httpx.MockTransport(auth_handler),
            )
            config = uvicorn.Config(app_instance, host="127.0.0.1", port=port, log_level="error")
            server = uvicorn.Server(config)
            thread = threading.Thread(target=server.run, daemon=True)
            thread.start()

            deadline = time.time() + 10
            while not server.started and time.time() < deadline:
                time.sleep(0.05)
            self.assertTrue(server.started, "El servidor local de prueba no arrancó.")

            console_errors: list[str] = []
            try:
                with sync_playwright() as pw:
                    browser = launch_browser(pw)
                    if browser is None:
                        self.skipTest("No hay binario de Chromium/Chrome disponible para Playwright.")
                    try:
                        context = browser.new_context(viewport={"width": 360, "height": 780})
                        page = context.new_page()
                        page.on("pageerror", lambda err: console_errors.append(str(err)))
                        page.on(
                            "console",
                            lambda msg: console_errors.append(msg.text) if msg.type == "error" else None,
                        )

                        page.goto(origin, wait_until="networkidle")
                        page.fill("#auth-email", ALFA["email"])
                        page.fill("#auth-password", "clave-de-prueba-123")
                        page.click("#auth-submit")
                        page.wait_for_selector("#merchant-view:not([hidden])", timeout=8000)

                        # Vincular cuenta bancaria activa vía API de sesión en el navegador.
                        link_status = page.evaluate(
                            """async (clabe) => {
                                const res = await fetch('/api/bank-account', {
                                    method: 'POST',
                                    headers: { 'Content-Type': 'application/json' },
                                    body: JSON.stringify({
                                        holder_name: 'Comercio Alfa',
                                        clabe,
                                        consent: true,
                                        entity: 'PERSON',
                                    }),
                                });
                                return res.status;
                            }""",
                            ALFA_CLABE,
                        )
                        self.assertIn(link_status, (200, 201))
                        page.reload(wait_until="networkidle")
                        page.wait_for_selector("#merchant-view:not([hidden])", timeout=8000)

                        # Capturar $150 y generar QR CoDi real.
                        page.click('button[data-add="10000"]')
                        page.click('button[data-add="5000"]')
                        page.click("#submit-charge")

                        page.wait_for_selector("#payment-dialog[open]", timeout=8000)
                        self.assertEqual(page.text_content("#payment-title"), "Escanear QR")
                        self.assertFalse(page.locator("#payment-visual").is_hidden())

                        # Esperar a que venza el QR (2s) y verificar estado de gracia en pantalla.
                        page.wait_for_selector('#payment-dialog[data-expired="true"]', timeout=6000)
                        self.assertEqual(page.text_content("#payment-title"), "QR vencido")
                        self.assertEqual(page.text_content("#waiting-label"), "Verificando un posible pago")
                        self.assertTrue(page.locator("#payment-visual").is_hidden())
                        self.assertIn("espera unos segundos", page.text_content("#payment-description") or "")

                        # Enviar webhook tardío firmado dentro del periodo de gracia.
                        body, headers = signed_webhook(
                            {
                                "type": "codi.qr.payment_received",
                                "codiQrId": PEY_QR_ID,
                                "transactionId": "TXN-LATE-E2E-1",
                                "amount": 150,
                                "datePaid": int(time.time()),
                                "bankAccountId": ALFA_BANK_ID,
                            },
                            event_id="msg_e2e_late_1",
                        )
                        webhook_res = httpx.post(f"{origin}/api/webhooks/pey", content=body, headers=headers, timeout=5)
                        self.assertEqual(webhook_res.status_code, 200)

                        # Confirmar transición en vivo a pagado en el navegador.
                        page.wait_for_selector('#payment-dialog[data-status="COMPLETED"]', timeout=6000)
                        self.assertEqual(page.text_content("#payment-title"), "¡Cobro recibido!")
                        self.assertFalse(page.locator("#payment-saving").is_hidden())
                        self.assertEqual(console_errors, [])
                    finally:
                        browser.close()
            finally:
                server.should_exit = True
                thread.join(timeout=5)


if __name__ == "__main__":
    unittest.main()
