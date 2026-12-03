"""
YT Baixador - programa para buscar no YouTube e baixar vídeos/Shorts.
Abre numa janela própria (Edge em modo app) e roda tudo só no seu PC.
"""
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import uuid
import webbrowser
import zipfile
from pathlib import Path
from urllib.parse import quote

APP_NOME = "YTBaixador"
CONGELADO = getattr(sys, "frozen", False)  # True quando roda como .exe
BASE_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
DADOS = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local" / "share") / APP_NOME
DADOS.mkdir(parents=True, exist_ok=True)

# --- yt-dlp atualizável: se houver uma versão baixada mais nova, ela tem prioridade
YTDLP_ZIP = DADOS / "yt-dlp.zip"
if YTDLP_ZIP.exists():
    sys.path.insert(0, str(YTDLP_ZIP))
try:
    import yt_dlp
except Exception:  # noqa: BLE001  zip corrompido -> volta para a versão embutida
    if str(YTDLP_ZIP) in sys.path:
        sys.path.remove(str(YTDLP_ZIP))
        for m in [m for m in sys.modules if m == "yt_dlp" or m.startswith("yt_dlp.")]:
            del sys.modules[m]
    YTDLP_ZIP.unlink(missing_ok=True)
    import yt_dlp

from flask import Flask, jsonify, render_template, request  # noqa: E402

DOWNLOAD_DIR = Path(os.environ.get("YTB_PASTA", Path.home() / "Downloads" / "YouTube"))
DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)
PORT = int(os.environ.get("YTB_PORTA", "5055"))

app = Flask(__name__, template_folder=str(BASE_DIR / "templates"))
jobs = {}  # id -> estado do download
jobs_lock = threading.Lock()
estado = {"ultimo_ping": None, "atualizacao": None}


# ---------------------------------------------------------------- ffmpeg
def achar_ffmpeg():
    """Usa o ffmpeg do sistema; se não houver, copia o embutido (imageio-ffmpeg) para a pasta de dados."""
    if shutil.which("ffmpeg"):
        return None  # yt-dlp acha sozinho
    exe = "ffmpeg.exe" if sys.platform.startswith("win") else "ffmpeg"
    local = DADOS / "bin" / exe
    if not local.exists():
        try:
            import imageio_ffmpeg
            local.parent.mkdir(exist_ok=True)
            shutil.copy2(imageio_ffmpeg.get_ffmpeg_exe(), local)
            local.chmod(0o755)
        except Exception as e:  # noqa: BLE001
            print("[aviso] ffmpeg não encontrado:", e)
            return None
    return str(local.parent)


FFMPEG_DIR = achar_ffmpeg()


def opts_base():
    o = {"quiet": True, "no_warnings": True, "noplaylist": True}
    if FFMPEG_DIR:
        o["ffmpeg_location"] = FFMPEG_DIR
    return o


# ---------------------------------------------------------------- auto-atualização do yt-dlp
def checar_atualizacao():
    """O YouTube muda com frequência; baixa a versão mais nova do yt-dlp (vale ao reabrir o app)."""
    try:
        req = urllib.request.Request("https://api.github.com/repos/yt-dlp/yt-dlp/releases/latest",
                                     headers={"User-Agent": APP_NOME})
        rel = json.load(urllib.request.urlopen(req, timeout=15))
        nova = rel["tag_name"]
        if nova <= yt_dlp.version.__version__:
            return
        asset = next(a for a in rel["assets"] if a["name"] == "yt-dlp")
        tmp = DADOS / "yt-dlp.zip.tmp"
        urllib.request.urlretrieve(asset["browser_download_url"], tmp)
        with zipfile.ZipFile(tmp) as z:
            if "yt_dlp/__init__.py" not in z.namelist():
                raise ValueError("arquivo inesperado")
        os.replace(tmp, YTDLP_ZIP)
        estado["atualizacao"] = nova
    except Exception as e:  # noqa: BLE001
        print("[aviso] não deu para checar atualização do yt-dlp:", e)


# ---------------------------------------------------------------- busca
def thumb(vid):
    return f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg"


