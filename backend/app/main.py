from contextlib import asynccontextmanager
from urllib.parse import urlparse
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from mcp.server.transport_security import TransportSecuritySettings
from .core.config import settings
from .db import Base, engine
from .api import auth, jobs, transcripts, analyze, envio
from .mcp.provider import router as oauth_login_router
from .mcp.server import auth_routes, mcp


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(engine)  # em producao, migrar para Alembic
    # O MCPServer precisa rodar o proprio session_manager dentro do lifespan do
    # ASGI (senao toda chamada a /mcp quebra com "Task group is not initialized").
    async with mcp.session_manager.run():
        yield


app = FastAPI(title="transcript.ai", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

app.include_router(auth.router)
app.include_router(jobs.router)
app.include_router(transcripts.router)
app.include_router(analyze.router)
app.include_router(envio.router)
app.include_router(oauth_login_router)


@app.get("/health")
def health():
    return {"ok": True}


# Rotas do Authorization Server OAuth (/authorize, /token, /register,
# /.well-known/oauth-authorization-server) precisam de paths absolutos e por
# isso sao adicionadas direto no router, antes do mount abaixo. O mount do MCP
# ("/") casa com qualquer path, entao tem que ser o ULTIMO registrado de todos
# — senao ele intercepta as rotas acima antes delas serem checadas. Ver plano.
app.router.routes.extend(auth_routes)

# Sem isso, a protecao anti-DNS-rebinding do SDK so libera o Host
# 127.0.0.1/localhost por padrao e devolve 421 pra qualquer outro dominio
# (inclusive o dominio publico real em producao).
_public_host = urlparse(settings.PUBLIC_BASE_URL).netloc
_transport_security = TransportSecuritySettings(
    enable_dns_rebinding_protection=True,
    allowed_hosts=[_public_host, "127.0.0.1:*", "localhost:*"],
    allowed_origins=[settings.PUBLIC_BASE_URL, "http://127.0.0.1:*", "http://localhost:*"],
)
app.mount("/", mcp.streamable_http_app(transport_security=_transport_security))
