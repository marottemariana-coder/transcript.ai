"""Monta o servidor MCP (Streamable HTTP) e suas 3 ferramentas.

main.py importa `mcp` (para montar em /mcp) e `auth_routes` (para registrar
/authorize, /token, /register, /.well-known/oauth-authorization-server).
"""
from pydantic import AnyHttpUrl

from mcp.server.auth.routes import create_auth_routes
from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions
from mcp.server.mcpserver import MCPServer

from ..core.config import settings
from .provider import JWTTokenVerifier, TranscriptOAuthProvider
from .tools import analisar_video, baixar_video, transcrever_video

_issuer_url = AnyHttpUrl(settings.PUBLIC_BASE_URL)
_resource_url = AnyHttpUrl(f"{settings.PUBLIC_BASE_URL}/mcp")

mcp = MCPServer(
    "transcript.ai",
    instructions="Baixa, analisa e transcreve videos de YouTube, Instagram, TikTok e Pinterest.",
    token_verifier=JWTTokenVerifier(),
    auth=AuthSettings(
        issuer_url=_issuer_url,
        resource_server_url=_resource_url,
        required_scopes=["user"],
        validate_token_resource=False,
    ),
)

mcp.tool()(baixar_video)
mcp.tool()(analisar_video)
mcp.tool()(transcrever_video)

auth_routes = create_auth_routes(
    provider=TranscriptOAuthProvider(),
    issuer_url=_issuer_url,
    client_registration_options=ClientRegistrationOptions(
        enabled=True,
        valid_scopes=["user"],
        default_scopes=["user"],
    ),
)
