# -*- coding: utf-8 -*-
"""付款截图接收端 + 可视化控制台。

本机启动: python bridge_server.py  (或双击 start.bat)
  /            电脑可视化控制台（状态、上传、打印设置、补打、日志）
  /upload      手机/微信里打开的上传页
  /upload POST 通用落地入口：将来企业微信小程序或云端同步脚本把图片 POST 到这里即可
  /api/*       控制台用的 JSON 接口

启动时同时拉起 merge_print.py --watch，一条命令即完整闭环。
批次默认手动结算：点页面的【立即结算并打印】走 /flush；
只有 config.json 的 auto_settle=true 时才恢复空闲计时自动结算。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
import webbrowser
from datetime import datetime
from email.parser import BytesParser
from email.policy import default as email_policy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CFG_PATH = ROOT / "config.json"
CFG = json.loads(CFG_PATH.read_text(encoding="utf-8"))
INBOX = ROOT / CFG.get("inbox", "inbox")
OUT = ROOT / CFG.get("out", "out")
DONE = ROOT / CFG.get("done", "done")
LOG_FILE = OUT / "service.log"
MAX_BYTES = int(CFG.get("max_upload_mb", 10)) * 1024 * 1024
TOKEN = str(CFG.get("access_token") or "").strip()
LAN_IP = "127.0.0.1"


def sumatra_exe(cfg: dict) -> str:
    """解析便携包内的 SumatraPDF：相对路径按项目根目录解析，失效则探测 tools/。"""
    raw = str(cfg.get("sumatra_path") or "").strip()
    p = Path(raw) if raw else Path("")
    if raw and not p.is_absolute():
        p = ROOT / p
    if p.is_file():
        return str(p)
    hits = sorted((ROOT / "tools").glob("SumatraPDF*.exe"))
    return str(hits[0]) if hits else ""


LOCK = threading.Lock()
WATCH_STATE = {"alive": False, "error": "", "stopping": False}
WATCH_PROC: subprocess.Popen | None = None
LOG_FH = None
HTTP_SERVER: ThreadingHTTPServer | None = None
PAGE_CACHE: dict[str, tuple[int, int, int]] = {}
THUMB_CACHE: dict[str, tuple[int, int, bytes]] = {}

# 控制台允许修改的配置项：路径类、端口类不允许热改，避免服务与监听指向不同目录
EDITABLE = {
    "auto_print": bool, "idle_seconds": float, "batch_size": int,
    "min_batch_size": int, "printer": str, "copies": int,
    "margin_mm": float, "gap_mm": float, "dpi": int, "page": str,
    "show_index": bool, "show_border": bool, "sort_by": str,
    "poll_seconds": float, "access_token": str, "max_upload_mb": int,
    "sumatra_path": str, "open_browser": bool,
}

PAGE = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>付款截图上传</title>
<style>
body{font-family:-apple-system,BlinkMacSystemFont,"Microsoft YaHei",sans-serif;margin:0;padding:20px;background:#f5f6f8;color:#222}
.wrap{max-width:520px;margin:0 auto}
h1{font-size:19px;font-weight:500;margin:0 0 6px}
p{font-size:13px;color:#666;line-height:1.6}
.card{background:#fff;border:1px solid #e3e5e9;border-radius:12px;padding:16px;margin-top:14px}
input{width:100%;box-sizing:border-box;font-size:15px;padding:10px;border:1px solid #d8dbe1;border-radius:8px;background:#fff;margin-top:8px}
button{width:100%;margin-top:14px;padding:13px;font-size:15px;border:0;border-radius:9px;background:#2f6fed;color:#fff}
button:disabled{background:#b8c4dd}
.secondary{background:#eef2fb!important;color:#2f6fed!important;border:1px solid #cfdaf5!important;margin-top:8px!important}
#prev{display:flex;flex-wrap:wrap;gap:8px;margin-top:12px}
#prev img{width:76px;height:110px;object-fit:cover;border-radius:6px;border:1px solid #e3e5e9}
#msg{margin-top:12px;font-size:14px;line-height:1.6}
.bad{color:#c0392b}.ok{color:#1e7e46}
#stat{font-size:13px;color:#555;margin-top:10px;line-height:1.7}
a{color:#2f6fed;font-size:12px;text-decoration:none}
</style></head><body><div class="wrap">
<h1>付款截图上传</h1>
<p>一次选好这一批要打印的截图，确认张数无误后点【完成并立即打印】，合成一份 A4 PDF。A4 纸横放（长边水平），左右两端各放一张截图（原比例、不裁切、不旋转），超过 2 张自动分成多页。上传后不会自动结算。</p>
<div class="card">
__TOKEN_ROW__
<input type="file" id="files" accept="image/*" multiple>
<div id="prev"></div>
<button id="send">上传</button>
<button id="flush" class="secondary">完成并立即打印</button>
<div id="msg"></div>
</div>
<div id="stat"></div><div style="margin-top:14px"><a href="/">在电脑上打开控制台</a></div>
</div>
<script>
const f=document.getElementById('files'),prev=document.getElementById('prev'),
      msg=document.getElementById('msg'),btn=document.getElementById('send'),
      flushBtn=document.getElementById('flush');
f.onchange=()=>{prev.innerHTML='';Array.from(f.files).forEach(x=>{
  const i=document.createElement('img');i.src=URL.createObjectURL(x);prev.appendChild(i)})};
async function status(){
  try{const r=await fetch('/status');const j=await r.json();
    const el=document.getElementById('stat');
    if(j.watcher_alive===false){
      el.innerHTML='<b class="bad">拼版服务未运行：'+(j.watcher_error||'请在电脑上重启程序')+
        '</b><br>图片仍可上传，但不会生成 PDF；请在电脑上重启 start.bat。';
      return}
    const n=j.inbox,per=j.batch_size||2,pages=Math.ceil(n/per);
    let s;
    if(n===0) s='待处理 0 张；上传截图后点【完成并立即打印】。';
    else if(n===1) s='已收到 1 张；可继续上传，确认后点【完成并立即打印】（单张排成一整页）。';
    else s='已收到 '+n+' 张，约 '+pages+' 页；确认这一批都上传完，再点【完成并立即打印】。';
    el.innerHTML='<span>'+s+'</span>'+(j.latest_pdf?'<br>最近一份：'+j.latest_pdf:'')+
      '<br><span style="color:#1e7e46">拼版服务运行中</span>';
  }catch(e){}}
btn.onclick=async()=>{
  if(!f.files.length){msg.className='bad';msg.textContent='请先选择图片';return}
  btn.disabled=true;msg.className='';msg.textContent='上传中...';
  const d=new FormData();Array.from(f.files).forEach(x=>d.append('images',x,x.name));
  const t=document.getElementById('tok');if(t&&t.value)d.append('token',t.value);
  try{const r=await fetch('/upload',{method:'POST',body:d});const j=await r.json();
    if(j.ok){msg.className='ok';msg.textContent='已入库 '+j.saved+' 张，当前待处理 '+j.inbox+' 张';
      f.value='';prev.innerHTML='';status()}
    else{msg.className='bad';msg.textContent=j.error||'上传失败'}}
  catch(e){msg.className='bad';msg.textContent='网络错误：'+e.message}
  btn.disabled=false};
flushBtn.onclick=async()=>{
  const t=document.getElementById('tok');flushBtn.disabled=true;
  msg.className='';msg.textContent='正在通知电脑…';
  try{const r=await fetch('/flush',{method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({token:t?t.value:''})});
    const j=await r.json();
    msg.className=j.ok?'ok':'bad';
    msg.textContent=j.ok?'已通知电脑立即排版打印…':(j.error||'操作失败');
    setTimeout(status,1200);
  }catch(e){msg.className='bad';msg.textContent='网络错误：'+e.message}
  flushBtn.disabled=false};
status();setInterval(status,3000);
</script></body></html>"""


