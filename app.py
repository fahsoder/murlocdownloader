"""
YT Baixador - programa para buscar no YouTube e baixar vídeos/Shorts.
Abre no navegador padrão e roda tudo só no seu PC.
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
if os.environ.get("LOCALAPPDATA"):
    DADOS = Path(os.environ["LOCALAPPDATA"]) / APP_NOME
elif sys.platform == "darwin":
    DADOS = Path.home() / "Library" / "Application Support" / APP_NOME
else:
    DADOS = Path.home() / ".local" / "share" / APP_NOME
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

CONFIG = DADOS / "config.json"


def ler_config():
    try:
        return json.loads(CONFIG.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}


def salvar_config(**kw):
    c = ler_config() | kw
    CONFIG.write_text(json.dumps(c, ensure_ascii=False, indent=2), encoding="utf-8")


def procurar_now_editing():
    """Procura uma pasta chamada 'Now Editing' nos lugares comuns do PC (até 2 níveis)."""
    alvo = "now editing"
    raizes = [Path.home()]
    raizes += [Path.home() / n for n in ("Desktop", "Documents", "Videos", "Downloads", "OneDrive")]
    raizes += [p for p in Path.home().glob("OneDrive*")]
    if sys.platform.startswith("win"):
        raizes += [Path(f"{l}:\\") for l in "CDEFGHIJ" if Path(f"{l}:\\").exists()]
    elif sys.platform == "darwin":
        raizes += [p for p in Path("/Volumes").glob("*") if p.is_dir()]  # HDs externos
    vistos = set()
    for raiz in raizes:
        fila = [(raiz, 0)]
        while fila:
            d, nivel = fila.pop(0)
            if d in vistos:
                continue
            vistos.add(d)
            try:
                filhos = [f for f in d.iterdir() if f.is_dir() and not f.name.startswith(("$", "."))]
            except Exception:  # noqa: BLE001
                continue
            for f in filhos:
                if f.name.strip().lower() == alvo:
                    return f
                if nivel < 1:
                    fila.append((f, nivel + 1))
    return None


def pasta_destino():
    """Pasta onde os arquivos são salvos. Retorna None se ainda não foi escolhida/encontrada."""
    if os.environ.get("YTB_PASTA"):
        return Path(os.environ["YTB_PASTA"])
    p = ler_config().get("pasta")
    if p and Path(p).is_dir():
        return Path(p)
    achada = procurar_now_editing()
    if achada:
        salvar_config(pasta=str(achada))
        return achada
    return None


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
    return render_template("index.html")


def _listar(alvo, qtd):
    o = opts_base() | {"extract_flat": "in_playlist", "noplaylist": False, "playlistend": qtd}
    with yt_dlp.YoutubeDL(o) as ydl:
        info = ydl.extract_info(alvo, download=False)
    entradas = info.get("entries") if info.get("entries") is not None else [info]
    return [normalizar(e) for e in entradas
            if e and e.get("id") and e.get("ie_key") in (None, "Youtube") and len(e["id"]) == 11]


@app.get("/api/buscar")
def buscar():
    """Busca vídeos e Shorts ao mesmo tempo e devolve as duas listas."""
    q = (request.args.get("q") or "").strip()
    if not q:
        return jsonify(videos=[], shorts=[])

    if URL_RE.match(q):  # link colado
        try:
            itens = _listar(q if q.startswith("http") else "https://" + q, 60)
        except Exception as e:  # noqa: BLE001
            return jsonify(erro=str(e)), 400
        return jsonify(videos=[i for i in itens if not i["short"]], shorts=[i for i in itens if i["short"]])

    res, erros = {}, []

    def rodar(chave, alvo, qtd):
        try:
            res[chave] = _listar(alvo, qtd)
        except Exception as e:  # noqa: BLE001
            erros.append(str(e))
            res[chave] = []

    # filtro de busca do YouTube "Tipo: Shorts" (sp=EgIQCQ==)
    t1 = threading.Thread(target=rodar, args=("v", f"ytsearch24:{q}", 24))
    t2 = threading.Thread(target=rodar, args=("s", "https://www.youtube.com/results?search_query="
                                              + quote(q) + "&sp=EgIQCQ%3D%3D", 24))
    t1.start(); t2.start(); t1.join(); t2.join()  # noqa: E702

    shorts, ids = [], set()
    for i in res["s"] + [i for i in res["v"] if i["short"]]:
        if i["id"] not in ids:
            ids.add(i["id"])
            i["short"] = True
            i["url"] = f"https://www.youtube.com/shorts/{i['id']}"
            shorts.append(i)
    videos = [i for i in res["v"] if i["id"] not in ids]
    if not videos and not shorts and erros:
        return jsonify(erro=erros[0]), 400
    return jsonify(videos=videos, shorts=shorts)


# ---------------------------------------------------------------- download
FORMATOS = {
    "melhor": "bv*[ext=mp4]+ba[ext=m4a]/bv*+ba/b",
    "1080": "bv*[height<=1080][ext=mp4]+ba[ext=m4a]/bv*[height<=1080]+ba/b[height<=1080]/b",
    "720": "bv*[height<=720][ext=mp4]+ba[ext=m4a]/bv*[height<=720]+ba/b[height<=720]/b",
    "480": "bv*[height<=480][ext=mp4]+ba[ext=m4a]/bv*[height<=480]+ba/b[height<=480]/b",
}


def nome_livre(pasta, base, ext):
    """'base.ext', ou 'base (2).ext', 'base (3).ext'... para nunca sobrescrever nem pular."""
    n, nome = 1, f"{base}.{ext}"
    while (pasta / nome).exists():
        n += 1
        nome = f"{base} ({n}).{ext}"
    return pasta / nome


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

    try:
        pasta = pasta_destino()
        if not pasta:
            raise RuntimeError("Escolha a pasta de destino (botão 'Trocar pasta').")
        pasta.mkdir(parents=True, exist_ok=True)
        audio = qualidade == "mp3"
        o = opts_base() | {"windowsfilenames": True, "noprogress": True, "progress_hooks": [hook],
                           "overwrites": True, "cachedir": str(DADOS / "cache")}
        if audio:
            o |= {"format": "ba/b",
                  "postprocessors": [{"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "192"}]}
        else:
            o |= {"format": FORMATOS.get(qualidade, FORMATOS["melhor"]), "merge_output_format": "mp4"}

        # 1º passo: descobre título e a qualidade real que será baixada
        with yt_dlp.YoutubeDL(o) as ydl:
            info = ydl.extract_info(url, download=False)
            titulo = info.get("title") or info["id"]
            altura = info.get("height") or (int(qualidade) if qualidade.isdigit() else None)
            sufixo = "MP3" if audio else (f"{altura}p" if altura else qualidade)
            seguro = yt_dlp.utils.sanitize_filename(titulo, restricted=False)[:150].strip()
        ext = "mp3" if audio else "mp4"
        destino = nome_livre(pasta, f"{seguro} [{sufixo}]", ext)
        with jobs_lock:
            jobs[job_id].update(titulo=titulo, sufixo=sufixo)

        # 2º passo: baixa com o nome exato (arquivos temporários ficam numa pasta à parte)
        tmp = DADOS / "tmp" / job_id
        o |= {"paths": {"home": str(pasta), "temp": str(tmp)},
              "outtmpl": destino.stem.replace("%", "%%") + ".%(ext)s"}
        with yt_dlp.YoutubeDL(o) as ydl:
            final = ydl.process_ie_result(info, download=True)
        shutil.rmtree(tmp, ignore_errors=True)
        real = (final.get("requested_downloads") or [{}])[0].get("filepath")
        if real and Path(real).exists():
            destino = Path(real)
        if not destino.exists():
            raise RuntimeError("O download terminou mas o arquivo não apareceu na pasta.")
        with jobs_lock:
            jobs[job_id].update(status="concluido", progresso=100, arquivo=str(destino))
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


def _abrir(p, selecionar=False):
    if sys.platform.startswith("win"):
        if selecionar:
            os.system(f'explorer /select,"{p}"')  # noqa: S605
        else:
            os.startfile(p)  # noqa: S606
    elif sys.platform == "darwin":
        os.system(f'open {"-R " if selecionar else ""}"{p}"')  # noqa: S605
    else:
        os.system(f'xdg-open "{Path(p).parent if selecionar else p}" >/dev/null 2>&1 &')  # noqa: S605


@app.post("/api/abrir-pasta")
def abrir_pasta():
    p = pasta_destino()
    if not p:
        return jsonify(erro="Nenhuma pasta escolhida"), 400
    _abrir(str(p))
    return jsonify(ok=True)


@app.post("/api/mostrar-arquivo")
def mostrar_arquivo():
    job = jobs.get((request.get_json(force=True) or {}).get("id"))
    if not job or not job.get("arquivo"):
        return jsonify(erro="arquivo não encontrado"), 404
    _abrir(job["arquivo"], selecionar=True)
    return jsonify(ok=True)


@app.get("/api/pasta")
def ver_pasta():
    p = pasta_destino()
    return jsonify(pasta=str(p) if p else None)


@app.post("/api/escolher-pasta")
def escolher_pasta():
    """Abre a janela do Windows para escolher a pasta de destino."""
    resultado = {}

    def dialogo():
        import tkinter as tk
        from tkinter import filedialog
        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        atual = pasta_destino()
        resultado["p"] = filedialog.askdirectory(title="Onde salvar os downloads? (ex.: Now Editing)",
                                                 initialdir=str(atual or Path.home()), parent=root)
        root.destroy()

    if sys.platform == "darwin":  # no Mac a janela de pasta vem do próprio sistema
        atual = pasta_destino() or Path.home()
        script = (f'POSIX path of (choose folder with prompt "Onde salvar os downloads? (ex.: Now Editing)" '
                  f'default location POSIX file "{atual}")')
        r = subprocess.run(["osascript", "-e", script], capture_output=True, text=True)
        resultado["p"] = r.stdout.strip() if r.returncode == 0 else ""
    else:
        t = threading.Thread(target=dialogo)
        t.start()
        t.join()
    if resultado.get("p"):
        salvar_config(pasta=str(Path(resultado["p"])))
    p = pasta_destino()
    return jsonify(pasta=str(p) if p else None)


# identifica este .exe: se abrirem outro .exe (versão nova), o antigo sai da frente
IDENTIDADE = f"{sys.executable}|{Path(sys.executable).stat().st_mtime}" if CONGELADO else f"dev|{__file__}"


@app.post("/api/ping")
def ping():
    estado["ultimo_ping"] = time.time()
    return jsonify(atualizacao=estado["atualizacao"], ytdlp=yt_dlp.version.__version__)


@app.get("/api/identidade")
def identidade():
    return jsonify(id=IDENTIDADE)


@app.post("/api/fechando")
def fechando():
    """A aba avisa que foi fechada (ou recarregada; nesse caso o ping volta em seguida)."""
    estado["fechando_em"] = time.time()
    return ("", 204)


@app.post("/api/sair")
def sair():
    threading.Timer(0.5, lambda: os._exit(0)).start()
    return jsonify(ok=True)


# ---------------------------------------------------------------- janela
def porta_ocupada():
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", PORT)) == 0


def abrir_janela(url):
    """Abre o app no navegador padrão do Windows."""
    webbrowser.open(url)


def vigiar_janela():
    """Encerra o programa (e libera o .exe) quando a aba é fechada e não há download rodando."""
    while True:
        time.sleep(2)
        agora, ultimo, fechou = time.time(), estado["ultimo_ping"], estado.get("fechando_em")
        with jobs_lock:
            ocupado = any(j["status"] in ("na fila", "baixando", "processando") for j in jobs.values())
        if ocupado:
            continue
        if fechou and (ultimo or 0) < fechou and agora - fechou > 6:  # aba fechada e não voltou
            os._exit(0)
        if ultimo and agora - ultimo > 150:  # segurança: aba sumiu sem avisar
            os._exit(0)
        if ultimo is None and agora - INICIO > 120:  # aba nunca abriu
            os._exit(0)


INICIO = time.time()

if __name__ == "__main__":
    url = f"http://127.0.0.1:{PORT}"
    if porta_ocupada():
        try:  # é este mesmo programa? então só abre outra aba
            outro = json.load(urllib.request.urlopen(url + "/api/identidade", timeout=3))["id"]
        except Exception:  # noqa: BLE001
            outro = None
        if outro == IDENTIDADE:
            abrir_janela(url)
            sys.exit(0)
        try:  # é uma versão diferente: pede para ela fechar
            urllib.request.urlopen(urllib.request.Request(url + "/api/sair", method="POST"), timeout=3)
        except Exception:  # noqa: BLE001
            pass
        for _ in range(20):
            time.sleep(0.5)
            if not porta_ocupada():
                break
    print(f"\n  YT Baixador rodando em {url}\n  Arquivos salvos em: {pasta_destino()}\n")
    threading.Thread(target=checar_atualizacao, daemon=True).start()
    threading.Thread(target=vigiar_janela, daemon=True).start()
    if "--sem-navegador" not in sys.argv:
        threading.Timer(0.8, lambda: abrir_janela(url)).start()
    app.run(host="127.0.0.1", port=PORT, debug=False, threaded=True)
