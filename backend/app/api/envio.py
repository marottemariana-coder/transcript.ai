"""Pagina de envio de arquivo para o conector MCP (Claude).

O Claude nao consegue repassar um arquivo anexado no chat para uma ferramenta
MCP. Entao a ferramenta `link_para_enviar_video` devolve um link /enviar?t=...
(token de 1h, so serve para isto), a pessoa envia o video por esta pagina, e
depois a ferramenta `ver_transcricao` busca o resultado. O arquivo entra no
mesmo pipeline do upload do site (reusa jobs.create_upload_job).
"""
from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from ..core.security import decode_upload_token
from ..db import get_db
from ..models import Plan, User
from .jobs import ALLOWED_EXT, create_upload_job

router = APIRouter(tags=["envio"])


def _user_from_upload_token(t: str, db: Session) -> tuple[User, str | None]:
    data = decode_upload_token(t)
    if not data:
        raise HTTPException(401, "Link expirado ou invalido. Peca um novo link no Claude.")
    user = db.get(User, data["user_id"])
    if not user:
        raise HTTPException(401, "Usuario nao encontrado.")
    if user.plan != Plan.pro:
        raise HTTPException(403, "Acesso restrito a usuarios do plano Pro.")
    return user, data["idioma"]


@router.post("/enviar")
async def enviar_arquivo(t: str = Query(...), file: UploadFile = File(...),
                         db: Session = Depends(get_db)):
    user, idioma = _user_from_upload_token(t, db)
    job = await create_upload_job(file=file, diarize=False, translate_to=idioma,
                                  source="upload", user=user, db=db)
    return {"job_id": job["id"]}


@router.get("/enviar", response_class=HTMLResponse)
def pagina_envio(t: str = Query(""), db: Session = Depends(get_db)):
    try:
        _user_from_upload_token(t, db)
        valido = True
    except HTTPException:
        valido = False
    accept = ",".join(sorted(ALLOWED_EXT))
    return HTMLResponse(_PAGE.replace("__VALIDO__", "true" if valido else "false")
                             .replace("__ACCEPT__", accept))


_PAGE = """<!doctype html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Enviar video · transcript.ai</title>
<style>
  :root { --bg:#f4f1ea; --ink:#141414; --muted:#6b6760; --line:#d9d4c8; --ok:#1f7a4d; --err:#b3261e; }
  @media (prefers-color-scheme: dark) { :root { --bg:#141414; --ink:#f4f1ea; --muted:#a19d95; --line:#33312d; --ok:#5fc48f; --err:#ff8a80; } }
  * { box-sizing:border-box; }
  body { margin:0; min-height:100vh; display:grid; place-items:center; background:var(--bg); color:var(--ink);
         font:16px/1.5 -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; padding:16px; }
  main { width:100%; max-width:460px; }
  h1 { font-size:24px; margin:0 0 4px; }
  p { color:var(--muted); margin:0 0 20px; }
  label.drop { display:block; border:2px dashed var(--line); border-radius:14px; padding:36px 16px; text-align:center; cursor:pointer; }
  label.drop.over { border-color:var(--ink); }
  input[type=file] { display:none; }
  button { width:100%; margin-top:16px; padding:14px; border:0; border-radius:10px; background:var(--ink); color:var(--bg);
           font-size:16px; font-weight:600; cursor:pointer; }
  button:disabled { opacity:.4; cursor:default; }
  .bar { height:8px; background:var(--line); border-radius:99px; overflow:hidden; margin-top:16px; display:none; }
  .bar i { display:block; height:100%; width:0; background:var(--ink); transition:width .2s; }
  .msg { margin-top:16px; font-weight:600; }
  .ok { color:var(--ok); } .err { color:var(--err); }
</style>
</head>
<body>
<main>
  <h1>Enviar video para transcrever</h1>
  <p id="sub">Escolha o arquivo. Quando terminar, volte ao Claude e diga "enviei".</p>
  <form id="f">
    <label class="drop" id="drop">
      <input type="file" id="file" accept="__ACCEPT__">
      <span id="fname">Clique ou arraste o video/audio aqui</span>
    </label>
    <button id="go" disabled>Enviar</button>
  </form>
  <div class="bar" id="bar"><i id="fill"></i></div>
  <div class="msg" id="msg"></div>
</main>
<script>
  const valido = __VALIDO__;
  const t = new URLSearchParams(location.search).get("t") || "";
  const $ = id => document.getElementById(id);
  const msg = (text, cls) => { $("msg").textContent = text; $("msg").className = "msg " + cls; };
  if (!valido) {
    $("f").style.display = "none";
    $("sub").textContent = "";
    msg("Este link expirou ou e invalido. Peca um novo link no Claude.", "err");
  }
  const pick = file => { if (!file) return; $("fname").textContent = file.name; $("go").disabled = false; };
  $("file").onchange = e => pick(e.target.files[0]);
  const drop = $("drop");
  drop.ondragover = e => { e.preventDefault(); drop.classList.add("over"); };
  drop.ondragleave = () => drop.classList.remove("over");
  drop.ondrop = e => { e.preventDefault(); drop.classList.remove("over"); $("file").files = e.dataTransfer.files; pick(e.dataTransfer.files[0]); };
  $("f").onsubmit = e => {
    e.preventDefault();
    const file = $("file").files[0];
    if (!file) return;
    const body = new FormData(); body.append("file", file);
    const xhr = new XMLHttpRequest();
    xhr.open("POST", "/enviar?t=" + encodeURIComponent(t));
    $("go").disabled = true; $("bar").style.display = "block"; msg("Enviando...", "");
    xhr.upload.onprogress = ev => { if (ev.lengthComputable) $("fill").style.width = (100 * ev.loaded / ev.total) + "%"; };
    xhr.onload = () => {
      let data = {}; try { data = JSON.parse(xhr.responseText); } catch (_) {}
      if (xhr.status === 200) {
        $("f").style.display = "none"; $("bar").style.display = "none";
        msg("Pronto! Volte ao Claude e diga \\"enviei\\". (Envio n\\u00ba " + data.job_id + ")", "ok");
      } else {
        $("go").disabled = false;
        msg(data.detail || "Erro ao enviar (" + xhr.status + ").", "err");
      }
    };
    xhr.onerror = () => { $("go").disabled = false; msg("Falha de conexao. Tente de novo.", "err"); };
    xhr.send(body);
  };
</script>
</body>
</html>
"""