# ---------------------------------------------------------------- 基础工具

def log_line(text: str) -> None:
    line = "[%s] %s" % (datetime.now().strftime("%H:%M:%S"), text)
    print(line)
    try:
        with LOCK:
            OUT.mkdir(parents=True, exist_ok=True)
            with LOG_FILE.open("a", encoding="utf-8") as fh:
                fh.write(line + "\n")
    except OSError:
        pass


def read_config() -> dict:
    try:
        return json.loads(CFG_PATH.read_text(encoding="utf-8"))
    except Exception:
        return dict(CFG)


def image_ext(data: bytes) -> str | None:
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return ".gif"
    if data[:2] == b"BM":
        return ".bmp"
    return None


def list_images() -> list[Path]:
    exts = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tif", ".tiff"}
    INBOX.mkdir(parents=True, exist_ok=True)
    return [p for p in INBOX.iterdir() if p.is_file() and p.suffix.lower() in exts]


def parse_multipart(body: bytes, content_type: str) -> tuple[list[bytes], str]:
    raw = (b"Content-Type: " + content_type.encode("latin-1")
           + b"\r\nMIME-Version: 1.0\r\n\r\n" + body)
    msg = BytesParser(policy=email_policy).parsebytes(raw)
    images, token = [], ""
    if not msg.is_multipart():
        return images, token
    for part in msg.iter_parts():
        name = part.get_param("name", header="content-disposition")
        payload = part.get_payload(decode=True) or b""
        if name == "images" and payload:
            images.append(payload)
        elif name == "token":
            token = payload.decode("utf-8", "replace").strip()
    return images, token