def normalizar(e):
    vid = e.get("id")
    url = e.get("url") or e.get("webpage_url") or f"https://www.youtube.com/watch?v={vid}"
    dur = e.get("duration")
    is_short = "/shorts/" in (url or "")
    return {
        "id": vid,
        "titulo": e.get("title") or "(sem título)",
        "canal": e.get("channel") or e.get("uploader") or "",
        "duracao": dur,
        "views": e.get("view_count"),
        "url": f"https://www.youtube.com/shorts/{vid}" if is_short else f"https://www.youtube.com/watch?v={vid}",
        "thumb": thumb(vid),
        "short": is_short,
    }


URL_RE = re.compile(r"^(https?://)?(www\.|m\.)?(youtube\.com|youtu\.be|music\.youtube\.com)/", re.I)


@app.get("/")
def index():
    return render_template("index.html", pasta=str(DOWNLOAD_DIR))


@app.get("/api/buscar")
def buscar():
    q = (request.args.get("q") or "").strip()
    tipo = request.args.get("tipo", "videos")  # videos | shorts
    qtd = min(int(request.args.get("qtd", 24)), 60)
    if not q:
        return jsonify(resultados=[])

    if URL_RE.match(q):
        alvo = q if q.startswith("http") else "https://" + q
    elif tipo == "shorts":
        # filtro de busca do YouTube "Shorts" (sp=EgIQCQ== -> tipo Shorts)
        alvo = "https://www.youtube.com/results?search_query=" + quote(q) + "&sp=EgIQCQ%3D%3D"
    else:
        alvo = f"ytsearch{qtd}:{q}"

    o = opts_base() | {"extract_flat": "in_playlist", "noplaylist": False, "playlistend": qtd}
    try:
        with yt_dlp.YoutubeDL(o) as ydl:
            info = ydl.extract_info(alvo, download=False)
    except Exception as e:  # noqa: BLE001
        return jsonify(erro=str(e)), 400

    entradas = info.get("entries") if info.get("entries") is not None else [info]
    res = []
    for e in entradas:
        if not e or not e.get("id") or e.get("ie_key") not in (None, "Youtube"):
            continue
        r = normalizar(e)
        if tipo == "shorts" and not URL_RE.match(q):
            r["short"] = True
            r["url"] = f"https://www.youtube.com/shorts/{r['id']}"
        res.append(r)
    return jsonify(resultados=res[:qtd])


# ---------------------------------------------------------------- download
FORMATOS = {
    "melhor": "bv*[ext=mp4]+ba[ext=m4a]/bv*+ba/b",
    "1080": "bv*[height<=1080][ext=mp4]+ba[ext=m4a]/bv*[height<=1080]+ba/b[height<=1080]/b",
    "720": "bv*[height<=720][ext=mp4]+ba[ext=m4a]/bv*[height<=720]+ba/b[height<=720]/b",
    "480": "bv*[height<=480][ext=mp4]+ba[ext=m4a]/bv*[height<=480]+ba/b[height<=480]/b",
}


