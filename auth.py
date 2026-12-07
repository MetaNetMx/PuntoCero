"""Supabase Auth para un navegador que sólo llama al servidor de PuntoCero."""

from __future__ import annotations

import re
from base64 import urlsafe_b64encode
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from hashlib import sha256
from hmac import digest
from secrets import token_urlsafe
from urllib.parse import urlencode, urlsplit

import httpx
from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, Field, SecretStr, ValidationError, field_validator

from ratelimit import RateLimiter


AUTH_CACHE = {"Cache-Control": "no-store, private"}
SESSION_COOKIE_AGE = 30 * 24 * 60 * 60
RECOVERY_COOKIE_AGE = 10 * 60
INVALID_SESSION_STATUS = {400, 401, 403, 404}
TOKEN_PATTERN = r"^[A-Za-z0-9_.-]+$"
RECOVERY_REQUEST_PATTERN = r"[A-Za-z0-9_-]{43}"


def normalize_origin(value: str) -> str:
    parts = urlsplit(value.strip())
    if (
        not parts.hostname or parts.username is not None or parts.password is not None
        or parts.path not in {"", "/"} or parts.query or parts.fragment
        or (parts.scheme != "https" and not (
            parts.scheme == "http" and parts.hostname in {"127.0.0.1", "localhost", "::1"}
        ))
    ):
        raise ValueError("El origen de Auth debe usar HTTPS, excepto en localhost.")
    return str(httpx.URL(value.strip())).rstrip("/")


@dataclass(frozen=True)
class AuthSettings:
    supabase_url: str
    supabase_publishable_key: str = field(repr=False)
    public_base_url: str
    recovery_secret: str = field(default="", repr=False)
    # Vacío acepta cualquier correo. Muchos comercios usan Hotmail, Outlook o Yahoo, no sólo Gmail.
    allowed_email_domains: tuple[str, ...] = ()


class AuthUser(BaseModel):
    id: str = Field(min_length=1, max_length=128)
    email: str = Field(min_length=1, max_length=254)
    name: str = Field(min_length=1, max_length=60)


def pkce_challenge(verifier: str) -> str:
    return urlsafe_b64encode(sha256(verifier.encode("ascii")).digest()).decode("ascii").rstrip("=")


class EmailInput(BaseModel):
    email: str = Field(pattern=r"^[^\s@]+@[^\s@]+\.[^\s@]+$", max_length=254)

    @field_validator("email", mode="before")
    @classmethod
    def normalize_email(cls, value):
        return value.strip().lower() if isinstance(value, str) else value


class LoginInput(EmailInput):
    password: SecretStr = Field(min_length=1, max_length=512)


class ResetInput(BaseModel):
    password: SecretStr = Field(min_length=8, max_length=72)


class SignupInput(LoginInput):
    name: str = Field(min_length=2, max_length=60)
    password: SecretStr = Field(min_length=8, max_length=72)

    @field_validator("name", mode="before")
    @classmethod
    def normalize_name(cls, value):
        return value.strip() if isinstance(value, str) else value


class SessionTokens(BaseModel):
    access_token: str = Field(pattern=TOKEN_PATTERN, max_length=3800)
    refresh_token: str = Field(pattern=TOKEN_PATTERN, max_length=512)
    expires_in: int = Field(gt=0, default=3600)


class AuthRoute(APIRoute):
    def get_route_handler(self):
        handle = super().get_route_handler()

        async def auth_response(request: Request) -> Response:
            try:
                content_type = request.headers.get("content-type", "").partition(";")[0].strip().lower()
                if request.method == "POST" and content_type != "application/json":
                    raise HTTPException(415, "Envía los datos como application/json.")
                response = await handle(request)
            except RequestValidationError:
                # FastAPI's default validation response echoes input, including passwords.
                response = JSONResponse({"detail": "Revisa los datos del formulario."}, status_code=422)
            except HTTPException as error:
                response = JSONResponse({"detail": error.detail}, status_code=error.status_code, headers=error.headers)
            response.headers.update(AUTH_CACHE)
            return response

        return auth_response