def safe_out_name(name: str, suffix: str) -> Path | None:
    """只允许 out/ 下的纯文件名，防目录穿越。"""
    name = urllib.parse.unquote(name or "")
    if not name or Path(name).name != name or not name.lower().endswith(suffix):
        return None
    p = OUT / name
    return p if p.is_file() else None


def pdf_pages(p: Path) -> int:
    key = str(p)
    stat = p.stat()
    hit = PAGE_CACHE.get(key)
    if hit and hit[0] == stat.st_mtime_ns and hit[1] == stat.st_size:
        return hit[2]
    try:
        n = len(re.findall(rb"/Type\s*/Page\b", p.read_bytes()))
    except OSError:
        n = 0
    PAGE_CACHE[key] = (stat.st_mtime_ns, stat.st_size, n)
    return n


def make_thumb(name: str) -> bytes | None:
    raw = urllib.parse.unquote(name or "")
    if not raw or Path(raw).name != raw:
        return None
    p = INBOX / raw
    if not p.is_file():
        return None
    st = p.stat()
    hit = THUMB_CACHE.get(p.name)
    if hit and hit[0] == st.st_mtime_ns and hit[1] == st.st_size:
        return hit[2]
    try:
        from PIL import Image, ImageOps
        import io
        with Image.open(p) as raw:
            im = ImageOps.exif_transpose(raw).convert("RGB")
            im.thumbnail((180, 250), Image.Resampling.LANCZOS)
            buf = io.BytesIO()
            im.save(buf, "JPEG", quality=72)
            data = buf.getvalue()
        THUMB_CACHE[p.name] = (st.st_mtime_ns, st.st_size, data)
        return data
    except Exception:
        return None


def printer_probe(name: str) -> str:
    if not name:
        return "unknown"
    try:
        import win32print
        flags = win32print.PRINTER_ENUM_LOCAL | win32print.PRINTER_ENUM_CONNECTIONS
        names = [x[2] for x in win32print.EnumPrinters(flags)]
        if name not in names:
            return "missing"
        h = win32print.OpenPrinter(name)
        try:
            st = win32print.GetPrinter(h, 2)["Status"]
        finally:
            win32print.ClosePrinter(h)
        return "offline" if st & (0x1 | 0x2 | 0x8 | 0x10 | 0x80) else "ok"
    except ImportError:
        return "unknown"
    except Exception:
        return "unknown"


def printer_names() -> list[str]:
    try:
        import win32print
        flags = win32print.PRINTER_ENUM_LOCAL | win32print.PRINTER_ENUM_CONNECTIONS
        return [x[2] for x in win32print.EnumPrinters(flags)]
    except Exception:
        return []


def history_records(limit: int = 200) -> list[dict]:
    p = OUT / "history.jsonl"
    if not p.exists():
        return []
    recs = []
    for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            recs.append(json.loads(line))
        except Exception:
            continue
    return recs[-limit:]


def read_log(n: int = 80) -> list[str]:
    if not LOG_FILE.exists():
        return ["（暂无日志，拼版进程启动后会写入这里）"]
    try:
        lines = LOG_FILE.read_text(encoding="utf-8", errors="replace").splitlines()
        return lines[-n:] if lines else ["（日志为空）"]
    except OSError:
        return ["（日志读取失败）"]


