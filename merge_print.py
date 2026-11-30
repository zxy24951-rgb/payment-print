# -*- coding: utf-8 -*-
"""付款截图批量拼版打印：A4 纸横放（297mm 长边水平），左右两端各放一张竖截图。

版式（batch_size = 2，固定每页最多 2 张）:
  2 张 -> 横向 A4 页面 (297 x 210 mm)，沿长边分左右两个半区，各放一张竖直截图
  1 张 -> 整页一格，等比放大居中（用于奇数批次的最后一页）
  3 张及以上 -> 每 2 张一页，尾部余 1 张按单张版式再出一页，全部合成一个多页 PDF 一次打印

所有图片一律等比 contain、在格子里居中：绝不裁切、绝不拉伸、绝不旋转。
默认不画边框、不标序号。
打印说明：横向 PDF 由 SumatraPDF 自动旋转 90° 适配竖放进纸的 A4 纸，
出纸后把纸横过来看就是「长边左右各一张」。首次使用请先试打一张确认方向。
若想改回竖放版式，把 config.json 的 page 改为 "A4"。

批次结算默认是「手动」：上传完点控制台/上传页的【立即结算并打印】才排版打印，
不再按空闲时间自动结算。若想恢复自动结算，把 config.json 的 auto_settle 改为 true。

命令示例:
  python merge_print.py --watch                    监听上传目录，等结算信号（常规用法）
  python merge_print.py --watch --no-print        只出 PDF 不出纸
  python merge_print.py --demo --demo-count 5     用占位图验证 5 张版式（3 页），不打印
  python merge_print.py --files a.png b.png c.png 任意张数直接拼版
  python merge_print.py --print-pdf 文件名.pdf     打印 out/ 里已生成的某份 PDF
  python merge_print.py --print-latest            打印/打开最近一份 PDF
  python merge_print.py --list-printers            列出系统打印机
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

ROOT = Path(__file__).resolve().parent
MM_IN = 25.4
PAGES = {"A4": (210.0, 297.0), "A4_LANDSCAPE": (297.0, 210.0)}
EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}
DEFAULTS = {
    "printer": "", "dpi": 300, "page": "A4_LANDSCAPE", "margin_mm": 8, "gap_mm": 6,
    "cell_padding_px": 8, "show_index": False, "show_border": False, "copies": 1,
    "sumatra_path": "", "sort_by": "name", "archive": False, "poll_seconds": 2,
    "auto_print": False, "inbox": "inbox", "out": "out", "done": "done",
    "batch_size": 2, "idle_seconds": 12, "min_batch_size": 2,
    "auto_settle": False,
}

PS_LIST = "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-Printer | ForEach-Object { $_.Name }"


def portable_sumatra(cfg: dict) -> str:
    """解析 SumatraPDF 路径：支持相对包内路径，配置失效时自动探测 tools/。

    便携包会被整体搬到任意目录，配置里绝不能写死某台电脑的绝对路径。
    """
    raw = str(cfg.get("sumatra_path") or "").strip()
    p = Path(raw) if raw else Path("")
    if raw and not p.is_absolute():
        p = ROOT / p
    if p.is_file():
        return str(p)
    hits = sorted((ROOT / "tools").glob("SumatraPDF*.exe"))
    return str(hits[0]) if hits else ""


def load_config() -> dict:
    cfg = dict(DEFAULTS)
    p = ROOT / "config.json"
    if p.exists():
        cfg.update(json.loads(p.read_text(encoding="utf-8")))
    cfg["sumatra_path"] = portable_sumatra(cfg)
    return cfg


def px(mm: float, dpi: int) -> int:
    return int(round(mm / MM_IN * dpi))


def get_font(size: int):
    for f in (r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\simhei.ttf",
              r"C:\Windows\Fonts\arial.ttf"):
        if Path(f).exists():
            try:
                return ImageFont.truetype(f, size)
            except OSError:
                pass
    return ImageFont.load_default()


def run_ps(script: str) -> subprocess.CompletedProcess:
    enc = base64.b64encode(script.strip().encode("utf-16-le")).decode("ascii")
    return subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-EncodedCommand", enc],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )


def make_demo(demo_dir: Path, count: int = 4) -> list[Path]:
    """生成中性占位竖长图，仅用于验证排版，不含任何支付信息。"""
    demo_dir.mkdir(parents=True, exist_ok=True)
    paths = []
    for i in range(1, count + 1):
        # 占位图不自绘边框：否则新版式去掉边框后，示例里仍会看到一圈线，容易误判
        im = Image.new("RGB", (1080, 2340), (238, 240, 243))
        d = ImageDraw.Draw(im)
        big, small = get_font(76), get_font(46)
        for txt, y, fnt in (("SAMPLE %02d" % i, 940, big),
                            ("仅用于验证排版", 1060, small),
                            ("非真实付款凭证", 1130, small)):
            box = d.textbbox((0, 0), txt, font=fnt)
            d.text(((1080 - (box[2] - box[0])) // 2, y), txt, font=fnt, fill=(100, 106, 116))
        p = demo_dir / ("DEMO_%02d.png" % i)
        im.save(p)
        paths.append(p)
    return paths


# ---------------------------------------------------------------- 版式

def grid_for(n: int, W: int, H: int, margin: int, gap: int) -> list[tuple[int, int, int, int]]:
    """返回 n 张图在一页内的槽位 (x0, y0, w, h)。

    固定 2 列：每页左右各一张；单张（含奇数批次的最后一页）占整页/整行居中。
    正常 batch_size=2 时只会用到 n=1 或 n=2；保留多行分支是为了有人调大每页张数时也不出错。
    """
    full_w = W - 2 * margin
    full_h = H - 2 * margin
    if n <= 1:
        return [(margin, margin, full_w, full_h)]
    rows = (n + 1) // 2
    cw = (full_w - gap) // 2
    ch = (full_h - (rows - 1) * gap) // rows
    slots = []
    for i in range(n):
        row, col = divmod(i, 2)
        y0 = margin + row * (ch + gap)
        # 最后一行只剩 1 张时占整行，图片在整行里居中
        alone = (i == n - 1) and (n % 2 == 1)
        x0 = margin if alone else margin + col * (cw + gap)
        slots.append((x0, y0, full_w if alone else cw, ch))
    return slots


def compose_page(images: list[Path], cfg: dict, start_index: int,
                 page_no: int, total_pages: int) -> Image.Image:
    dpi = int(cfg["dpi"])
    w_mm, h_mm = PAGES.get(str(cfg["page"]).upper(), PAGES["A4"])
    W, H = px(w_mm, dpi), px(h_mm, dpi)
    canvas = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(canvas)
    margin, gap = px(cfg["margin_mm"], dpi), px(cfg["gap_mm"], dpi)
    pad = int(cfg["cell_padding_px"])
    border_w = max(1, px(0.3, dpi))
    index_font = get_font(max(20, px(4, dpi)))

    for i, (path, slot) in enumerate(zip(images, grid_for(len(images), W, H, margin, gap))):
        x0, y0, cw, ch = slot
        if cfg.get("show_border"):
            d.rectangle([x0, y0, x0 + cw, y0 + ch],
                        outline=(214, 217, 222), width=border_w)
        with Image.open(path) as raw:
            src = ImageOps.exif_transpose(raw).convert("RGB")
            scale = min((cw - 2 * pad) / src.width, (ch - 2 * pad) / src.height)
            tw = max(1, int(src.width * scale))
            th = max(1, int(src.height * scale))
            fitted = src.resize((tw, th), Image.Resampling.LANCZOS)
            canvas.paste(fitted, (x0 + (cw - tw) // 2, y0 + (ch - th) // 2))
        if cfg.get("show_index"):
            d.text((x0 + pad + 6, y0 + pad + 2), str(start_index + i + 1),
                   font=index_font, fill=(110, 116, 126))

    if total_pages > 1:
        pf = get_font(max(16, px(3, dpi)))
        txt = "%d / %d" % (page_no, total_pages)
        box = d.textbbox((0, 0), txt, font=pf)
        d.text((W - margin - (box[2] - box[0]) - 6,
                H - margin - (box[3] - box[1]) - 6),
               txt, font=pf, fill=(158, 163, 172))
    return canvas


def split_batches(files: list, cfg: dict) -> list[list]:
    size = max(1, int(cfg.get("batch_size", 2)))
    return [list(files[i:i + size]) for i in range(0, len(files), size)]


def compose_pages(files: list, cfg: dict) -> list[Image.Image]:
    chunks = split_batches(files, cfg)
    pages, idx = [], 0
    for no, chunk in enumerate(chunks, 1):
        pages.append(compose_page(chunk, cfg, idx, no, len(chunks)))
        idx += len(chunk)
    return pages


def save_outputs(pages: list[Image.Image], cfg: dict, tag: str = "") -> tuple[list[Path], Path]:
    out = ROOT / cfg["out"]
    out.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    base = "payment_sheet_%s_%s" % (tag, stamp) if tag else "payment_sheet_%s" % stamp
    pngs = []
    for i, page in enumerate(pages, 1):
        png = out / (base + "_p%d.png" % i)
        page.save(png)
        pngs.append(png)
    pdf = out / (base + ".pdf")
    # save_all + append_images 输出单个多页 PDF；resolution 决定物理纸张尺寸
    pages[0].save(pdf, "PDF", resolution=int(cfg["dpi"]),
                  save_all=True, append_images=pages[1:])
    return pngs, pdf


# ---------------------------------------------------------------- 打印与记录

def printer_state(name: str) -> str | None:
    """检查打印机是否可用。返回 ok / missing / offline；无法判断时返回 None。"""
    if not name:
        return None
    try:
        import win32print
    except ImportError:
        return None
    try:
        flags = win32print.PRINTER_ENUM_LOCAL | win32print.PRINTER_ENUM_CONNECTIONS
        names = [p[2] for p in win32print.EnumPrinters(flags)]
        if name not in names:
            return "missing"
        h = win32print.OpenPrinter(name)
        try:
            st = win32print.GetPrinter(h, 2)["Status"]
        finally:
            win32print.ClosePrinter(h)
        return "offline" if st & (0x1 | 0x2 | 0x8 | 0x10 | 0x80) else "ok"
    except Exception:
        return None


def send_to_printer(png: Path, pdf: Path, cfg: dict) -> str:
    """返回 sumatra（已静默打印）/ manual（已打开 PDF 等待人工确认）/ failed。"""
    exe = str(cfg.get("sumatra_path") or "").strip()
    if exe and Path(exe).exists():
        try:
            subprocess.run([exe, "-silent", "-print-to", cfg["printer"],
                            "-print-settings", "%dx" % int(cfg["copies"]), str(pdf)], check=True)
            return "sumatra"
        except Exception as exc:
            # 打印失败绝不能让流程中断，否则原图不归档，监听会反复重试出纸。
            print("静默打印失败：%s" % exc)
            print("PDF 已保留，可用 --print-pdf %s 补打。" % pdf.name)
            return "failed"
    print("未配置 SumatraPDF：已打开 PDF，请在阅读器里点打印（纸张 A4 / 实际大小 / 1 页）。")
    print("如需无人值守静默打印，安装 SumatraPDF 后把路径填进 config.json 的 sumatra_path。")
    if hasattr(os, "startfile"):
        os.startfile(str(pdf))
    return "manual"


def log_history(cfg: dict, files: list, pdf: Path, backend: str, pages: int = 1) -> None:
    out = ROOT / cfg["out"]
    out.mkdir(parents=True, exist_ok=True)
    rec = {
        "time": datetime.now().isoformat(timespec="seconds"),
        "files": [Path(p).name for p in files],
        "count": len(files),
        "pages": pages,
        "pdf": pdf.name,
        "printed": backend == "sumatra",
        "printer": cfg["printer"] if backend == "sumatra" else None,
        "backend": backend,
    }
    with (out / "history.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, ensure_ascii=False) + "\n")


def render_batch(files: list, cfg: dict, do_print: bool, tag: str = "") -> tuple[Path, int]:
    """把一批图片渲染成多页 PDF 并按需打印。不移动源文件。"""
    files = [Path(p) for p in files]
    pages = compose_pages(files, cfg)
    pngs, pdf = save_outputs(pages, cfg, tag)
    if do_print:
        pstate = printer_state(str(cfg.get("printer") or "").strip())
        if pstate == "missing":
            print("打印机 %s 未安装/未连接：已跳过打印，PDF 照常生成。" % cfg["printer"])
            backend = "skipped"
        else:
            if pstate == "offline":
                print("警告：打印机 %s 当前报告离线，静默打印可能失败。" % cfg["printer"])
            backend = send_to_printer(pngs[0], pdf, cfg)
    else:
        backend = "none"
    log_history(cfg, files, pdf, backend, pages=len(pages))
    state = {"sumatra": "已静默打印到 " + str(cfg["printer"]),
             "manual": "已打开 PDF，待人工确认打印",
             "skipped": "打印机未连接，已跳过（PDF 已生成）",
             "failed": "打印失败，PDF 已保留待补打",
             "none": "未打印 (dry-run)"}[backend]
    print("已生成: %s (%d 张 -> %d 页, %d x %d px @%sdpi)" %
          (pdf.name, len(files), len(pages), pages[0].width, pages[0].height, cfg["dpi"]))
    print("每页预览: %s" % ", ".join(p.name for p in pngs))
    print("来源  : %s" % ", ".join(p.name for p in files))
    print("打印  : %s" % state)
    return pdf, len(pages)


def settle(files: list, cfg: dict, do_print: bool, tag: str = "",
           allow_single: bool = False) -> tuple[Path, int] | None:
    """结算一个批次：先把文件移出 inbox（原子性，绝不重复出纸），再渲染，最后归档。"""
    files = [Path(p) for p in files]
    if not files:
        return None
    min_n = int(cfg.get("min_batch_size", 2))
    if len(files) < min_n and not allow_single:
        return None
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:-3]
    work = ROOT / "processing" / stamp
    work.mkdir(parents=True, exist_ok=True)
    moved = []
    for p in files:
        q = work / p.name
        shutil.move(str(p), str(q))
        moved.append(q)
    try:
        return render_batch(moved, cfg, do_print, tag)
    finally:
        done = ROOT / cfg["done"] / stamp
        done.mkdir(parents=True, exist_ok=True)
        for q in moved:
            if q.exists():
                shutil.move(str(q), str(done / q.name))
        try:
            work.rmdir()
        except OSError:
            pass


# ---------------------------------------------------------------- 批次判定

def pending_files(cfg: dict) -> list[Path]:
    inbox = ROOT / cfg["inbox"]
    inbox.mkdir(parents=True, exist_ok=True)
    files = [p for p in inbox.iterdir() if p.is_file() and p.suffix.lower() in EXTS]
    key = (lambda p: p.stat().st_mtime) if cfg.get("sort_by") == "mtime" else (lambda p: p.name.lower())
    return sorted(files, key=key)


def files_are_stable(files: list[Path], wait: float = 0.4) -> bool:
    """避免读到还在下载/写入中的半张图。"""
    before = [(p, p.stat().st_size) for p in files]
    time.sleep(wait)
    for p, size in before:
        if size <= 0 or not p.exists() or p.stat().st_size != size:
            return False
    return True


def flush_flag(cfg: dict) -> Path:
    return ROOT / cfg["out"] / "flush.flag"


# ---------------------------------------------------------------- 入口

def main() -> int:
    ap = argparse.ArgumentParser(description="付款截图一张 A4 左右各一张，合成多页 A4 PDF")
    ap.add_argument("--print", dest="do_print", action="store_true", help="生成后打印")
    ap.add_argument("--no-print", action="store_true", help="强制不出纸（覆盖 auto_print，测试用）")
    ap.add_argument("--watch", action="store_true", help="监听上传目录，按批结算")
    ap.add_argument("--demo", action="store_true", help="用中性占位图验证版式")
    ap.add_argument("--demo-count", type=int, default=2, help="demo 张数（验证每页 2 张的版式）")
    ap.add_argument("--files", nargs="*", help="直接指定任意张图片路径")
    ap.add_argument("--print-pdf", metavar="PDF", help="打印 out/ 里已生成的某份 PDF")
    ap.add_argument("--print-latest", action="store_true", help="打印/打开最近一份 PDF")
    ap.add_argument("--list-printers", action="store_true", help="列出系统打印机")
    args = ap.parse_args()
    cfg = load_config()

    if args.list_printers:
        r = run_ps(PS_LIST)
        print(r.stdout.strip())
        return 0

    if args.demo:
        demo = make_demo(ROOT / "demo", max(1, args.demo_count))
        render_batch(demo, cfg, False, tag="demo")
        print("说明: demo 用的是中性占位图，不是真实付款凭证；demo 永不打印。")
        return 0

    out = ROOT / cfg["out"]
    if args.print_pdf or args.print_latest:
        pdf = None
        if args.print_pdf:
            t = Path(args.print_pdf)
            cands = [t] if t.is_absolute() else [ROOT / t, out / t]
            pdf = next((p for p in cands if p.is_file()), None)
        else:
            pdfs = sorted(out.glob("payment_sheet*.pdf"),
                          key=lambda p: p.stat().st_mtime, reverse=True)
            pdf = pdfs[0] if pdfs else None
        if not pdf:
            print("找不到要打印的 PDF：%s" % (args.print_pdf or "out/ 里还没有 PDF"))
            return 1
        pname = str(cfg.get("printer") or "").strip()
        pstate = printer_state(pname)
        if pstate == "missing":
            print("打印机 %s 未安装/未连接，无法打印。连好后重试。" % pname)
            print("PDF 已就绪：%s" % pdf)
            return 2
        exe = str(cfg.get("sumatra_path") or "").strip()
        if exe and Path(exe).exists():
            if pstate == "offline":
                print("警告：打印机报告离线，仍尝试提交打印任务。")
            subprocess.run([exe, "-silent", "-print-to", pname,
                            "-print-settings", "%dx" % int(cfg["copies"]), str(pdf)], check=True)
            log_history(cfg, [], pdf, "sumatra")   # 出纸不可撤销，必须留痕
            print("已静默打印到 %s：%s" % (pname, pdf.name))
        else:
            print("未配置 SumatraPDF：打开 %s，请在阅读器里点打印（A4 / 实际大小 / 1 页）。" % pdf.name)
            if hasattr(os, "startfile"):
                os.startfile(str(pdf))
        return 0

    if args.files:
        files = [Path(p).resolve() for p in args.files]
        missing = [p for p in files if not p.is_file()]
        if missing:
            print("找不到图片：%s" % ", ".join(str(p) for p in missing))
            return 1
        do_print = (not args.no_print) and (args.do_print or bool(cfg.get("auto_print")))
        render_batch(files, cfg, do_print, tag="manual")
        return 0

    if args.watch:
        auto0 = bool(cfg.get("auto_settle", False))
        mode0 = ("空闲 %s 秒自动结算" % cfg.get("idle_seconds", 12)) if auto0 \
            else "手动结算（点【立即结算并打印】）"
        print("正在监听 %s ：%s；一张 A4 左右各一张，每页 %s 张。" %
              (ROOT / cfg["inbox"], mode0, cfg.get("batch_size", 2)))
        print("config.json 每轮重新读取：改 auto_print / auto_settle 无需重启")
        print("Ctrl+C 停止")
        while True:
            try:
                cfg = load_config()
                do_print = (not args.no_print) and (args.do_print or bool(cfg.get("auto_print")))
                forced = flush_flag(cfg).exists()
                if forced:
                    try:
                        flush_flag(cfg).unlink()
                    except OSError:
                        pass
                files = pending_files(cfg)
                if files:
                    min_n = int(cfg.get("min_batch_size", 2))
                    auto = bool(cfg.get("auto_settle", False))
                    idle = time.time() - max(p.stat().st_mtime for p in files)
                    # 默认只在收到结算信号时处理一批；auto_settle=true 才恢复空闲计时
                    ready = bool(forced) or (auto and idle >= float(cfg.get("idle_seconds", 12))
                                             and len(files) >= min_n)
                    if ready and files_are_stable(files):
                        result = settle(files, cfg, do_print, allow_single=bool(forced))
                        if result:
                            print("批次完成：%d 张 -> %d 页" % (len(files), result[1]))
                time.sleep(float(cfg["poll_seconds"]))
            except KeyboardInterrupt:
                print("已停止")
                return 0
            except Exception as exc:
                print("本轮失败: %s" % exc, file=sys.stderr)
                time.sleep(float(cfg.get("poll_seconds", 2)))

    print("用法：python merge_print.py --watch （或 --help 查看全部参数）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
