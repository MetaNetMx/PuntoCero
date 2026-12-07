import json
import unittest
from base64 import urlsafe_b64encode
from hashlib import sha256

import httpx
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from auth import AuthSettings, AuthUser, BrowserAuth


ORIGIN = "https://puntocero.example"
SUPABASE_URL = "https://provider.example"
PUBLISHABLE = "sb_publishable_placeholder"
CREDENTIALS = {"email": "comercio@gmail.com", "password": "demo-password"}
SIGNUP = {**CREDENTIALS, "name": "La Esquina"}
UPSTREAM_USER = {"id": "ad1d1991-4bd6-4ea3-8de4-493f88c91245", "email": CREDENTIALS["email"],
                 "user_metadata": {"name": "La Esquina", "is_admin": True}}
PUBLIC_USER = {"id": UPSTREAM_USER["id"], "email": CREDENTIALS["email"], "name": "La Esquina"}
TOKENS = {"access_token": "mock.access.jwt", "refresh_token": "mock-refresh", "expires_in": 3600,
          "user": {"id": "ignore-claims-from-token-response"}}
ROTATED = {"access_token": "mock.rotated.jwt", "refresh_token": "mock-rotated-refresh", "expires_in": 3600}


class BrowserAuthTests(unittest.TestCase):
    def app(self, upstream_handler, origin=ORIGIN, domains=()):
        def upstream(request):
            self.assertEqual(request.url.host, "provider.example")
            self.assertEqual(request.headers["apikey"], PUBLISHABLE)
            return upstream_handler(request)

        settings = AuthSettings(SUPABASE_URL, PUBLISHABLE, origin, allowed_email_domains=domains)
        auth = BrowserAuth(settings, transport=httpx.MockTransport(upstream))
        app = FastAPI()
        app.include_router(auth.router)

        @app.get("/private")
        async def private(user: AuthUser = Depends(auth.require_user)):
            return {"owner_id": user.id}

        return auth, TestClient(app, base_url=origin)

    def test_signup_uses_pkce_and_verifies_identity_on_confirmation(self):
        challenge = None

        def upstream(request):
            nonlocal challenge
            if request.url.path == "/auth/v1/signup":
                self.assertEqual(request.url.params["redirect_to"], f"{ORIGIN}/auth/confirm")
                data = json.loads(request.content)
                self.assertEqual(data["email"], CREDENTIALS["email"])
                self.assertEqual(data["data"], {"name": "La Esquina"})
                self.assertEqual(data["code_challenge_method"], "s256")
                challenge = data["code_challenge"]
                return httpx.Response(200, json=UPSTREAM_USER)
            if request.url.path == "/auth/v1/token":
                self.assertEqual(request.url.params["grant_type"], "pkce")
                data = json.loads(request.content)
                self.assertEqual(data["auth_code"], "confirm-once")
                verifier_digest = sha256(data["code_verifier"].encode("ascii")).digest()
                self.assertEqual(urlsafe_b64encode(verifier_digest).decode("ascii").rstrip("="), challenge)
                return httpx.Response(200, json=TOKENS)
            self.assertEqual(request.url.path, "/auth/v1/user")
            self.assertEqual(request.headers["Authorization"], "Bearer mock.access.jwt")
            return httpx.Response(200, json=UPSTREAM_USER)

        auth, client = self.app(upstream)
        with client:
            signup = client.post("/api/auth/signup", json=SIGNUP, headers={"Origin": ORIGIN})
            self.assertEqual(signup.status_code, 201, signup.text)
            self.assertEqual(signup.json(), {"user": None, "confirmation_required": True})
            self.assertIn(auth.verifier_cookie, client.cookies)
            self.assertIn("HttpOnly", signup.headers["Set-Cookie"])
            self.assertIn("Secure", signup.headers["Set-Cookie"])
            self.assertNotIn(auth.access_cookie, client.cookies)

            confirmed = client.get("/auth/confirm?code=confirm-once", follow_redirects=False)
            self.assertEqual(confirmed.headers["Location"], "/?confirmed=1")
            self.assertEqual(confirmed.headers["Referrer-Policy"], "no-referrer")
            self.assertNotIn(auth.verifier_cookie, client.cookies)
            self.assertEqual(client.get("/api/auth/session").json(), {"user": PUBLIC_USER})
            self.assertEqual(client.get("/private").json(), {"owner_id": PUBLIC_USER["id"]})

            repeated = client.get("/auth/confirm?code=confirm-once", follow_redirects=False)
            self.assertEqual(repeated.headers["Location"], "/?confirmation=error")

    def test_login_refresh_and_logout_leave_tokens_in_httponly_cookies(self):
        requests_seen = []

        def upstream(request):
            endpoint = request.url.path.rsplit("/", 1)[1]
            bearer = request.headers.get("Authorization")
            if endpoint == "user":
                if bearer == "Bearer expired-jwt":
                    return httpx.Response(401, json={"code": "bad_jwt"})
                self.assertIn(bearer, {"Bearer mock.access.jwt", "Bearer mock.rotated.jwt"})
                return httpx.Response(200, json=UPSTREAM_USER)
            if endpoint == "logout":
                self.assertEqual(request.url.params["scope"], "local")
                self.assertEqual(bearer, "Bearer mock.rotated.jwt")
                requests_seen.append("logout")
                return httpx.Response(204)
            grant = request.url.params["grant_type"]
            requests_seen.append(grant)
            if grant == "password":
                self.assertEqual(json.loads(request.content), CREDENTIALS)
                return httpx.Response(200, json=TOKENS)
            self.assertEqual(grant, "refresh_token")
            self.assertEqual(json.loads(request.content), {"refresh_token": "mock-refresh"})
            return httpx.Response(200, json=ROTATED)

        auth, client = self.app(upstream)
        with client:
            login = client.post("/api/auth/login", json=CREDENTIALS)
            self.assertEqual(login.json(), {"user": PUBLIC_USER})
            self.assertIn("no-store", login.headers["Cache-Control"])
            cookies = login.headers.get_list("Set-Cookie")
            self.assertEqual(len(cookies), 2)
            self.assertTrue(all("HttpOnly" in cookie and "Secure" in cookie and "SameSite=lax" in cookie for cookie in cookies))
            self.assertNotIn(TOKENS["refresh_token"], login.text)
            client.cookies.set(auth.access_cookie, "expired-jwt", domain="puntocero.example", path="/")

            reopened = client.get("/api/auth/session")
            self.assertEqual(reopened.json(), {"user": PUBLIC_USER})
            self.assertEqual(client.cookies[auth.refresh_cookie], ROTATED["refresh_token"])

            logout = client.post("/api/auth/logout", json={})
            self.assertEqual(logout.json(), {"user": None})
            self.assertNotIn(auth.access_cookie, client.cookies)
            self.assertNotIn(auth.refresh_cookie, client.cookies)
            self.assertEqual(client.get("/private").status_code, 401)
            self.assertEqual(requests_seen, ["password", "refresh_token", "logout"])

    def test_cross_site_posts_and_invalid_input_do_not_reach_supabase(self):
        def forbidden_upstream(_request):
            self.fail("El proveedor no debe recibir solicitudes rechazadas.")

        _, client = self.app(forbidden_upstream)
        with client:
            rejected = client.post("/api/auth/signup", json=SIGNUP, headers={"Origin": "https://otro.example"})
            self.assertEqual(rejected.status_code, 403)
            self.assertEqual(client.post("/api/auth/logout", content="{}").status_code, 415)
            short_password = client.post("/api/auth/signup", json={**SIGNUP, "password": "secreto"})
            self.assertEqual(short_password.status_code, 422)
            self.assertNotIn("secreto", short_password.text)

    def test_any_email_domain_signs_up_unless_the_operator_restricts_domains(self):
        signups = []

        def upstream(request):
            signups.append(json.loads(request.content)["email"])
            return httpx.Response(200, json={"id": UPSTREAM_USER["id"]})

        _, client = self.app(upstream)
        with client:
            created = client.post("/api/auth/signup", json={**SIGNUP, "email": "Tienda@Hotmail.com"})
            self.assertEqual(created.status_code, 201, created.text)
            self.assertIs(created.json()["confirmation_required"], True)
        self.assertEqual(signups, ["tienda@hotmail.com"])

        def forbidden_upstream(_request):
            self.fail("Un dominio no habilitado no debe llegar al proveedor.")

        _, restricted = self.app(forbidden_upstream, domains=("gmail.com",))
        with restricted:
            rejected = restricted.post("/api/auth/signup", json={**SIGNUP, "email": "tienda@example.com"})
            self.assertEqual(rejected.status_code, 400)

    def test_login_attempts_are_limited_per_email_before_reaching_supabase(self):
        attempts = []

        def upstream(request):
            attempts.append(json.loads(request.content)["email"])
            return httpx.Response(400, json={"error_code": "invalid_credentials"})

        _, client = self.app(upstream)
        with client:
            for _ in range(10):
                self.assertEqual(client.post("/api/auth/login", json=CREDENTIALS).status_code, 401)
            blocked = client.post("/api/auth/login", json=CREDENTIALS)
            self.assertEqual(blocked.status_code, 429)
            other = client.post("/api/auth/login", json={**CREDENTIALS, "email": "otro@gmail.com"})
            self.assertEqual(other.status_code, 401)
        self.assertEqual(len(attempts), 11)

    def test_invalid_access_token_cannot_authenticate_without_a_valid_refresh(self):
        def upstream(request):
            self.assertEqual(request.url.path, "/auth/v1/user")
            return httpx.Response(403, json={"code": "bad_jwt"})

        auth, client = self.app(upstream, origin="http://127.0.0.1:8000")
        with client:
            client.cookies.set(auth.access_cookie, "not-supabase-jwt", domain="127.0.0.1", path="/")
            self.assertEqual(client.get("/private").status_code, 401)
            session = client.get("/api/auth/session")
            self.assertEqual(session.json(), {"user": None})
            self.assertNotIn(auth.access_cookie, client.cookies)
            self.assertTrue(all("Secure" not in cookie for cookie in session.headers.get_list("Set-Cookie")))

    def test_unavailable_supabase_does_not_delete_existing_session(self):
        def upstream(_request):
            return httpx.Response(503)

        auth, client = self.app(upstream)
        with client:
            client.cookies.set(auth.access_cookie, "existing-jwt", domain="puntocero.example", path="/")
            response = client.get("/api/auth/session")
            self.assertEqual(response.status_code, 503)
            self.assertIn(auth.access_cookie, client.cookies)


if __name__ == "__main__":
    unittest.main()