def state() -> dict:
    cfg = read_config()
    files = sorted(list_images(), key=lambda p: p.name.lower())
    newest = max((p.stat().st_mtime for p in files), default=0)
    idle = float(cfg.get("idle_seconds", 12))
    auto_settle = bool(cfg.get("auto_settle", False))
    remain = (max(0, int(idle - (time.time() - newest) + 0.999))
              if auto_settle and newest else 0)
    per = max(1, int(cfg.get("batch_size", 2)))
    min_n = int(cfg.get("min_batch_size", 2))

    # demo 占位图不算真实批次，绝不出现在补打清单里，避免误打废纸
    pdf_list = sorted(
        (p for p in OUT.glob("payment_sheet*.pdf") if "demo" not in p.name.lower()),
        key=lambda p: p.stat().st_mtime, reverse=True)[:40]
    recs = history_records()
    printed = {r.get("pdf") for r in recs if r.get("printed")}
    pdfs = [{"name": p.name, "size": p.stat().st_size,
             "mtime": datetime.fromtimestamp(p.stat().st_mtime).strftime("%m-%d %H:%M:%S"),
             "pages": pdf_pages(p), "printed": p.name in printed}
            for p in pdf_list]
    exe = sumatra_exe(cfg)
    return {
        "ok": True,
        "time": datetime.now().strftime("%H:%M:%S"),
        "inbox": len(files),
        "thumbs": [{"name": p.name, "size": p.stat().st_size} for p in files[:24]],
        "idle_remaining": remain,
        "auto_settle": auto_settle,
        "pages_estimate": (len(files) + per - 1) // per,
        "batch_size": per,
        "min_batch": min_n,
        "idle_seconds": idle,
        "auto_print": bool(cfg.get("auto_print", False)),
        "printer": str(cfg.get("printer") or ""),
        "printer_status": printer_probe(str(cfg.get("printer") or "")),
        "copies": int(cfg.get("copies", 1)),
        "margin_mm": cfg.get("margin_mm", 8),
        "gap_mm": cfg.get("gap_mm", 6),
        "dpi": cfg.get("dpi", 300),
        "page": cfg.get("page", "A4_LANDSCAPE"),
        "show_index": bool(cfg.get("show_index", True)),
        "show_border": bool(cfg.get("show_border", True)),
        "sort_by": cfg.get("sort_by", "name"),
        "poll_seconds": cfg.get("poll_seconds", 2),
        "has_token": bool(TOKEN),
        "max_upload_mb": cfg.get("max_upload_mb", 10),
        "sumatra_ready": bool(exe),
        "watcher_alive": WATCH_STATE["alive"],
        "watcher_error": WATCH_STATE["error"],
        "latest_pdf": pdfs[0]["name"] if pdfs else None,
        "pdfs": pdfs,
        "unprinted": [p["name"] for p in pdfs if not p["printed"]],
        "history": list(reversed(recs[-12:])),
        "log": read_log(60),
        "token_required": bool(TOKEN),
        "urls": {"console": "http://%s:%d/" % (LAN_IP, int(cfg.get("bridge_port", 8765))),
                 "upload": "http://%s:%d/upload" % (LAN_IP, int(cfg.get("bridge_port", 8765)))},
    }


def print_pdf(name: str) -> dict:
    """调用 merge_print.py 打印一份已生成的 PDF，复用其留痕逻辑。"""
    p = safe_out_name(name, ".pdf")
    if not p:
        return {"ok": False, "msg": "PDF 不存在或文件名不合法：%s" % name}
    if "demo" in p.name.lower():
        return {"ok": False, "msg": "这是版式示例（占位图），不允许打印"}
    cfg = read_config()
    exe = sumatra_exe(cfg)
    if not exe:
        return {"ok": False, "msg": "未找到 SumatraPDF，无法静默打印；请检查 app/tools/ 目录"}
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    try:
        r = subprocess.run(
            [sys.executable, "-u", str(ROOT / "merge_print.py"), "--print-pdf", p.name],
            cwd=str(ROOT), env=env, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=90)
        out = ((r.stdout or "") + (r.stderr or "")).strip().splitlines()
        msg = " / ".join(out[-3:]) if out else "无输出"
        log_line("补打 %s -> %s" % (p.name, "成功" if r.returncode == 0 else "失败：" + msg))
        return {"ok": r.returncode == 0, "msg": msg}
    except subprocess.TimeoutExpired:
        return {"ok": False, "msg": "打印命令超时（90 秒）"}
    except OSError as exc:
        return {"ok": False, "msg": str(exc)}


