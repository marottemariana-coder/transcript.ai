"""Cache de download por URL (Seção extra, pedido via conector MCP).

Evita baixar o mesmo link mais de uma vez quando o usuário pede download,
transcrição e análise do mesmo vídeo em sequência (cada ferramenta MCP cria
seu próprio Job). TTL curto: só precisa cobrir chamadas feitas na mesma
sessão, não é um cache de longo prazo. Melhor-esforço: qualquer falha aqui
não deve derrubar o job que está baixando/processando.
"""
import hashlib
import json
import os
import shutil
import time
from ..core.config import settings

TTL_SECONDS = 6 * 3600
CACHE_DIR = os.path.join(settings.MEDIA_DIR, "cache")


def _key(url: str, media_type: str, quality: str, audio_only: bool) -> str:
    raw = f"{url}|{media_type}|{quality}|{audio_only}"
    return hashlib.sha256(raw.encode()).hexdigest()[:32]


def _meta_path(key: str) -> str:
    return os.path.join(CACHE_DIR, f"{key}.json")


def _evict(meta_path: str, file_path: str | None) -> None:
    for p in (meta_path, file_path):
        if p and os.path.exists(p):
            try:
                os.remove(p)
            except OSError:
                pass


def _get_exact(url: str, media_type: str, quality: str, audio_only: bool) -> dict | None:
    meta_path = _meta_path(_key(url, media_type, quality, audio_only))
    if not os.path.exists(meta_path):
        return None
    try:
        with open(meta_path) as f:
            meta = json.load(f)
    except Exception:
        return None
    if time.time() - meta.get("created_at", 0) > TTL_SECONDS or not os.path.exists(meta.get("path", "")):
        _evict(meta_path, meta.get("path"))
        return None
    return {"path": meta["path"], "title": meta.get("title"), "duration": meta.get("duration")}


def get_cached(url: str, media_type: str, quality: str, audio_only: bool) -> dict | None:
    """Devolve {"path", "title", "duration"} se houver uma copia valida em cache, senao None.

    Um download completo (audio_only=False) tambem serve pra quem so precisa do
    audio (ffmpeg extrai audio de video normalmente) — o contrario nao. Entao um
    pedido audio_only=True pode ser satisfeito por um cache audio_only=False, e
    nao so pela chave exata.
    """
    hit = _get_exact(url, media_type, quality, audio_only)
    if hit or not audio_only:
        return hit
    return _get_exact(url, media_type, quality, False)


def store(url: str, media_type: str, quality: str, audio_only: bool, info: dict) -> None:
    """Copia o arquivo ja baixado (info['path']) para o cache, para reuso por outra ferramenta."""
    path = info.get("path")
    if not path or not os.path.exists(path):
        return
    try:
        os.makedirs(CACHE_DIR, exist_ok=True)
        key = _key(url, media_type, quality, audio_only)
        cache_path = os.path.join(CACHE_DIR, key + os.path.splitext(path)[1])
        shutil.copy2(path, cache_path)
        with open(_meta_path(key), "w") as f:
            json.dump({"path": cache_path, "title": info.get("title"),
                      "duration": info.get("duration"), "created_at": time.time()}, f)
    except Exception:
        pass
