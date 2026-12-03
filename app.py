"""
Web downloader: video & musik dari TikTok, YouTube, Instagram, Facebook, X, Reddit,
SoundCloud, Pinterest, Vimeo, dan ratusan situs lain yang didukung yt-dlp.

Jalankan:  python app.py   lalu buka  http://127.0.0.1:5000
"""
import ipaddress
import os
import re
import shutil
import socket
import tempfile
import threading
from urllib.parse import urlparse

import yt_dlp
from flask import Flask, Response, jsonify, request, send_file

app = Flask(__name__)
HAS_FFMPEG = shutil.which("ffmpeg") is not None
# Batas agar server gratis tidak kewalahan saat dipakai banyak orang
SLOTS = threading.BoundedSemaphore(int(os.environ.get("MAX_JOBS", "2")))
MAX_MINUTES = int(os.environ.get("MAX_MINUTES", "20"))
ANSI = re.compile(r"\x1b\[[0-9;]*m")


def url_ok(u: str) -> bool:
    """Hanya http(s) ke alamat publik (mencegah akses ke jaringan lokal)."""
    p = urlparse(u)
    if p.scheme not in ("http", "https") or not p.hostname:
        return False
    try:
        for info in socket.getaddrinfo(p.hostname, None):
            ip = ipaddress.ip_address(info[4][0])
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
                return False
    except (socket.gaierror, ValueError):
        return False
    return True


def clean_error(e: Exception) -> str:
    msg = ANSI.sub("", str(e)).strip().splitlines()[-1] if str(e).strip() else "Gagal memproses tautan."
    msg = msg.replace("ERROR: ", "")
    low = msg.lower()
    if "unsupported url" in low:
        return "Situs ini belum didukung."
    if "private" in low or "login" in low or "sign in" in low:
        return "Konten ini privat atau butuh login."
    if "unavailable" in low or "not available" in low:
        return "Konten tidak tersedia (dihapus atau dibatasi wilayah)."
    return msg[:300]


@app.post("/api/info")
def info():
    url = ((request.get_json(silent=True) or {}).get("url") or "").strip()
    if not url_ok(url):
        return jsonify(error="Tautan tidak valid. Tempel tautan lengkap yang diawali https://"), 400
    opts = {"quiet": True, "no_warnings": True, "noplaylist": True, "skip_download": True}
    try:
        with yt_dlp.YoutubeDL(opts) as y:
            d = y.extract_info(url, download=False)
    except Exception as e:  # noqa: BLE001
        return jsonify(error=clean_error(e)), 422
    if d.get("_type") == "playlist" and d.get("entries"):
        d = next((x for x in d["entries"] if x), d)
    heights = sorted(
        {f["height"] for f in d.get("formats", []) if f.get("height") and f.get("vcodec") != "none"},
        reverse=True,
    )
    return jsonify(
        title=d.get("title") or "Tanpa judul",
        uploader=d.get("uploader") or d.get("channel") or "",
        duration=d.get("duration"),
        thumbnail=d.get("thumbnail"),
        heights=heights,
        site=d.get("extractor_key", ""),
        ffmpeg=HAS_FFMPEG,
    )