def discard_pending() -> int:
    files = list_images()
    if not files:
        return 0
    dest = ROOT / "discard" / datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:-3]
    dest.mkdir(parents=True, exist_ok=True)
    moved = 0
    for p in files:
        try:
            shutil.move(str(p), str(dest / p.name))
            moved += 1
        except OSError:
            pass
    return moved


# ---------------------------------------------------------------- 拼版子进程

def ensure_deps() -> bool:
    try:
        subprocess.run([sys.executable, "-c", "import PIL"], check=True,
                       capture_output=True)
        return True
    except (subprocess.CalledProcessError, OSError):
        pass
    print("[依赖] 当前解释器缺少 Pillow: %s" % sys.executable)
    print("[依赖] 正在用同一个解释器自动安装 ...")
    try:
        r = subprocess.run([sys.executable, "-m", "pip", "install", "Pillow"],
                           capture_output=True, text=True,
                           encoding="utf-8", errors="replace")
        if r.returncode != 0:
            print("[依赖] 安装失败：%s" % ((r.stderr or r.stdout or "").strip()[-500:]))
            return False
        print("[依赖] Pillow 安装完成")
        return True
    except OSError as exc:
        print("[依赖] 无法调用 pip：%s" % exc)
        return False


def monitor_watcher(proc: subprocess.Popen) -> None:
    while True:
        if proc.poll() is not None:
            # 重启期间旧监控线程必须直接退出，不能把"主动停止"误报成崩溃
            if WATCH_STATE["stopping"] or WATCH_PROC is not proc:
                return
            WATCH_STATE["alive"] = False
            WATCH_STATE["error"] = "拼版进程已退出（退出码 %s）" % proc.returncode
            log_line("严重：%s" % WATCH_STATE["error"])
            log_line("图片只会在待处理区堆积，不会生成 PDF。请查看日志后点【重启拼版进程】。")
            return
        time.sleep(1)


def start_watcher() -> None:
    global WATCH_PROC, LOG_FH
    OUT.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    with LOCK:
        if LOG_FH is not None:
            try:
                LOG_FH.close()
            except OSError:
                pass
        LOG_FH = LOG_FILE.open("a", encoding="utf-8", buffering=1)
    WATCH_PROC = subprocess.Popen(
        [sys.executable, "-u", str(ROOT / "merge_print.py"), "--watch"],
        cwd=str(ROOT), env=env, stdout=LOG_FH, stderr=subprocess.STDOUT)
    WATCH_STATE.update(alive=True, error="", stopping=False)
    threading.Thread(target=monitor_watcher, args=(WATCH_PROC,), daemon=True).start()
    log_line("拼版监听已启动（PID %d）" % WATCH_PROC.pid)


def stop_watcher() -> None:
    WATCH_STATE["stopping"] = True
    proc = WATCH_PROC
    if proc and proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
    WATCH_STATE["alive"] = False


def restart_watcher() -> None:
    stop_watcher()
    time.sleep(0.3)
    start_watcher()


# ---------------------------------------------------------------- HTTP