class BrowserAuth:
    def __init__(self, settings: AuthSettings, *, transport: httpx.AsyncBaseTransport | None = None):
        self.supabase_url = normalize_origin(settings.supabase_url)
        self.public_base_url = normalize_origin(settings.public_base_url)
        self.recovery_secret = settings.recovery_secret.encode("utf-8")
        if self.recovery_secret and len(self.recovery_secret) < 32:
            raise ValueError("AUTH_RECOVERY_SECRET debe tener al menos 32 bytes.")
        key = settings.supabase_publishable_key.strip()
        if not key or key.startswith("sb_secret_"):
            raise ValueError("Configura una clave publicable de Supabase para Auth.")

        self.allowed_email_domains = frozenset(domain.strip().lower() for domain in settings.allowed_email_domains if domain.strip())
        # Frenan la fuerza bruta contra una cuenta y los registros repetidos hacia un mismo correo.
        self.login_limiter = RateLimiter(limit=10, window_seconds=15 * 60)
        self.signup_limiter = RateLimiter(limit=3, window_seconds=60 * 60)
        self.secure = self.public_base_url.startswith("https://")
        prefix = "__Host-" if self.secure else ""
        self.access_cookie = f"{prefix}puntocero_access"
        self.refresh_cookie = f"{prefix}puntocero_refresh"
        self.verifier_cookie = f"{prefix}puntocero_pkce"
        self.recovery_cookie = f"{prefix}puntocero_recovery"

        @asynccontextmanager
        async def lifespan(_app):
            async with httpx.AsyncClient(
                base_url=f"{self.supabase_url}/auth/v1/",
                headers={"apikey": key},
                timeout=httpx.Timeout(6.0, connect=3.0),
                transport=transport,
            ) as client:
                self.client = client
                yield

        self.router = APIRouter(lifespan=lifespan, route_class=AuthRoute)
        self.router.add_api_route("/api/auth/signup", self.signup, methods=["POST"], status_code=201)
        self.router.add_api_route("/api/auth/login", self.login, methods=["POST"])
        self.router.add_api_route("/api/auth/google", self.google, methods=["POST"])
        self.router.add_api_route("/api/auth/recover", self.recover, methods=["POST"])
        self.router.add_api_route("/api/auth/reset", self.reset_password, methods=["POST"])
        self.router.add_api_route("/api/auth/session", self.session, methods=["GET"])
        self.router.add_api_route("/api/auth/logout", self.logout, methods=["POST"])
        self.router.add_api_route("/auth/confirm", self.confirm, methods=["GET"], response_class=RedirectResponse)

    def check_post(self, request: Request) -> None:
        origin = request.headers.get("origin")
        if (origin is not None and origin != self.public_base_url) or request.headers.get("sec-fetch-site") == "cross-site":
            raise HTTPException(403, "El origen de la solicitud no coincide con PuntoCero.")

    def set_cookie(self, response: Response, name: str, value: str, max_age: int) -> None:
        response.set_cookie(name, value, max_age=max_age, httponly=True, secure=self.secure, samesite="lax")

    def delete_cookie(self, response: Response, name: str) -> None:
        response.delete_cookie(name, httponly=True, secure=self.secure, samesite="lax")

    @staticmethod
    def read_token(request: Request, name: str, max_length: int) -> str | None:
        value = request.cookies.get(name)
        return value if value and len(value) <= max_length and re.fullmatch(TOKEN_PATTERN, value) else None

    def set_session(self, response: Response, tokens: SessionTokens) -> None:
        self.set_cookie(response, self.access_cookie, tokens.access_token, min(tokens.expires_in, 24 * 60 * 60))
        self.set_cookie(response, self.refresh_cookie, tokens.refresh_token, SESSION_COOKIE_AGE)

    def clear_session(self, response: Response) -> None:
        self.delete_cookie(response, self.access_cookie)
        self.delete_cookie(response, self.refresh_cookie)

    async def call(self, method: str, path: str, *, access_token: str | None = None, **kwargs) -> httpx.Response:
        headers = {"Authorization": f"Bearer {access_token}"} if access_token else None
        try:
            response = await self.client.request(method, path, headers=headers, **kwargs)
        except httpx.RequestError:
            raise HTTPException(503, "Supabase no está disponible. Intenta de nuevo en un momento.") from None
        if response.status_code >= 500:
            raise HTTPException(503, "Supabase no está disponible. Intenta de nuevo en un momento.")
        if response.status_code == 429:
            raise HTTPException(429, "Demasiados intentos. Espera un momento y vuelve a intentar.")
        return response

    @staticmethod
    def parse_object(response: httpx.Response) -> dict:
        try:
            payload = response.json()
            if isinstance(payload, dict):
                return payload
        except ValueError:
            pass
        raise HTTPException(502, "Supabase devolvió una respuesta inesperada.")

    @staticmethod
    def error_code(response: httpx.Response) -> str | None:
        header = response.headers.get("x-sb-error-code")
        if header:
            return header
        try:
            body = response.json()
            if isinstance(body, dict):
                code = body.get("error_code", body.get("code"))
                return code if isinstance(code, str) else None
        except ValueError:
            pass
        return None

    @staticmethod
    def tokens(payload: dict) -> SessionTokens:
        try:
            return SessionTokens.model_validate(payload)
        except ValidationError:
            raise HTTPException(502, "Supabase devolvió una sesión incompleta.") from None

    async def verified_user(self, access_token: str) -> AuthUser | None:
        response = await self.call("GET", "user", access_token=access_token)
        if response.status_code in INVALID_SESSION_STATUS:
            return None
        if not response.is_success:
            raise HTTPException(502, "No se pudo verificar la sesión con Supabase.")

        data = self.parse_object(response)
        metadata = data.get("user_metadata")
        name = metadata.get("name") if isinstance(metadata, dict) else None
        name = name.strip()[:60] if isinstance(name, str) else ""
        try:
            return AuthUser(id=data.get("id"), email=data.get("email"), name=name or "Comercio")
        except ValidationError:
            raise HTTPException(502, "Supabase devolvió un perfil incompleto.") from None

    async def refresh(self, refresh_token: str) -> SessionTokens | None:
        response = await self.call("POST", "token", params={"grant_type": "refresh_token"}, json={"refresh_token": refresh_token})
        if response.status_code in INVALID_SESSION_STATUS:
            return None
        if not response.is_success:
            raise HTTPException(502, "No se pudo renovar la sesión con Supabase.")
        return self.tokens(self.parse_object(response))

    async def user_from_cookies(self, request: Request, response: Response) -> AuthUser | None:
        access_token = self.read_token(request, self.access_cookie, 3800)
        refresh_token = self.read_token(request, self.refresh_cookie, 512)
        if access_token:
            user = await self.verified_user(access_token)
            if user:
                return user
        if refresh_token:
            tokens = await self.refresh(refresh_token)
            if tokens:
                user = await self.verified_user(tokens.access_token)
                if user:
                    self.set_session(response, tokens)
                    return user
        if self.access_cookie in request.cookies or self.refresh_cookie in request.cookies:
            self.clear_session(response)
        return None

    async def require_user(self, request: Request, response: Response) -> AuthUser:
        user = await self.user_from_cookies(request, response)
        if user is None:
            raise HTTPException(401, "Inicia sesión para continuar.")
        return user

    async def establish_session(self, payload: dict, response: Response) -> AuthUser:
        tokens = self.tokens(payload)
        user = await self.verified_user(tokens.access_token)
        if user is None:
            raise HTTPException(502, "Supabase no pudo verificar la nueva sesión.")
        self.set_session(response, tokens)
        return user

    async def signup(self, payload: SignupInput, request: Request, response: Response):
        self.check_post(request)
        if self.allowed_email_domains and payload.email.rsplit("@", 1)[1] not in self.allowed_email_domains:
            raise HTTPException(400, "Ese dominio de correo no está habilitado para registrar negocios.")
        if not self.signup_limiter.allow(payload.email):
            raise HTTPException(429, "Ya pediste varios registros para este correo. Revisa tu bandeja o espera una hora.")
        password = payload.password.get_secret_value()
        if len(password.encode("utf-8")) > 72:
            raise HTTPException(400, "Usa una contraseña más corta.")

        verifier = token_urlsafe(48)
        upstream = await self.call(
            "POST", "signup", params={"redirect_to": f"{self.public_base_url}/auth/confirm"},
            json={"email": payload.email, "password": password, "data": {"name": payload.name},
                  "code_challenge": pkce_challenge(verifier), "code_challenge_method": "s256"},
        )
        if not upstream.is_success:
            code = self.error_code(upstream)
            if code in {"user_already_exists", "email_exists"}:
                return {"user": None, "confirmation_required": True}
            if code == "email_address_not_authorized":
                raise HTTPException(400, "El correo de confirmación de Supabase está limitado a miembros del equipo.")
            if code == "weak_password":
                raise HTTPException(400, "Elige una contraseña más segura.")
            if code == "signup_disabled":
                raise HTTPException(403, "El registro está deshabilitado por el momento.")
            raise HTTPException(400, "No se pudo crear la cuenta. Revisa tu correo y contraseña.")

        data = self.parse_object(upstream)
        if data.get("access_token"):
            user = await self.establish_session(data, response)
            self.delete_cookie(response, self.verifier_cookie)
            return {"user": user, "confirmation_required": False}

        self.set_cookie(response, self.verifier_cookie, verifier, 60 * 60)
        return {"user": None, "confirmation_required": True}

    async def login(self, payload: LoginInput, request: Request, response: Response):
        self.check_post(request)
        if not self.login_limiter.allow(payload.email):
            raise HTTPException(429, "Demasiados intentos para este correo. Espera 15 minutos y vuelve a intentar.")
        upstream = await self.call(
            "POST", "token", params={"grant_type": "password"},
            json={"email": payload.email, "password": payload.password.get_secret_value()},
        )
        if not upstream.is_success:
            if self.error_code(upstream) == "email_not_confirmed":
                raise HTTPException(403, "Confirma tu correo antes de iniciar sesión.")
            raise HTTPException(401, "El correo o la contraseña son incorrectos.")
        return {"user": await self.establish_session(self.parse_object(upstream), response)}

    async def google(self, request: Request, response: Response):
        self.check_post(request)
        upstream = await self.call("GET", "settings")
        if not upstream.is_success:
            raise HTTPException(502, "No se pudo consultar el acceso con Google.")
        providers = self.parse_object(upstream).get("external")
        if not isinstance(providers, dict) or providers.get("google") is not True:
            raise HTTPException(409, "El acceso con Google aún no está habilitado.")
        verifier = token_urlsafe(48)
        self.set_cookie(response, self.verifier_cookie, f"google.{verifier}", 15 * 60)
        query = urlencode({
            "provider": "google",
            "redirect_to": f"{self.public_base_url}/auth/confirm",
            "code_challenge": pkce_challenge(verifier),
            "code_challenge_method": "s256",
            "prompt": "select_account",
        })
        return {"url": f"{self.supabase_url}/auth/v1/authorize?{query}"}

    def recovery_verifier(self, recovery_request: str) -> str:
        # The email carries only the request ID. Supabase still requires its one-time code.
        return digest(self.recovery_secret, f"puntocero:recovery:{recovery_request}".encode("ascii"), "sha256").hex()

    async def recover(self, payload: EmailInput, request: Request, response: Response):
        self.check_post(request)
        if not self.recovery_secret:
            raise HTTPException(503, "La recuperación de contraseña aún no está disponible.")
        recovery_request = token_urlsafe(32)
        verifier = self.recovery_verifier(recovery_request)
        callback = f"{self.public_base_url}/auth/confirm?recovery_request={recovery_request}"
        upstream = await self.call(
            "POST", "recover", params={"redirect_to": callback},
            json={"email": payload.email, "code_challenge": pkce_challenge(verifier), "code_challenge_method": "s256"},
        )
        if not upstream.is_success and self.error_code(upstream) != "user_not_found":
            raise HTTPException(502, "No se pudo solicitar el correo de recuperación.")
        self.delete_cookie(response, self.recovery_cookie)
        return {"ok": True}

    async def reset_password(self, payload: ResetInput, request: Request, response: Response):
        self.check_post(request)
        token = self.read_token(request, self.recovery_cookie, 3800)
        if not token:
            raise HTTPException(401, "Solicita un nuevo enlace de recuperación.")
        password = payload.password.get_secret_value()
        if len(password.encode("utf-8")) > 72:
            raise HTTPException(400, "Usa una contraseña más corta.")
        upstream = await self.call("PUT", "user", access_token=token, json={"password": password})
        if not upstream.is_success:
            if upstream.status_code in {401, 403}:
                raise HTTPException(401, "Solicita un nuevo enlace de recuperación.")
            if self.error_code(upstream) in {"weak_password", "same_password"}:
                raise HTTPException(400, "Elige una contraseña distinta y más segura.")
            raise HTTPException(502, "No se pudo guardar la nueva contraseña.")
        self.delete_cookie(response, self.recovery_cookie)
        return {"ok": True}

    async def session(self, request: Request, response: Response):
        return {"user": await self.user_from_cookies(request, response)}

    async def revoke(self, access_token: str) -> bool:
        response = await self.call("POST", "logout", params={"scope": "local"}, access_token=access_token)
        if response.status_code in INVALID_SESSION_STATUS:
            return False
        if not response.is_success:
            raise HTTPException(502, "No se pudo cerrar la sesión. Intenta de nuevo.")
        return True

    async def logout(self, request: Request, response: Response, _payload: dict):
        self.check_post(request)
        access_token = self.read_token(request, self.access_cookie, 3800)
        refresh_token = self.read_token(request, self.refresh_cookie, 512)
        revoked = await self.revoke(access_token) if access_token else False
        if not revoked and refresh_token:
            tokens = await self.refresh(refresh_token)
            if tokens:
                await self.revoke(tokens.access_token)
        self.clear_session(response)
        self.delete_cookie(response, self.verifier_cookie)
        self.delete_cookie(response, self.recovery_cookie)
        return {"user": None}

    async def confirm(self, request: Request, code: str | None = None, recovery_request: str | None = None):
        value = self.read_token(request, self.verifier_cookie, 128) or ""
        flow, separator, verifier = value.partition(".")
        if not separator:
            flow, verifier = "signup", value
        if recovery_request is not None:
            flow = "recovery"
            verifier = (self.recovery_verifier(recovery_request)
                        if self.recovery_secret and re.fullmatch(RECOVERY_REQUEST_PATTERN, recovery_request) else "")
        failures = {"signup": "/?confirmation=error", "google": "/?google=error", "recovery": "/?recovery=error"}
        redirect = RedirectResponse(failures.get(flow, failures["signup"]), status_code=303,
                                    headers={"Referrer-Policy": "no-referrer"})
        if not code or len(code) > 128 or not verifier:
            return redirect
        if recovery_request is None:
            self.delete_cookie(redirect, self.verifier_cookie)

        try:
            upstream = await self.call(
                "POST", "token", params={"grant_type": "pkce"},
                json={"auth_code": code, "code_verifier": verifier},
            )
            if not upstream.is_success:
                return redirect
            payload = self.parse_object(upstream)
            if flow == "recovery":
                tokens = self.tokens(payload)
                self.clear_session(redirect)
                self.set_cookie(redirect, self.recovery_cookie, tokens.access_token,
                                min(tokens.expires_in, RECOVERY_COOKIE_AGE))
                redirect.headers["Location"] = "/?recovery=1"
            else:
                await self.establish_session(payload, redirect)
                redirect.headers["Location"] = "/?google=1" if flow == "google" else "/?confirmed=1"
        except HTTPException:
            return redirect
        return redirect
