# -*- coding: utf-8 -*-
"""构建「付款截图打印 · 便携版」：项目代码 + 精简 Python + SumatraPDF。

用法（在当前电脑上，用已装 Pillow 的 Python 运行）:
    python tools/build_portable.py

产物:
    ../_portable_build/PaymentPrint_Portable/     解压即用的完整目录
    ../PaymentPrint_Portable.zip                  拷到另一台电脑的单个压缩包

打包内容不含任何真实付款截图 / 日志 / 历史记录，只带中性占位图示例。
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

APP_SRC = Path(__file__).resolve().parent.parent
WS = APP_SRC.parent
BUILD = WS / "_portable_build"
PKG_NAME = "PaymentPrint_Portable"
PKG = BUILD / PKG_NAME
ZIP = WS / "PaymentPrint_Portable.zip"
PY_SRC = Path(os.environ.get("WB_PY_HOME") or Path(sys.executable).resolve().parent)

if not (PY_SRC / "Lib" / "site-packages" / "PIL").is_dir():
    raise SystemExit("请用已安装 Pillow 的 Python 运行本脚本，或用 WB_PY_HOME 指定解释器目录")


def reset(path: Path) -> None:
    if path.exists():
        shutil.rmtree(path)
    path.mkdir(parents=True)


def copy_lib(src: Path, dst: Path) -> None:
    skip = {"site-packages", "__pycache__", "test", "tests", "idlelib",
            "tkinter", "ensurepip", "pydoc_data", "Demos", "scripts"}

    def ignore(_dir: str, names: list[str]) -> set[str]:
        return {n for n in names if n in skip or n.endswith((".pyc", ".pyo"))}

    shutil.copytree(src, dst, ignore=ignore)


def build_runtime() -> Path:
    rt = PKG / "runtime" / "python"
    rt.mkdir(parents=True)
    for name in ("python.exe", "pythonw.exe", "python3.dll", "python315.dll",
                 "python3t.dll", "vcruntime140.dll", "vcruntime140_1.dll", "LICENSE.txt"):
        p = PY_SRC / name
        if p.is_file():
            shutil.copy2(p, rt / name)

    copy_lib(PY_SRC / "DLLs", rt / "DLLs")
    copy_lib(PY_SRC / "Lib", rt / "Lib")

    sp_src = PY_SRC / "Lib" / "site-packages"
    sp = rt / "Lib" / "site-packages"
    sp.mkdir(parents=True, exist_ok=True)
    wanted = ["PIL", "win32", "pywin32_system32", "pip"]
    for pat in ("pillow-*.dist-info", "pywin32-*.dist-info", "pip-*.dist-info",
                "*.pth", "pywin32.version.txt"):
        wanted += [p.name for p in sp_src.glob(pat)]
    for name in dict.fromkeys(wanted):
        s = sp_src / name
        if not s.exists():
            continue
        if s.is_dir():
            def ignore(_dir: str, names: list[str]) -> set[str]:
                return {n for n in names if n == "__pycache__" or n.endswith((".pyc", ".pyo"))}
            shutil.copytree(s, sp / name, ignore=ignore)
        else:
            shutil.copy2(s, sp / name)

    # .pth 里有些行指向未打包的目录（如 pythonwin），留着会在每次启动时报 warning
    for pth in sp.glob("*.pth"):
        keep = []
        for line in pth.read_text(encoding="utf-8", errors="replace").splitlines():
            s = line.strip()
            if not s or s.startswith("#") or s.startswith("import ") or (sp / s).is_dir():
                keep.append(line)
        pth.write_text("\n".join(keep) + "\n", encoding="utf-8")

    # Windows 加载 win32print.pyd 时默认会搜索 exe 所在目录，双保险
    for dll in (sp / "pywin32_system32").glob("*.dll"):
        shutil.copy2(dll, rt / dll.name)
    return rt


def build_app() -> Path:
    app = PKG / "app"
    app.mkdir(parents=True)
    for name in ("merge_print.py", "bridge_server.py", "console.html", "start.bat"):
        shutil.copy2(APP_SRC / name, app / name)

    cfg = json.loads((APP_SRC / "config.json").read_text(encoding="utf-8"))
    cfg["printer"] = ""            # 新电脑打印机名字不同，必须在控制台里选
    cfg["auto_print"] = False      # 首次只出 PDF 不出纸，确认后再打开
    cfg["access_token"] = ""
    cfg["open_browser"] = True
    cfg["sumatra_path"] = "tools/SumatraPDF-3.6.1-64.exe"
    (app / "config.json").write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n",
                                     encoding="utf-8")

    tools = app / "tools"
    tools.mkdir()
    exe = APP_SRC / "tools" / "SumatraPDF-3.6.1-64.exe"
    shutil.copy2(exe, tools / exe.name)

    demo = app / "demo"
    demo.mkdir()
    for p in sorted((APP_SRC / "demo").iterdir()):
        if p.is_file():
            shutil.copy2(p, demo / p.name)

    for d in ("inbox", "out", "done", "discard", "processing"):
        (app / d).mkdir()

    bat = {
        "START.bat": '@echo off\r\nchcp 65001 >nul\r\ncd /d "%~dp0"\r\ncall "app\\start.bat"\r\n',
        "双击启动.bat": '@echo off\r\nchcp 65001 >nul\r\ncd /d "%~dp0"\r\ncall "app\\start.bat"\r\n',
    }
    for name, text in bat.items():
        (PKG / name).write_bytes(text.encode("utf-8"))
    (app / "list-printers.bat").write_bytes(
        ('@echo off\r\nchcp 65001 >nul\r\nset PYTHONIOENCODING=utf-8\r\n'
         'cd /d "%~dp0"\r\nset "PY=%~dp0..\\runtime\\python\\python.exe"\r\n'
         'if not exist "%PY%" set "PY=python"\r\n'
         'echo Printers on this computer:\r\n'
         '"%PY%" merge_print.py --list-printers\r\necho.\r\npause >nul\r\n').encode("utf-8"))
    return app


def copy_docs() -> None:
    docs = APP_SRC / "docs"
    if not docs.is_dir():
        raise SystemExit("缺少 docs/ 说明文档，请先生成")
    for p in sorted(docs.iterdir()):
        if not p.is_file():
            continue
        dst = PKG / p.name
        if p.suffix.lower() in (".md", ".markdown"):
            # 浏览器直接打开 Markdown 时靠 BOM 识别 UTF-8，否则中文会乱码
            dst.write_bytes(b"\xef\xbb\xbf" + p.read_bytes())
        else:
            shutil.copy2(p, dst)


def verify(rt: Path, app: Path) -> None:
    py = rt / "python.exe"
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    env["PATH"] = str(rt / "Lib" / "site-packages" / "pywin32_system32") + os.pathsep + env.get("PATH", "")
    code = ("import sys, PIL, win32print; "
            "print('python', sys.version.split()[0], '| Pillow', PIL.__version__, "
            "'| win32print OK | prefix', sys.prefix)")
    r = subprocess.run([str(py), "-c", code], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", env=env, cwd=str(app))
    if r.returncode != 0:
        raise SystemExit("便携 Python 自检失败：\n" + (r.stdout or "") + (r.stderr or ""))
    print("[自检] " + r.stdout.strip())

    r = subprocess.run([str(py), "-c",
                        "import merge_print as m; c=m.load_config(); "
                        "print('sumatra =', c['sumatra_path']); print('page =', c['page'])"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace",
                       env=env, cwd=str(app))
    if r.returncode != 0 or "SumatraPDF" not in r.stdout:
        raise SystemExit("SumatraPDF 相对路径解析失败：\n" + (r.stdout or "") + (r.stderr or ""))
    print("[自检] " + r.stdout.strip().replace("\n", " | "))


def make_zip() -> None:
    if ZIP.exists():
        ZIP.unlink()
    with zipfile.ZipFile(ZIP, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for p in sorted(PKG.rglob("*")):
            z.write(p, p.relative_to(BUILD).as_posix())
    print("[打包] %s  (%.1f MB)" % (ZIP.name, ZIP.stat().st_size / 1024 / 1024))


def main() -> int:
    reset(PKG)
    rt = build_runtime()
    app = build_app()
    copy_docs()
    verify(rt, app)
    make_zip()
    n = sum(1 for p in PKG.rglob("*") if p.is_file())
    size = sum(p.stat().st_size for p in PKG.rglob("*") if p.is_file()) / 1024 / 1024
    print("[完成] 目录 %s | %d 个文件 | %.1f MB (未压缩)" % (PKG, n, size))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