class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass  # 控制台日志面板只看 service.log，HTTP 访问日志不刷屏

    def _send(self, body: bytes, code: int, ctype: str,
              extra: dict | None = None) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _json(self, obj: dict, code: int = 200) -> None:
        self._send(json.dumps(obj, ensure_ascii=False).encode("utf-8"), code,
                   "application/json; charset=utf-8")

    def _body(self) -> dict:
        length = int(self.headers.get("Content-Length", "0") or "0")
        raw = self.rfile.read(length) if length > 0 else b"{}"
        try:
            obj = json.loads(raw.decode("utf-8", "replace"))
            return obj if isinstance(obj, dict) else {}
        except Exception:
            return {}

    def _token_ok(self, obj: dict | None = None, qs: dict | None = None) -> bool:
        """JSON 接口用 X-Token 头；图片/PDF 这种 <img>/window.open 加载的用 query 参数。"""
        if not TOKEN:
            return True
        got = str(self.headers.get("X-Token") or "").strip()
        if not got and obj:
            got = str(obj.get("token") or "").strip()
        if not got and qs:
            got = str(qs.get("token", [""])[0]).strip()
        return got == TOKEN

    def _deny(self) -> None:
        self._json({"error": "访问口令不正确，请在控制台右上角输入口令"}, 403)

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)

        # 控制台数据、缩略图与 PDF 都含财务凭证，设了口令就必须带上才能读
        guarded = (path in ("/api/state", "/api/printers", "/api/log")
                   or path == "/api/thumb" or path.startswith("/pdf/"))
        if guarded and not self._token_ok(qs=qs):
            self._deny()
            return

        if path in ("/", "/console"):
            f = ROOT / "console.html"
            if f.exists():
                self._send(f.read_bytes(), 200, "text/html; charset=utf-8")
            else:
                self._send("console.html 缺失".encode("utf-8"), 500,
                           "text/plain; charset=utf-8")
        elif path == "/upload":
            row = ('<input type="password" id="tok" placeholder="访问口令">'
                   if TOKEN else "")
            self._send(PAGE.replace("__TOKEN_ROW__", row).encode("utf-8"), 200,
                       "text/html; charset=utf-8")
        elif path == "/status":
            s = state()
            self._json({"inbox": s["inbox"], "latest_pdf": s["latest_pdf"],
                        "token_required": s["token_required"],
                        "watcher_alive": s["watcher_alive"],
                        "watcher_error": s["watcher_error"],
                        "idle_remaining": s["idle_remaining"],
                        "idle_seconds": s["idle_seconds"],
                        "auto_settle": s["auto_settle"],
                        "batch_size": s["batch_size"], "min_batch": s["min_batch"],
                        "auto_print": s["auto_print"]})
        elif path == "/api/state":
            self._json(state())
        elif path == "/api/printers":
            self._json({"names": printer_names(), "current": read_config().get("printer", "")})
        elif path == "/api/log":
            self._json({"lines": read_log(int(qs.get("n", ["80"])[0]))})
        elif path == "/api/thumb":
            data = make_thumb(qs.get("name", [""])[0])
            if data:
                self._send(data, 200, "image/jpeg")
            else:
                self._send(b"", 404, "image/jpeg")
        elif path.startswith("/pdf/"):
            p = safe_out_name(path[5:], ".pdf")
            if p:
                self._send(p.read_bytes(), 200, "application/pdf",
                           {"Content-Disposition": 'inline; filename="%s"' % p.name})
            else:
                self._json({"error": "PDF 不存在"}, 404)
        elif path == "/favicon.ico":
            self._send(b"", 204, "image/x-icon")
        else:
            self._json({"error": "not found"}, 404)

    def do_POST(self) -> None:
        global CFG, TOKEN, MAX_BYTES
        path = urllib.parse.urlparse(self.path).path

        if path == "/upload":
            ctype = self.headers.get("Content-Type", "")
            if "multipart/form-data" not in ctype or "boundary=" not in ctype:
                self._json({"error": "需要 multipart/form-data"}, 400)
                return
            length = int(self.headers.get("Content-Length", "0") or "0")
            if length <= 0 or length > MAX_BYTES * 6:
                self._json({"error": "请求过大或为空"}, 413)
                return
            body = self.rfile.read(length)
            images, token = parse_multipart(body, ctype)
            if TOKEN and token != TOKEN:
                self._deny()
                return
            INBOX.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:-3]
            saved, skipped = [], 0
            for i, data in enumerate(images):
                ext = image_ext(data)
                if not ext or not data or len(data) > MAX_BYTES:
                    skipped += 1
                    continue
                name = "%s_%02d%s" % (stamp, i, ext)
                (INBOX / name).write_bytes(data)
                saved.append(name)
            OUT.mkdir(parents=True, exist_ok=True)
            with (OUT / "uploads.jsonl").open("a", encoding="utf-8") as fh:
                fh.write(json.dumps({"time": datetime.now().isoformat(timespec="seconds"),
                                     "saved": saved, "skipped": skipped,
                                     "client": self.client_address[0]},
                                    ensure_ascii=False) + "\n")
            log_line("上传 %d 张（来自 %s），当前待处理 %d 张" %
                     (len(saved), self.client_address[0], len(list_images())))
            self._json({"ok": True, "saved": len(saved), "skipped": skipped,
                        "inbox": len(list_images())})
            return

        obj = self._body()
        if not self._token_ok(obj):
            self._deny()
            return

        if path == "/flush":
            OUT.mkdir(parents=True, exist_ok=True)
            (OUT / "flush.flag").write_text(
                datetime.now().isoformat(timespec="seconds"), encoding="utf-8")
            log_line("收到【立即结算】，监听将在下一轮处理 %d 张" % len(list_images()))
            self._json({"ok": True, "inbox": len(list_images())})
        elif path == "/api/config":
            patch = {k: v for k, v in obj.items() if k in EDITABLE and v is not None}
            bad = []
            for k, v in patch.items():
                try:
                    if EDITABLE[k] is bool:
                        if not isinstance(v, bool):
                            raise ValueError
                    else:
                        patch[k] = EDITABLE[k](v)
                except (ValueError, TypeError):
                    bad.append(k)
            if bad:
                self._json({"error": "这些值格式不对：%s" % ", ".join(bad)}, 400)
                return
            cfg = read_config()
            cfg.update(patch)
            CFG_PATH.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n",
                                encoding="utf-8")
            CFG = cfg
            TOKEN = str(cfg.get("access_token") or "").strip()
            MAX_BYTES = int(cfg.get("max_upload_mb", 10)) * 1024 * 1024
            log_line("设置已保存：%s" % ", ".join("%s=%s" % kv for kv in patch.items()))
            self._json({"ok": True, "changed": list(patch), "state": state()})
        elif path == "/api/print":
            name = str(obj.get("name") or "")
            self._json(print_pdf(name))
        elif path == "/api/reprint":
            names = [str(x) for x in (obj.get("names") or [])][:20]
            results = []
            for name in names:
                results.append({"name": name, **print_pdf(name)})
                time.sleep(0.4)
            self._json({"ok": all(r["ok"] for r in results), "results": results})
        elif path == "/api/restart":
            restart_watcher()
            self._json({"ok": True, "watcher_alive": WATCH_STATE["alive"],
                        "msg": "拼版进程已重启"})
        elif path == "/api/discard":
            n = discard_pending()
            log_line("已清空待处理区（%d 张移入 discard/，未删除）" % n)
            self._json({"ok": True, "moved": n})
        elif path == "/api/open":
            target = str(obj.get("target") or "out")
            mapping = {"out": OUT, "inbox": INBOX, "done": DONE, "root": ROOT}
            d = mapping.get(target)
            if not d:
                self._json({"error": "不允许打开该目录"}, 400)
                return
            d.mkdir(parents=True, exist_ok=True)
            try:
                os.startfile(str(d))
                self._json({"ok": True})
            except OSError as exc:
                self._json({"error": str(exc)}, 500)
        elif path == "/api/shutdown":
            log_line("收到【停止服务】，正在关闭…")
            def bye() -> None:
                time.sleep(0.4)
                stop_watcher()
                if HTTP_SERVER:
                    HTTP_SERVER.shutdown()
            threading.Thread(target=bye, daemon=True).start()
            self._json({"ok": True, "msg": "服务正在停止，窗口会自行退出"})
        else:
            self._json({"error": "not found"}, 404)