def executar_download(job_id, url, qualidade):
    def hook(d):
        with jobs_lock:
            j = jobs[job_id]
            if d["status"] == "downloading":
                total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
                feito = d.get("downloaded_bytes") or 0
                j["progresso"] = round(feito * 100 / total, 1) if total else j["progresso"]
                j["velocidade"] = d.get("_speed_str", "").strip()
                j["eta"] = d.get("_eta_str", "").strip()
                j["status"] = "baixando"
            elif d["status"] == "finished":
                j["status"] = "processando"

    sub = "Shorts" if "/shorts/" in url else ("Audio" if qualidade == "mp3" else "Videos")
    o = opts_base() | {
        "outtmpl": str(DOWNLOAD_DIR / sub / "%(title).150B [%(id)s].%(ext)s"),
        "progress_hooks": [hook],
        "windowsfilenames": True,
        "noprogress": True,
    }
    if qualidade == "mp3":
        o |= {
            "format": "ba/b",
            "postprocessors": [{"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "192"}],
        }
    else:
        o |= {"format": FORMATOS.get(qualidade, FORMATOS["melhor"]), "merge_output_format": "mp4"}

    try:
        with yt_dlp.YoutubeDL(o) as ydl:
            info = ydl.extract_info(url, download=True)
            caminho = info.get("requested_downloads", [{}])[0].get("filepath") or ydl.prepare_filename(info)
        with jobs_lock:
            jobs[job_id].update(status="concluido", progresso=100, arquivo=caminho, titulo=info.get("title", url))
    except Exception as e:  # noqa: BLE001
        with jobs_lock:
            jobs[job_id].update(status="erro", erro=str(e))


@app.post("/api/baixar")
def baixar():
    d = request.get_json(force=True)
    url, qualidade = d.get("url"), d.get("qualidade", "melhor")
    if not url or not URL_RE.match(url):
        return jsonify(erro="URL inválida"), 400
    job_id = uuid.uuid4().hex[:10]
    with jobs_lock:
        jobs[job_id] = {"id": job_id, "url": url, "titulo": d.get("titulo") or url, "qualidade": qualidade,
                        "status": "na fila", "progresso": 0, "velocidade": "", "eta": ""}
    threading.Thread(target=executar_download, args=(job_id, url, qualidade), daemon=True).start()
    return jsonify(id=job_id)


@app.get("/api/downloads")
def listar_downloads():
    with jobs_lock:
        return jsonify(list(jobs.values())[::-1])


@app.post("/api/abrir-pasta")
def abrir_pasta():
    p = str(DOWNLOAD_DIR)
    try:
        if sys.platform.startswith("win"):
            os.startfile(p)  # noqa: S606
        elif sys.platform == "darwin":
            os.system(f'open "{p}"')  # noqa: S605
        else:
            os.system(f'xdg-open "{p}" >/dev/null 2>&1 &')  # noqa: S605
    except Exception as e:  # noqa: BLE001
        return jsonify(erro=str(e)), 500
    return jsonify(ok=True)


@app.post("/api/ping")
def ping():
    estado["ultimo_ping"] = time.time()
    return jsonify(atualizacao=estado["atualizacao"], ytdlp=yt_dlp.version.__version__)


# ---------------------------------------------------------------- janela
def porta_ocupada():
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", PORT)) == 0


def abrir_janela(url):
    """Abre o app numa janela própria usando o Edge (vem em todo Windows 10/11) em modo app."""
    candidatos = []
    for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"), os.environ.get("LOCALAPPDATA")):
        if base:
            candidatos += [Path(base) / "Microsoft/Edge/Application/msedge.exe",
                           Path(base) / "Google/Chrome/Application/chrome.exe"]
    for exe in candidatos:
        if exe.exists():
            perfil = DADOS / ("perfil-" + exe.stem)
            flags = 0x08000000 if sys.platform.startswith("win") else 0  # CREATE_NO_WINDOW
            subprocess.Popen([str(exe), f"--app={url}", f"--user-data-dir={perfil}", "--window-size=1320,860",
                              "--no-first-run", "--no-default-browser-check"], creationflags=flags)
            return
    webbrowser.open(url)


def vigiar_janela():
    """Encerra o programa quando a janela é fechada (ela para de mandar ping) e não há download rodando."""
    while True:
        time.sleep(5)
        ultimo = estado["ultimo_ping"]
        with jobs_lock:
            ocupado = any(j["status"] in ("na fila", "baixando", "processando") for j in jobs.values())
        if ultimo and time.time() - ultimo > 20 and not ocupado:
            os._exit(0)
        if ultimo is None and time.time() - INICIO > 120:  # janela nunca abriu
            os._exit(0)


INICIO = time.time()

if __name__ == "__main__":
    url = f"http://127.0.0.1:{PORT}"
    if porta_ocupada():  # já está aberto: só mostra outra janela
        abrir_janela(url)
        sys.exit(0)
    print(f"\n  YT Baixador rodando em {url}\n  Arquivos salvos em: {DOWNLOAD_DIR}\n")
    threading.Thread(target=checar_atualizacao, daemon=True).start()
    threading.Thread(target=vigiar_janela, daemon=True).start()
    if "--sem-navegador" not in sys.argv:
        threading.Timer(0.8, lambda: abrir_janela(url)).start()
    app.run(host="127.0.0.1", port=PORT, debug=False, threaded=True)
