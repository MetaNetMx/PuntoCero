import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi.testclient import TestClient

from app import DEFAULT_ANDROID_PACKAGE, DEFAULT_ANDROID_SHA256, Settings, create_app
from tests.test_api import HOSTED_ORIGIN, SUPABASE_KEY, SUPABASE_URL


class M5AndroidPwaAndAssetLinksTests(unittest.TestCase):
    def setUp(self):
        database_directory = self.enterContext(TemporaryDirectory())
        self.database_path = Path(database_directory) / "sales.sqlite3"

    def test_assetlinks_json_and_manifest_are_public_and_valid_for_twa(self):
        settings = Settings(
            mock_payment=True,
            public_base_url=HOSTED_ORIGIN,
            supabase_url=SUPABASE_URL,
            supabase_publishable_key=SUPABASE_KEY,
            database_path=self.database_path,
        )
        app = create_app(settings)
        with TestClient(app, base_url=HOSTED_ORIGIN) as client:
            links = client.get("/.well-known/assetlinks.json")
            self.assertEqual(links.status_code, 200)
            self.assertIn("application/json", links.headers.get("content-type", ""))
            payload = links.json()
            self.assertEqual(len(payload), 1)
            self.assertIn("delegate_permission/common.handle_all_urls", payload[0]["relation"])
            self.assertEqual(payload[0]["target"]["namespace"], "android_app")
            self.assertEqual(payload[0]["target"]["package_name"], DEFAULT_ANDROID_PACKAGE)
            self.assertEqual(payload[0]["target"]["sha256_cert_fingerprints"], list(DEFAULT_ANDROID_SHA256))

            manifest = client.get("/static/manifest.webmanifest")
            self.assertEqual(manifest.status_code, 200)
            data = manifest.json()
            self.assertEqual(data["display"], "standalone")
            self.assertEqual(data["start_url"], "/")
            self.assertEqual(data["theme_color"], "#122b24")
            purposes = {(icon["sizes"], icon["purpose"]) for icon in data["icons"]}
            self.assertIn(("192x192", "any"), purposes)
            self.assertIn(("192x192", "maskable"), purposes)
            self.assertIn(("512x512", "any"), purposes)
            self.assertIn(("512x512", "maskable"), purposes)

    def test_assetlinks_supports_custom_package_and_multiple_fingerprints(self):
        custom_fp = "AA:BB:CC:DD:EE:FF:00:11:22:33:44:55:66:77:88:99:AA:BB:CC:DD:EE:FF:00:11:22:33:44:55:66:77:88:99"
        settings = Settings(
            mock_payment=True,
            public_base_url=HOSTED_ORIGIN,
            supabase_url=SUPABASE_URL,
            supabase_publishable_key=SUPABASE_KEY,
            database_path=self.database_path,
            android_package_name="mx.puntocero.staging",
            android_sha256_fingerprints=(custom_fp,),
        )
        app = create_app(settings)
        with TestClient(app, base_url=HOSTED_ORIGIN) as client:
            res = client.get("/.well-known/assetlinks.json")
            self.assertEqual(res.status_code, 200)
            target = res.json()[0]["target"]
            self.assertEqual(target["package_name"], "mx.puntocero.staging")
            self.assertEqual(target["sha256_cert_fingerprints"], [custom_fp])


if __name__ == "__main__":
    unittest.main()
