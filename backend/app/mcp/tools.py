"""As 3 ferramentas MCP do transcript.ai. Reusam diretamente os mesmos services
e o mesmo pipeline Job/Celery que a API HTTP ja usa (ver backend/app/api/jobs.py
e backend/app/api/analyze.py) — nada aqui reimplementa download/transcricao/analise.
"""
import asyncio
import json
import os

from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError

from ..core.config import settings
from ..core.security import create_token, create_upload_token
from ..db import SessionLocal
from ..models import Job, JobStatus, Plan, SourceType, User
from ..services.analyzer import analyze_media
from ..services.downloader import detect_platform
from ..workers.tasks import process_job

POLL_INTERVAL_SECONDS = 2
MAX_WAIT_SECONDS = 120

LINK_ERROR = "Link nao reconhecido. Aceitos: YouTube, Instagram, TikTok, Facebook, Pinterest."


def _current_pro_user_id() -> int:
    """Resolve o usuario Pro autenticado a partir do access token da chamada MCP atual.

    Duplica a checagem de 1 linha de api/deps.py::require_pro porque tools MCP
    nao passam pelo Depends() do FastAPI (decisao registrada no plano).
    """
    access = get_access_token()
    if not access or not access.subject:
        raise ToolError("Nao autenticado.")
    db = SessionLocal()
    try:
        user = db.get(User, int(access.subject))
    finally:
        db.close()
    if not user:
        raise ToolError("Usuario nao encontrado.")
    if user.plan != Plan.pro:
        raise ToolError(
            "Acesso restrito a usuarios do plano Pro. Fale com o administrador para liberar seu acesso."
        )
    return user.id


async def _wait_for_job(job_id: int, ctx: Context) -> dict:
    """Espera ate MAX_WAIT_SECONDS pelo Celery terminar, reportando progresso."""
    waited = 0
    while waited < MAX_WAIT_SECONDS:
        db = SessionLocal()
        try:
            job = db.get(Job, job_id)
            status, progress, error = job.status, job.progress, job.error_message
        finally:
            db.close()
        if status == JobStatus.done:
            return {"status": "done"}
        if status == JobStatus.error:
            raise ToolError(error or "Erro no processamento.")
        await ctx.report_progress(progress, 100, message=f"status: {status.value}")
        await asyncio.sleep(POLL_INTERVAL_SECONDS)
        waited += POLL_INTERVAL_SECONDS
    return {"status": "processing", "job_id": job_id,
            "aviso": "Ainda processando. Chame ver_transcricao com este job_id daqui a pouco."}


async def baixar_video(url: str, ctx: Context) -> dict:
    """Baixa um video (ou foto/carrossel) de um link do Instagram, TikTok, Pinterest
    ou YouTube. Retorna titulo, duracao e um link de download do arquivo original.
    Se demorar mais que a espera maxima, devolve status "processing" com o job_id.
    """
    user_id = _current_pro_user_id()
    if not detect_platform(url):
        raise ToolError(LINK_ERROR)

    db = SessionLocal()
    try:
        meta = json.dumps({"media_type": "video", "items": [], "quality": "best"})
        job = Job(user_id=user_id, source_type=SourceType.link, source_url=url,
                  keep_original=True, download_only=True, auto_translate_to=meta)
        db.add(job)
        db.commit()
        job_id = job.id
    finally:
        db.close()

    process_job.delay(job_id)
    result = await _wait_for_job(job_id, ctx)
    if result["status"] != "done":
        return result

    db = SessionLocal()
    try:
        job = db.get(Job, job_id)
        download_url = f"{settings.PUBLIC_BASE_URL}/jobs/{job_id}/original?token={create_token(user_id)}"
        return {
            "status": "done",
            "titulo": job.original_filename,
            "duracao_segundos": job.duration_seconds,
            "download_url": download_url,
        }
    finally:
        db.close()


async def analisar_video(url: str, ctx: Context) -> dict:
    """Baixa, transcreve e roda a analise visual existente (Claude Vision) sobre um
    link do Instagram, TikTok, Pinterest ou YouTube. A transcricao do audio entra
    como contexto extra na analise (ajuda a acertar texto/cores/numeros ditos em
    voz alta que a imagem sozinha nao revela). Retorna a descricao e a transcricao.
    """
    user_id = _current_pro_user_id()
    if not detect_platform(url):
        raise ToolError(LINK_ERROR)

    db = SessionLocal()
    try:
        # keep_original=True: precisa do video depois que o job terminar, pra
        # rodar a analise visual (sem isso o pipeline apaga o original ao extrair o audio).
        job = Job(user_id=user_id, source_type=SourceType.link, source_url=url, keep_original=True)
        db.add(job)
        db.commit()
        job_id = job.id
    finally:
        db.close()

    process_job.delay(job_id)
    result = await _wait_for_job(job_id, ctx)
    if result["status"] != "done":
        return result

    db = SessionLocal()
    try:
        job = db.get(Job, job_id)
        if not job.media_path or not os.path.exists(job.media_path):
            raise ToolError("Video nao disponivel para analise visual (pode ser um post so de audio).")
        transcript_text = job.transcript.text if job.transcript else None
        try:
            descricao = await asyncio.to_thread(analyze_media, job.media_path, transcript_text)
        except Exception as e:
            raise ToolError(str(e)) from e
        return {"descricao": descricao, "transcricao": transcript_text}
    finally:
        db.close()


