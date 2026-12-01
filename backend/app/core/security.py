import datetime as dt
import jwt
from passlib.context import CryptContext
from .config import settings

pwd = CryptContext(schemes=["bcrypt"], deprecated="auto")

def hash_password(p: str) -> str: return pwd.hash(p)
def verify_password(p: str, h: str) -> bool: return pwd.verify(p, h)

def create_token(user_id: int) -> str:
    payload = {"sub": str(user_id), "exp": dt.datetime.utcnow() + dt.timedelta(days=30)}
    return jwt.encode(payload, settings.SECRET_KEY, algorithm="HS256")

def decode_token(token: str) -> int | None:
    try:
        return int(jwt.decode(token, settings.SECRET_KEY, algorithms=["HS256"])["sub"])
    except Exception:
        return None


# Token de envio usado pelo link que o MCP entrega ao Claude. Tem "aud" proprio:
# decode_token() acima nao passa audience, entao o PyJWT REJEITA esse token ali
# (InvalidAudienceError) — ele so serve para a pagina /enviar, nunca como login.
UPLOAD_AUDIENCE = "envio-mcp"


def create_upload_token(user_id: int, idioma: str | None = None, minutes: int = 60) -> str:
    payload = {"sub": str(user_id), "aud": UPLOAD_AUDIENCE, "idioma": idioma or None,
               "exp": dt.datetime.utcnow() + dt.timedelta(minutes=minutes)}
    return jwt.encode(payload, settings.SECRET_KEY, algorithm="HS256")


def decode_upload_token(token: str) -> dict | None:
    try:
        data = jwt.decode(token, settings.SECRET_KEY, algorithms=["HS256"], audience=UPLOAD_AUDIENCE)
        return {"user_id": int(data["sub"]), "idioma": data.get("idioma")}
    except Exception:
        return None
