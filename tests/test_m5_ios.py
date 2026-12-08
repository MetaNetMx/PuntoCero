import struct
import threading
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import uvicorn
from fastapi.testclient import TestClient

from app import Settings, create_app
from tests.test_api import HOSTED_ORIGIN, SUPABASE_KEY, SUPABASE_URL
from tests.test_qr_expired_e2e import free_port, launch_browser, sync_playwright


class M5IosPwaAndUniversalLinksTests(unittest.TestCase):
    def setUp(self):
        database_directory = self.enterContext(TemporaryDirectory())
        self.database_path = Path(database_directory) / "sales.sqlite3"

    def test_ios_meta_tags_icons_and_apple_app_site_association(self):
        settings = Settings(
            mock_payment=True,
            public_base_url=HOSTED_ORIGIN,
            supabase_url=SUPABASE_URL,
            supabase_publishable_key=SUPABASE_KEY,
            database_path=self.database_path,
            apple_team_id="TEAM123456",
            ios_bundle_id="mx.puntocero.app",
        )
        app = create_app(settings)
        with TestClient(app, base_url=HOSTED_ORIGIN) as client:
            home = client.get("/")
            self.assertEqual(home.status_code, 200)
            self.assertIn("viewport-fit=cover", home.text)
            self.assertIn('name="apple-mobile-web-app-capable" content="yes"', home.text)
            self.assertIn('name="apple-mobile-web-app-status-bar-style" content="black-translucent"', home.text)
            self.assertIn('href="/static/apple-touch-icon-180.png"', home.text)
            self.assertIn('href="/static/apple-splash-1170x2532.png"', home.text)
            self.assertIn('id="ios-install-banner"', home.text)

            aasa = client.get("/.well-known/apple-app-site-association")
            self.assertEqual(aasa.status_code, 200)
            self.assertIn("application/json", aasa.headers.get("content-type", ""))
            body = aasa.json()
            self.assertEqual(body["applinks"]["details"][0]["appIDs"], ["TEAM123456.mx.puntocero.app"])
            self.assertEqual(body["webcredentials"]["apps"], ["TEAM123456.mx.puntocero.app"])

            icon = client.get("/apple-touch-icon.png")
            self.assertEqual(icon.status_code, 200)
            self.assertEqual(icon.headers.get("content-type"), "image/png")
            self.assertEqual(icon.content[:8], b"\x89PNG\r\n\x1a\n")
            width, height, _bit_depth, color_type = struct.unpack(">IIBB", icon.content[16:26])
            self.assertEqual((width, height, color_type), (180, 180, 2))  # 180x180 opaque RGB

            precomposed = client.get("/apple-touch-icon-precomposed.png")
            self.assertEqual(precomposed.status_code, 200)

            splash = client.get("/static/apple-splash-1170x2532.png")
            self.assertEqual(splash.status_code, 200)
            self.assertEqual(splash.content[:8], b"\x89PNG\r\n\x1a\n")

    def test_browser_ios_install_banner_shows_on_iphone_safari_and_dismisses_cleanly(self):
        if sync_playwright is None:
            self.skipTest("Playwright no está instalado.")

        port = free_port()
        origin = f"http://127.0.0.1:{port}"
        settings = Settings(
            mock_payment=True,
            public_base_url=origin,
            supabase_url=SUPABASE_URL,
            supabase_publishable_key=SUPABASE_KEY,
            database_path=self.database_path,
        )
        app_instance = create_app(settings)
        server = uvicorn.Server(uvicorn.Config(app_instance, host="127.0.0.1", port=port, log_level="error"))
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        deadline = time.time() + 10
        while not server.started and time.time() < deadline:
            time.sleep(0.05)
        self.assertTrue(server.started)

        iphone_ua = (
            "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) "
            "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1"
        )
        page_errors: list[str] = []
        try:
            with sync_playwright() as pw:
                browser = launch_browser(pw)
                if browser is None:
                    self.skipTest("Chrome/Chromium no disponible.")
                try:
                    # 1) Safari en iPhone -> muestra guía de instalación y se oculta al descartar.
                    ctx_safari = browser.new_context(viewport={"width": 390, "height": 844}, user_agent=iphone_ua)
                    page = ctx_safari.new_page()
                    page.on("pageerror", lambda err: page_errors.append(str(err)))
                    page.goto(origin, wait_until="networkidle")
                    page.wait_for_selector("#ios-install-banner:not([hidden])", timeout=5000)
                    self.assertIn("Agregar a inicio", page.text_content("#ios-install-banner") or "")
                    page.click("#dismiss-ios-banner")
                    self.assertTrue(page.locator("#ios-install-banner").is_hidden())
                    page.reload(wait_until="networkidle")
                    self.assertTrue(page.locator("#ios-install-banner").is_hidden())
                    ctx_safari.close()

                    # 2) Dentro del wrapper nativo PuntoCeroiOS -> el banner NO aparece.
                    ctx_native = browser.new_context(
                        viewport={"width": 390, "height": 844},
                        user_agent=iphone_ua + " PuntoCeroiOS/1.0",
                    )
                    page2 = ctx_native.new_page()
                    page2.on("pageerror", lambda err: page_errors.append(str(err)))
                    page2.goto(origin, wait_until="networkidle")
                    self.assertTrue(page2.locator("#ios-install-banner").is_hidden())
                    ctx_native.close()

                    self.assertEqual(page_errors, [])
                finally:
                    browser.close()
        finally:
            server.should_exit = True
            thread.join(timeout=5)


if __name__ == "__main__":
    unittest.main()