async def transcrever_video(url: str, ctx: Context, idioma: str | None = None) -> dict:
    """Baixa e transcreve um video/audio de um link. Se "idioma" (ex: "en", "es")
    for informado, tambem traduz a transcricao para esse idioma. Retorna o texto
    completo e os segmentos com timestamps (inicio, fim, texto, locutor).
    """
    user_id = _current_pro_user_id()
    if not detect_platform(url):
        raise ToolError(LINK_ERROR)

    db = SessionLocal()
    try:
        job = Job(user_id=user_id, source_type=SourceType.link, source_url=url,
                  auto_translate_to=idioma or None)
        db.add(job)
        db.commit()
        job_id = job.id
    finally:
        db.close()

    process_job.delay(job_id)
    return await _transcript_result(job_id, ctx)


async def _transcript_result(job_id: int, ctx: Context) -> dict:
    """Espera o job e monta a resposta de transcricao (usada por transcrever_video e ver_transcricao)."""
    result = await _wait_for_job(job_id, ctx)
    if result["status"] != "done":
        return result

    db = SessionLocal()
    try:
        job = db.get(Job, job_id)
        t = job.transcript
        texto = t.text if t else ""
        out = {
            "status": "done",
            "job_id": job_id,
            "arquivo": job.original_filename,
            "idioma_detectado": job.detected_language,
            "texto": texto,
            "segmentos": t.segments if t else [],
        }
        if t and job.auto_translate_to:
            trad = next((tr for tr in t.translations if tr.target_language == job.auto_translate_to), None)
            if trad:
                out["traducao"] = {"idioma": trad.target_language, "texto": trad.text}
        if not texto.strip():
            out["aviso"] = "Sem fala detectada no audio (pode ser so musica, silencio ou efeitos sonoros)."
        return out
    finally:
        db.close()


async def link_para_enviar_video(ctx: Context, idioma: str | None = None) -> dict:
    """Use quando a pessoa quiser transcrever um video/audio que esta no computador
    ou celular dela (arquivo anexado no chat ou sem link publico). O Claude nao
    consegue repassar arquivos para esta ferramenta, entao ela gera um link de envio
    valido por 1 hora: entregue o link para a pessoa abrir, enviar o arquivo e
    avisar quando terminar; depois chame ver_transcricao. Se "idioma" (ex: "en")
    for informado, a transcricao tambem sera traduzida para esse idioma.
    """
    user_id = _current_pro_user_id()
    link = f"{settings.PUBLIC_BASE_URL}/enviar?t={create_upload_token(user_id, idioma)}"
    return {
        "link": link,
        "validade_minutos": 60,
        "instrucoes": "Abra o link, escolha o arquivo e envie. Quando aparecer 'Pronto', volte aqui e diga 'enviei'.",
    }


async def ver_transcricao(ctx: Context, job_id: int | None = None) -> dict:
    """Busca o resultado de uma transcricao. Sem job_id, pega o envio mais recente
    da pessoa (o arquivo que ela acabou de mandar pelo link de link_para_enviar_video).
    Com job_id, busca aquele job especifico (ex: um transcrever_video que devolveu
    status "processing"). Retorna texto completo, segmentos com timestamps e,
    se pedida, a traducao.
    """
    user_id = _current_pro_user_id()
    db = SessionLocal()
    try:
        if job_id is None:
            job = (db.query(Job)
                   .filter(Job.user_id == user_id, Job.source_type == SourceType.upload)
                   .order_by(Job.created_at.desc())
                   .first())
            if not job:
                raise ToolError("Nenhum arquivo enviado ainda. Gere um link com link_para_enviar_video.")
        else:
            job = db.get(Job, job_id)
            if not job or job.user_id != user_id:
                raise ToolError("Transcricao nao encontrada.")
        if job.download_only:
            raise ToolError("Esse job foi so de download, nao tem transcricao.")
        found_id = job.id
    finally:
        db.close()
    return await _transcript_result(found_id, ctx)
