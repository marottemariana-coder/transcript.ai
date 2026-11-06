"""Authorization Server OAuth para o conector MCP do Claude.ai.

Reusa a tabela users e core/security.py (hash/verify/create_token/decode_token)
do app principal: o login do conector e exatamente o login do site. O access
token emitido e o mesmo JWT de 30 dias usado pelo site (sem refresh token —
simplificacao deliberada, ver plano). A verificacao PKCE (S256) e feita pelo
proprio SDK (mcp.server.auth.handlers.token) comparando code_verifier contra
o code_challenge devolvido por load_authorization_code; aqui so persistimos.
"""
import datetime as dt
import secrets

from fastapi import APIRouter, Form
from fastapi.responses import HTMLResponse, RedirectResponse

from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    OAuthAuthorizationServerProvider,
    RefreshToken,
    TokenError,
    TokenVerifier,
    construct_redirect_uri,
)
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken

from ..core.security import create_token, decode_token, verify_password
from ..db import SessionLocal
from ..models import OAuthAuthRequest, OAuthClient, User

AUTH_REQUEST_TTL = dt.timedelta(minutes=10)
ACCESS_TOKEN_TTL_SECONDS = 30 * 24 * 3600  # igual ao JWT de create_token


class JWTTokenVerifier(TokenVerifier):
    async def verify_token(self, token: str) -> AccessToken | None:
        user_id = decode_token(token)
        if user_id is None:
            return None
        db = SessionLocal()
        try:
            user = db.get(User, user_id)
        finally:
            db.close()
        if not user:
            return None
        return AccessToken(token=token, client_id="", scopes=["user"], subject=str(user.id))


def _client_to_info(c: OAuthClient) -> OAuthClientInformationFull:
    return OAuthClientInformationFull(
        client_id=c.client_id,
        client_secret=c.client_secret,
        redirect_uris=c.redirect_uris or None,
        token_endpoint_auth_method=c.token_endpoint_auth_method,
        grant_types=c.grant_types or ["authorization_code"],
        response_types=c.response_types or ["code"],
        scope=c.scope,
        client_id_issued_at=c.client_id_issued_at,
        client_secret_expires_at=c.client_secret_expires_at,
    )


class TranscriptOAuthProvider(OAuthAuthorizationServerProvider[AuthorizationCode, RefreshToken, AccessToken]):
    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        db = SessionLocal()
        try:
            c = db.get(OAuthClient, client_id)
        finally:
            db.close()
        return _client_to_info(c) if c else None

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        db = SessionLocal()
        try:
            db.add(OAuthClient(
                client_id=client_info.client_id,
                client_secret=client_info.client_secret,
                redirect_uris=[str(u) for u in (client_info.redirect_uris or [])],
                token_endpoint_auth_method=client_info.token_endpoint_auth_method,
                grant_types=list(client_info.grant_types),
                response_types=list(client_info.response_types),
                scope=client_info.scope,
                client_id_issued_at=client_info.client_id_issued_at,
                client_secret_expires_at=client_info.client_secret_expires_at,
            ))
            db.commit()
        finally:
            db.close()

    async def authorize(self, client: OAuthClientInformationFull, params: AuthorizationParams) -> str:
        req_id = secrets.token_urlsafe(32)
        db = SessionLocal()
        try:
            db.add(OAuthAuthRequest(
                id=req_id,
                client_id=client.client_id,
                redirect_uri=str(params.redirect_uri),
                scope=" ".join(params.scopes) if params.scopes else None,
                state=params.state,
                code_challenge=params.code_challenge,
                resource=params.resource,
                expires_at=dt.datetime.utcnow() + AUTH_REQUEST_TTL,
                authorized=False,
            ))
            db.commit()
        finally:
            db.close()
        return f"/oauth/login?req={req_id}"

    async def load_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: str
    ) -> AuthorizationCode | None:
        db = SessionLocal()
        try:
            r = db.get(OAuthAuthRequest, authorization_code)
            if not r or not r.authorized or r.client_id != client.client_id:
                return None
            if r.expires_at < dt.datetime.utcnow():
                return None
            return AuthorizationCode(
                code=r.id,
                scopes=(r.scope or "").split(),
                expires_at=r.expires_at.timestamp(),
                client_id=r.client_id,
                code_challenge=r.code_challenge,
                redirect_uri=r.redirect_uri,
                redirect_uri_provided_explicitly=True,
                resource=r.resource,
                subject=str(r.user_id),
            )
        finally:
            db.close()

    async def exchange_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: AuthorizationCode
    ) -> OAuthToken:
        db = SessionLocal()
        try:
            r = db.get(OAuthAuthRequest, authorization_code.code)
            if r:  # uso unico
                db.delete(r)
                db.commit()
        finally:
            db.close()
        if not authorization_code.subject:
            raise TokenError(error="invalid_grant", error_description="Sessao expirada, refaca o login.")
        token = create_token(int(authorization_code.subject))
        return OAuthToken(
            access_token=token,
            token_type="Bearer",
            expires_in=ACCESS_TOKEN_TTL_SECONDS,
            scope=" ".join(authorization_code.scopes),
        )

    async def load_refresh_token(self, client: OAuthClientInformationFull, refresh_token: str) -> RefreshToken | None:
        return None  # nao suportado (ver plano)

    async def exchange_refresh_token(
        self,
        client: OAuthClientInformationFull,
        refresh_token: RefreshToken,
        scopes: list[str],
    ) -> OAuthToken:
        raise TokenError(error="unsupported_grant_type", error_description="Refresh token nao suportado.")

    async def load_access_token(self, token: str) -> AccessToken | None:
        return await JWTTokenVerifier().verify_token(token)

    async def revoke_token(self, token) -> None:
        pass  # JWT stateless: sem blocklist, nao ha revogacao server-side (ver plano)