def lan_ip() -> str:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def main() -> int:
    global HTTP_SERVER, LAN_IP
    INBOX.mkdir(parents=True, exist_ok=True)
    OUT.mkdir(parents=True, exist_ok=True)
    LAN_IP = lan_ip()
    host = str(CFG.get("bridge_host") or "").strip() or "0.0.0.0"
    port = int(CFG.get("bridge_port", 8765))
    if not ensure_deps():
        print("依赖检查未通过，已停止启动（避免上传成功却永远不出 PDF）。")
        return 1
    start_watcher()
    try:
        HTTP_SERVER = ThreadingHTTPServer((host, port), Handler)
    except OSError as exc:
        stop_watcher()
        print("端口绑定失败：%s" % exc)
        print("可在 config.json 里改 bridge_host / bridge_port")
        return 1
    url = "http://%s:%d/" % (LAN_IP, port)
    print("")
    print("  控制台   : %s" % url)
    print("  手机上传 : %supload" % url)
    print("  另开浏览器: http://127.0.0.1:%d/" % port)
    print("  批次结算 : %s" % ("空闲自动" if bool(CFG.get("auto_settle"))
                              else "手动（点【立即结算并打印】）"))
    print("  Ctrl+C 停止；日志见 out/service.log")
    print("")
    if not os.environ.get("WB_NO_BROWSER") and bool(CFG.get("open_browser", True)):
        threading.Thread(target=lambda: (time.sleep(1.2), webbrowser.open(url)),
                         daemon=True).start()
    try:
        HTTP_SERVER.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        HTTP_SERVER.server_close()
        stop_watcher()
        log_line("服务已停止")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