@app.get("/api/download")
def download():
    url = request.args.get("url", "").strip()
    mode = request.args.get("mode", "video")
    q = request.args.get("q", "")
    if not url_ok(url):
        return "Tautan tidak valid.", 400

    if not SLOTS.acquire(blocking=False):
        return "Server sedang sibuk. Coba lagi dalam beberapa saat.", 503

    tmp = tempfile.mkdtemp(prefix="dl_")
    opts = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "match_filter": yt_dlp.utils.match_filter_func(f"duration <= {MAX_MINUTES * 60}"),
        "outtmpl": os.path.join(tmp, "%(title).80B.%(ext)s"),
        "windowsfilenames": True,
    }
    if mode == "audio":
        if HAS_FFMPEG:
            opts["format"] = "bestaudio/best"
            opts["postprocessors"] = [
                {"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "192"}
            ]
        else:
            opts["format"] = "bestaudio[ext=m4a]/bestaudio/best"
    else:
        h = int(q) if q.isdigit() else 1080
        if HAS_FFMPEG:
            opts["format"] = f"bestvideo[height<={h}]+bestaudio/best[height<={h}]/best"
            opts["merge_output_format"] = "mp4"
        else:
            opts["format"] = f"best[height<={h}]/best"

    try:
        with yt_dlp.YoutubeDL(opts) as y:
            y.download([url])
        files = os.listdir(tmp)
        if not files:
            raise RuntimeError(f"Dilewati: durasi lebih dari {MAX_MINUTES} menit atau file tidak ditemukan.")
        name = files[0]
        resp = send_file(os.path.join(tmp, name), as_attachment=True, download_name=name)

        def done():
            shutil.rmtree(tmp, ignore_errors=True)
            SLOTS.release()

        resp.call_on_close(done)
        return resp
    except Exception as e:  # noqa: BLE001
        shutil.rmtree(tmp, ignore_errors=True)
        SLOTS.release()
        return clean_error(e), 500


def base_url() -> str:
    """Alamat publik situs. Isi env SITE_URL (mis. https://unduhin.onrender.com) agar pasti benar."""
    return os.environ.get("SITE_URL", request.host_url).rstrip("/")


@app.get("/")
def index():
    return Response(HTML.replace("__CANONICAL__", base_url() + "/"), mimetype="text/html")


@app.get("/robots.txt")
def robots():
    body = f"User-agent: *\nAllow: /\nDisallow: /api/\n\nSitemap: {base_url()}/sitemap.xml\n"
    return Response(body, mimetype="text/plain")


@app.get("/sitemap.xml")
def sitemap():
    body = ('<?xml version="1.0" encoding="UTF-8"?>'
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
            f"<url><loc>{base_url()}/</loc></url></urlset>")
    return Response(body, mimetype="application/xml")


@app.get("/healthz")
def healthz():
    return "ok"


HTML = r"""<!doctype html>
<html lang="id">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>vrnab: unduh video TikTok, YouTube, Instagram dan musik gratis</title>
<meta name="description" content="Tempel tautan dari TikTok, YouTube, Instagram, Facebook, X, dan ribuan situs lain. Simpan sebagai video MP4 atau musik MP3. Gratis, tanpa daftar.">
<meta property="og:type" content="website">
<meta property="og:title" content="vrnab: unduh video dan musik gratis">
<meta property="og:description" content="Tempel tautan, pilih video atau MP3, lalu simpan. Gratis dan tanpa daftar.">
<meta name="theme-color" content="#1a1450">
<!-- Setelah daftar di Google Search Console, tempel tag verifikasinya di sini:
<meta name="google-site-verification" content="KODE_DARI_GOOGLE"> -->
<link rel="canonical" href="__CANONICAL__">
<meta name="robots" content="index,follow">
<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'%3E%3Ccircle cx='16' cy='16' r='16' fill='%232B2BE0'/%3E%3Cpath d='M12 9l11 7-11 7z' fill='%23FFD23F'/%3E%3C/svg%3E">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Plus+Jakarta+Sans:wght@400;500;700&family=Unbounded:wght@600;800&display=swap">
<style>
:root{
  --ink:#14123A; --soft:rgba(255,255,255,.78); --edge:rgba(255,255,255,.38); --glass:rgba(255,255,255,.13);
  --display:"Unbounded",system-ui,sans-serif;
  --body:"Plus Jakarta Sans",system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;
  box-sizing:border-box;padding-top:env(safe-area-inset-top,0px);padding-bottom:env(safe-area-inset-bottom,0px);
}
*{box-sizing:border-box}
html{-webkit-text-size-adjust:100%}
body{margin:0;background:#1a1450;color:#fff;font-family:var(--body);line-height:1.6}
.bg{position:fixed;inset:0;z-index:0;overflow:hidden;background:linear-gradient(160deg,#1a1450,#143a86 60%,#0e5a7a)}
.bg i{position:absolute;border-radius:50%}
.bg i:nth-child(1){width:520px;height:520px;left:-170px;top:-130px;background:radial-gradient(circle,#d62f7f,transparent 68%)}
.bg i:nth-child(2){width:620px;height:620px;right:-250px;top:22%;background:radial-gradient(circle,#36d1ff,transparent 66%);opacity:.65}
.bg i:nth-child(3){width:580px;height:580px;left:6%;bottom:-280px;background:radial-gradient(circle,#8b5cff,transparent 66%)}
.bg i:nth-child(4){width:340px;height:340px;right:-110px;top:-150px;background:radial-gradient(circle,#ff8a3d,transparent 66%);opacity:.45}
@media (prefers-reduced-motion:no-preference){
  .bg i{animation:drift 24s ease-in-out infinite alternate}
  .bg i:nth-child(2){animation-duration:30s}.bg i:nth-child(3){animation-duration:27s}.bg i:nth-child(4){animation-duration:21s}
  .busy .eq i{animation:eq .7s ease-in-out infinite alternate}
  .eq i:nth-child(2){animation-delay:.12s}.eq i:nth-child(3){animation-delay:.24s}.eq i:nth-child(4){animation-delay:.36s}
  #result.show{animation:pop .4s ease-out}
}
@keyframes drift{to{transform:translate(70px,50px) scale(1.12)}}
@keyframes eq{from{height:25%}to{height:100%}}
@keyframes pop{from{transform:translateY(12px);opacity:0}}
main{position:relative;z-index:1;max-width:720px;margin:0 auto;padding:22px 18px 56px}
.top{display:flex;align-items:center;gap:10px;font-family:var(--display);font-weight:800;font-size:1.15rem;letter-spacing:-.02em}
h1{font-family:var(--display);font-weight:800;font-size:clamp(2rem,8.4vw,3.5rem);line-height:1.08;letter-spacing:-.035em;margin:44px 0 14px;text-shadow:0 2px 20px rgba(10,8,60,.5)}
.lead{color:var(--soft);font-size:1.08rem;max-width:44ch;margin:0 0 28px;text-shadow:0 1px 12px rgba(10,8,60,.5)}
button{font:inherit;cursor:pointer}
button:disabled{opacity:.6;cursor:wait}
:focus-visible{outline:3px solid #fff;outline-offset:3px}

.panel,#result,details{position:relative;overflow:hidden;background:var(--glass);border:1px solid var(--edge);border-radius:28px;
  box-shadow:inset 0 1px 0 rgba(255,255,255,.55),inset 0 -1px 0 rgba(255,255,255,.08),0 24px 60px rgba(8,6,50,.4);
  -webkit-backdrop-filter:blur(26px) saturate(170%);backdrop-filter:blur(26px) saturate(170%)}
@supports not ((backdrop-filter:blur(1px)) or (-webkit-backdrop-filter:blur(1px))){.panel,#result,details{background:rgba(44,40,130,.88)}}
.panel::before,#result::before{content:"";position:absolute;inset:0;background:linear-gradient(160deg,rgba(255,255,255,.26),rgba(255,255,255,0) 38%);pointer-events:none}
.panel>*,#result>*{position:relative}
.panel{padding:16px}
input[type=url]{width:100%;font:inherit;font-size:1.05rem;padding:15px 18px;border:1px solid var(--edge);border-radius:18px;background:rgba(255,255,255,.16);color:#fff;box-shadow:inset 0 2px 8px rgba(0,0,0,.18)}
input[type=url]::placeholder{color:rgba(255,255,255,.62)}
.row{display:flex;gap:10px;margin-top:10px}
.btn{min-height:52px;border:1px solid var(--edge);border-radius:18px;background:rgba(255,255,255,.16);color:#fff;font-weight:700;padding:0 20px;box-shadow:inset 0 1px 0 rgba(255,255,255,.5)}
.btn-check{flex:1;background:linear-gradient(135deg,rgba(60,110,255,.88),rgba(140,70,255,.88))}
.btn-go{width:100%;margin-top:18px;background:linear-gradient(180deg,#ffe27a,#ffb347);color:#2a1a00;border-color:rgba(255,255,255,.7);font-family:var(--display);font-weight:600;box-shadow:inset 0 1px 0 rgba(255,255,255,.9),0 10px 28px rgba(255,160,60,.4)}
.btn:active{transform:translateY(1px) scale(.995)}

#msg{margin:18px 0 0;font-weight:700;text-shadow:0 1px 10px rgba(10,8,60,.5)}
#msg:empty{display:none}
#msg.err{background:rgba(120,0,30,.5);color:#FFE3E7;padding:10px 16px;border-radius:16px;border:1px solid rgba(255,170,180,.7);text-shadow:none}
.eq{display:none;align-items:flex-end;gap:3px;height:16px;margin-right:9px;vertical-align:middle}
.eq i{width:4px;height:100%;background:currentColor;border-radius:2px}
.busy .eq{display:inline-flex}

#result{display:none;margin-top:32px}
#result.show{display:block}
.media{display:flex;gap:14px;padding:16px;align-items:flex-start}
.media img{width:104px;height:104px;object-fit:cover;border-radius:20px;border:1px solid var(--edge);background:rgba(255,255,255,.2);flex:none}
.media h2{font-size:1.05rem;line-height:1.35;margin:0 0 6px;overflow-wrap:anywhere}
.media p{margin:0;color:var(--soft);font-size:.9rem}
.chip{display:inline-block;font-size:.8rem;font-weight:700;padding:1px 11px;margin-right:6px;border-radius:99px;background:rgba(255,255,255,.2);border:1px solid var(--edge)}
.opts{border-top:1px solid rgba(255,255,255,.28);padding:16px}
.seg{display:grid;grid-template-columns:1fr 1fr;gap:4px;padding:4px;border-radius:18px;background:rgba(0,0,0,.2);border:1px solid rgba(255,255,255,.25)}
.seg button{border:0;padding:11px;border-radius:14px;background:transparent;font-weight:700;color:#fff}
.seg button[aria-pressed=true]{background:rgba(255,255,255,.92);color:var(--ink);box-shadow:0 4px 14px rgba(0,0,0,.25)}
label{display:block;margin:16px 0 6px;font-size:.9rem;color:var(--soft);font-weight:500}
select{width:100%;font:inherit;padding:13px;border:1px solid var(--edge);border-radius:16px;background:rgba(255,255,255,.16);color:#fff}
select option{color:var(--ink);background:#fff}
.note{font-size:.85rem;color:var(--soft);margin:12px 0 0}

h2.sec{font-family:var(--display);font-weight:800;font-size:1.35rem;letter-spacing:-.02em;margin:64px 0 18px;text-shadow:0 2px 14px rgba(10,8,60,.5)}
.steps{list-style:none;margin:0;padding:0;display:grid;gap:14px;counter-reset:s}
.steps li{display:flex;gap:14px;align-items:center;counter-increment:s}
.steps li::before{content:counter(s);flex:none;width:44px;height:44px;border-radius:50%;background:rgba(255,255,255,.18);border:1px solid var(--edge);box-shadow:inset 0 1px 0 rgba(255,255,255,.6);-webkit-backdrop-filter:blur(12px);backdrop-filter:blur(12px);font-family:var(--display);font-weight:800;display:grid;place-items:center}
.sites{display:flex;flex-wrap:wrap;gap:8px;margin:0;padding:0;list-style:none}
.sites li{padding:5px 15px;border:1px solid var(--edge);border-radius:99px;background:rgba(255,255,255,.12);box-shadow:inset 0 1px 0 rgba(255,255,255,.45);-webkit-backdrop-filter:blur(12px);backdrop-filter:blur(12px);font-size:.9rem}
details{border-radius:22px;padding:14px 18px;margin-bottom:10px}
summary{font-weight:700;cursor:pointer}
details p{margin:8px 0 0;color:var(--soft)}
footer{margin-top:44px;font-size:.85rem;color:var(--soft)}
</style>
</head>
<body>
<div class="bg" aria-hidden="true"><i></i><i></i><i></i><i></i></div>
<main>
  <div class="top">
    <svg width="32" height="32" viewBox="0 0 32 32" aria-hidden="true"><circle cx="16" cy="16" r="15" fill="rgba(255,255,255,.2)" stroke="rgba(255,255,255,.7)" stroke-width="1.5"/><path d="M12 9l11 7-11 7z" fill="#fff"/></svg>
    vrnab
  </div>

  <h1>Tempel tautan, simpan videonya.</h1>
  <p class="lead">Dari TikTok, YouTube, Instagram, dan ribuan situs lain. Simpan sebagai video atau MP3. Gratis, tanpa daftar.</p>

  <div class="panel">
    <input id="url" type="url" inputmode="url" placeholder="https://..." aria-label="Tautan video" autocomplete="off">
    <div class="row">
      <button class="btn" id="paste" type="button">Tempel</button>
      <button class="btn btn-check" id="check" type="button"><span class="eq" aria-hidden="true"><i></i><i></i><i></i><i></i></span>Cek tautan</button>
    </div>
  </div>
  <p id="msg" role="status" aria-live="polite"></p>

  <section id="result" aria-label="Hasil">
    <div class="media">
      <img id="thumb" alt="" referrerpolicy="no-referrer">
      <div><h2 id="title"></h2><p id="meta"></p></div>
    </div>
    <div class="opts">
      <div class="seg" role="group" aria-label="Jenis unduhan">
        <button type="button" id="m-video" aria-pressed="true">Video</button>
        <button type="button" id="m-audio" aria-pressed="false">Audio (MP3)</button>
      </div>
      <div id="qwrap">
        <label for="quality">Kualitas video</label>
        <select id="quality"></select>
      </div>
      <button class="btn btn-go" id="go" type="button">Unduh sekarang</button>
      <p class="note" id="note"></p>
    </div>
  </section>

  <h2 class="sec">Cara pakai</h2>
  <ol class="steps">
    <li>Salin tautan video dari aplikasi atau browser.</li>
    <li>Tempel di kolom di atas, lalu klik Cek tautan.</li>
    <li>Pilih video atau MP3, lalu klik Unduh sekarang.</li>
  </ol>

  <h2 class="sec">Situs yang didukung</h2>
  <ul class="sites">
    <li>TikTok</li><li>YouTube</li><li>Instagram</li><li>Facebook</li><li>X / Twitter</li>
    <li>Reddit</li><li>SoundCloud</li><li>Pinterest</li><li>Vimeo</li><li>dan ribuan lainnya</li>
  </ul>

  <h2 class="sec">Pertanyaan umum</h2>
  <details><summary>Apakah gratis?</summary><p>Ya. Tidak perlu daftar atau memasang aplikasi.</p></details>
  <details><summary>Format hasilnya apa?</summary><p>Video disimpan sebagai MP4 dan audio sebagai MP3.</p></details>
  <details><summary>Kenapa tautan saya gagal?</summary><p>Konten privat, butuh login, atau dibatasi wilayah tidak bisa diunduh. Durasi video juga dibatasi supaya server tetap lancar untuk semua orang.</p></details>

  <footer>Gunakan untuk konten milik sendiri atau yang boleh disimpan. Hormati hak cipta pembuatnya.</footer>
</main>

<script>
const $ = s => document.querySelector(s);
let mode = 'video', current = '';

function say(t, err, busy){
  const m = $('#msg'); m.textContent = '';
  m.className = (err ? 'err ' : '') + (busy ? 'busy' : '');
  if(busy){ const e = document.createElement('span'); e.className = 'eq'; e.setAttribute('aria-hidden','true'); e.innerHTML = '<i></i><i></i><i></i><i></i>'; m.appendChild(e); }
  if(t) m.appendChild(document.createTextNode(t));
}
function fmt(sec){ if(!sec) return ''; const m=Math.floor(sec/60), s=Math.floor(sec%60); return m+':'+String(s).padStart(2,'0'); }

function setMode(m){
  mode = m;
  $('#m-video').setAttribute('aria-pressed', m==='video');
  $('#m-audio').setAttribute('aria-pressed', m==='audio');
  $('#qwrap').style.display = m==='video' ? 'block' : 'none';
}
$('#m-video').onclick = () => setMode('video');
$('#m-audio').onclick = () => setMode('audio');

$('#paste').onclick = async () => {
  try { $('#url').value = (await navigator.clipboard.readText()).trim(); $('#url').focus(); }
  catch { say('Izin clipboard ditolak. Tempel manual di kolom.', true); }
};
$('#url').addEventListener('keydown', e => { if(e.key==='Enter') $('#check').click(); });

$('#check').onclick = async () => {
  const url = $('#url').value.trim();
  if(!url){ say('Tempel tautan dulu.', true); return; }
  const b = $('#check'); b.disabled = true; b.classList.add('busy'); say('');
  $('#result').classList.remove('show');
  try{
    const r = await fetch('/api/info', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({url})});
    const d = await r.json();
    if(!r.ok){ say(d.error || 'Gagal memeriksa tautan.', true); return; }
    current = url;
    $('#thumb').src = d.thumbnail || '';
    $('#title').textContent = d.title;
    const meta = $('#meta'); meta.textContent = '';
    if(d.site){ const c = document.createElement('span'); c.className = 'chip'; c.textContent = d.site; meta.appendChild(c); }
    meta.appendChild(document.createTextNode([d.uploader, fmt(d.duration)].filter(Boolean).join(', ')));
    const q = $('#quality'); q.innerHTML = '';
    const best = document.createElement('option'); best.value=''; best.textContent='Terbaik yang tersedia'; q.appendChild(best);
    d.heights.forEach(h => { const o=document.createElement('option'); o.value=h; o.textContent=h+'p'; q.appendChild(o); });
    $('#note').textContent = d.ffmpeg ? '' : 'ffmpeg belum terpasang: kualitas video tinggi dan MP3 terbatas.';
    setMode('video'); say('');
    $('#result').classList.add('show');
  }catch{ say('Tidak bisa terhubung ke server. Coba muat ulang halaman.', true); }
  finally{ b.disabled = false; b.classList.remove('busy'); }
};

$('#go').onclick = () => {
  const p = new URLSearchParams({url: current, mode, q: $('#quality').value});
  say('Menyiapkan file. Unduhan akan muncul sebentar lagi.', false, true);
  setTimeout(() => say('Jika unduhan belum muncul, tunggu sebentar atau coba lagi.'), 25000);
  window.location.href = '/api/download?' + p.toString();
};
</script>
</body>
</html>
"""

if __name__ == "__main__":
    app.run(
        host=os.environ.get("HOST", "127.0.0.1"),
        port=int(os.environ.get("PORT", "5000")),
        threaded=True,
    )
