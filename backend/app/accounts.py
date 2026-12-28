import asyncio
import hmac
import secrets
import time
import logging

from authlib.integrations.starlette_client import OAuth
from authlib.integrations.httpx_client import AsyncOAuth2Client
from authlib.integrations.base_client.errors import OAuthError
from fastapi import HTTPException, Request
from sqlalchemy import delete, select, update
from starlette.middleware.sessions import SessionMiddleware
from starlette.responses import RedirectResponse
import httpx

from .db import sessions, users
from .models import TEST_OWNER_ID
from .secrets import Vault, digest

COOKIE = "symbiot_session"


class Accounts:
    def __init__(self, settings, store):
        self.settings, self.store = settings, store
        self.vault = Vault(settings.encryption_key.get_secret_value())
        self.oauth = OAuth()
        self.locks = {}
        self.identity_lock = asyncio.Lock()
        if settings.oidc_metadata_url:
            self.oauth.register("identity", client_id=settings.oidc_client_id,
                client_secret=settings.oidc_client_secret.get_secret_value(),
                server_metadata_url=settings.oidc_metadata_url,
                client_kwargs={"scope": "openid profile email offline_access", "code_challenge_method": "S256", "token_endpoint_auth_method": "client_secret_post", "timeout": 10})

    @property
    def configured(self):
        return bool(self.settings.oidc_metadata_url and self.settings.oidc_client_id and self.settings.oidc_client_secret.get_secret_value() and self.settings.oidc_issuer and self.vault.fernet and len(self.settings.session_secret.get_secret_value()) >= 32)

    def install(self, app):
        app.add_middleware(SessionMiddleware, secret_key=self.settings.session_secret.get_secret_value() or secrets.token_urlsafe(48),
            session_cookie="symbiot_oauth", max_age=600, same_site="lax", https_only=self.settings.https_only or self.settings.environment == "production")

        @app.get("/auth/login")
        async def login(request: Request, signup: bool = False):
            if not self.configured:
                raise HTTPException(503, "Sign-in is not configured by the platform operator yet")
            request.session.clear()
            options = {"audience": self.settings.oidc_audience} if self.settings.oidc_audience else {}
            if signup:
                options["screen_hint"] = "signup"
            return await self.oauth.identity.authorize_redirect(request,
                self.settings.public_api_url.rstrip("/") + "/auth/callback", **options)

        @app.get("/auth/callback")
        async def callback(request: Request):
            if not self.configured:
                raise HTTPException(503, "Sign-in is not configured")
            try:
                token = await self.oauth.identity.authorize_access_token(request)
                identity = token.get("userinfo", {})
                if identity.get("iss") != self.settings.oidc_issuer or not identity.get("sub"):
                    raise ValueError("Invalid identity")
                async with self.identity_lock:
                    owner = await self.store.identity(identity["iss"], identity["sub"], identity.get("name", "Maker"), identity.get("email"))
                old = request.cookies.get(COOKIE)
                if old:
                    await self.store.execute(delete(sessions).where(sessions.c.id == digest(old)))
                raw = await self.store.new_session(owner, self.vault.seal(dict(token)), self.settings.session_lifetime)
            except Exception:
                logging.getLogger(__name__).warning("Sign-in callback failed; check provider configuration and database availability")
                request.session.clear()
                return RedirectResponse(self.settings.frontend_url + "/?login=failed#workspace", status_code=303)
            request.session.clear()
            response = RedirectResponse(self.settings.frontend_url + "/#workspace", status_code=303)
            response.set_cookie(COOKIE, raw, httponly=True, secure=self.settings.https_only or self.settings.environment == "production", samesite="lax", max_age=self.settings.session_lifetime, path="/")
            response.headers["Cache-Control"] = "no-store"
            return response

    async def authenticate(self, raw: str):
        if self.settings.open_test_mode:
            return {"id": "open-test", "owner": TEST_OWNER_ID, "csrf": ""}
        row = await self.store.session(raw)
        if not row:
            raise HTTPException(401, "Please sign in")
        token = self.vault.open(row["token_cipher"])
        if token.get("expires_at", 0) <= time.time() + 30:
            lock = self.locks.setdefault(row["id"], asyncio.Lock())
            async with lock:
                row = await self.store.session(raw)
                if not row:
                    raise HTTPException(401, "Please sign in")
                token = self.vault.open(row["token_cipher"])
                if token.get("expires_at", 0) <= time.time() + 30:
                    if not token.get("refresh_token") or not self.configured:
                        await self.store.execute(delete(sessions).where(sessions.c.id == row["id"]))
                        raise HTTPException(401, "Session expired; please sign in again")
                    try:
                        metadata = await self.oauth.identity.load_server_metadata()
                        async with AsyncOAuth2Client(self.settings.oidc_client_id, self.settings.oidc_client_secret.get_secret_value(), token_endpoint_auth_method="client_secret_post", timeout=10) as client:
                            refreshed = await client.refresh_token(metadata["token_endpoint"], refresh_token=token["refresh_token"])
                        token = {**token, **refreshed}
                        if token.get("expires_at", 0) <= time.time():
                            raise ValueError("Refresh did not extend validity")
                        await self.store.execute(update(sessions).where(sessions.c.id == row["id"]).values(token_cipher=self.vault.seal(token)))
                    except Exception:
                        await self.store.execute(delete(sessions).where(sessions.c.id == row["id"]))
                        raise HTTPException(401, "Please sign in again") from None
        return row

    async def current(self, request: Request):
        if self.settings.open_test_mode:
            if request.method not in {"GET", "HEAD", "OPTIONS"}:
                origin = request.headers.get("origin")
                if origin and origin not in self.settings.allowed_origins:
                    raise HTTPException(403, "Request verification failed; refresh the page")
            return {"id": "open-test", "owner": TEST_OWNER_ID, "csrf": ""}
        row = await self.authenticate(request.cookies.get(COOKIE, ""))
        if request.method not in {"GET", "HEAD", "OPTIONS"}:
            if request.headers.get("origin") not in self.settings.allowed_origins or not hmac.compare_digest(request.headers.get("x-csrf-token", "").encode(), row["csrf"].encode()):
                raise HTTPException(403, "Request verification failed; refresh the page")
        return row

    async def profile(self, row):
        if self.settings.open_test_mode:
            return {"user": {"id": TEST_OWNER_ID, "name": "Open Test Workspace", "email": None}, "csrf": ""}
        user = await self.store.one(select(users).where(users.c.id == row["owner"]))
        if not user:
            raise HTTPException(401, "Please sign in again")
        return {"user": {"id": user["id"], "name": user["name"], "email": user["email"]}, "csrf": row["csrf"]}

    async def logout(self, raw):
        await self.store.execute(delete(sessions).where(sessions.c.id == digest(raw)))