router = APIRouter(tags=["oauth"])

_LOGIN_PAGE = """<!doctype html>
<html lang="pt-BR"><head><meta charset="utf-8">
<title>Conectar transcript.ai</title>
<style>
body {{ font-family: -apple-system, sans-serif; background:#f3f1ec; color:#111; display:flex;
       align-items:center; justify-content:center; min-height:100vh; margin:0; }}
form {{ background:#fff; padding:2rem; border-radius:12px; width:320px; box-shadow:0 2px 12px rgba(0,0,0,.08); }}
h1 {{ font-size:1.1rem; margin:0 0 1.2rem; }}
input {{ width:100%; padding:.6rem; margin-bottom:.8rem; border:1px solid #ddd; border-radius:6px;
        box-sizing:border-box; font-size:.95rem; }}
button {{ width:100%; padding:.7rem; background:#111; color:#fff; border:0; border-radius:999px;
         font-weight:600; cursor:pointer; }}
.err {{ color:#c0392b; font-size:.85rem; margin:0 0 1rem; }}
</style></head>
<body>
<form method="post" action="/oauth/login">
  <h1>Conectar transcript.ai ao Claude</h1>
  {error_html}
  <input type="hidden" name="req" value="{req}">
  <input type="email" name="email" placeholder="e-mail" required autofocus>
  <input type="password" name="password" placeholder="senha" required>
  <button type="submit">Entrar e autorizar</button>
</form>
</body></html>"""

_EXPIRED_PAGE = "<p>Link de autorizacao expirado. Volte ao Claude.ai e tente novamente.</p>"


def _render(req: str, error: str | None = None) -> HTMLResponse:
    error_html = f'<p class="err">{error}</p>' if error else ""
    return HTMLResponse(_LOGIN_PAGE.format(req=req, error_html=error_html))


@router.get("/oauth/login")
async def oauth_login_form(req: str):
    db = SessionLocal()
    try:
        pending = db.get(OAuthAuthRequest, req)
    finally:
        db.close()
    if not pending or pending.expires_at < dt.datetime.utcnow():
        return HTMLResponse(_EXPIRED_PAGE, status_code=400)
    return _render(req)


@router.post("/oauth/login")
async def oauth_login_submit(req: str = Form(...), email: str = Form(...), password: str = Form(...)):
    db = SessionLocal()
    try:
        pending = db.get(OAuthAuthRequest, req)
        if not pending or pending.expires_at < dt.datetime.utcnow():
            return HTMLResponse(_EXPIRED_PAGE, status_code=400)
        user = db.query(User).filter_by(email=email).first()
        if not user or not verify_password(password, user.password_hash):
            return _render(req, error="E-mail ou senha incorretos.")
        pending.authorized = True
        pending.user_id = user.id
        db.commit()
        redirect_uri = construct_redirect_uri(pending.redirect_uri, code=pending.id, state=pending.state)
    finally:
        db.close()
    return RedirectResponse(redirect_uri, status_code=302)
