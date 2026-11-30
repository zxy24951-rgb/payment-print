# -*- coding: utf-8 -*-
"""把 ZIP 解压到「模拟的新电脑」路径，端到端验证便携包（全程 dry-run，绝不出纸）。

用法: python tools/verify_portable.py
成功会自动清理测试目录；失败则保留现场便于排查。
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
import zipfile
from pathlib import Path

WS = Path(__file__).resolve().parents[2]
ZIP = WS / "PaymentPrint_Portable.zip"
TEST_ROOT = WS / "_deploy_test" / "另一台电脑"
PKG = TEST_ROOT / "PaymentPrint_Portable"
PORT = 8791
BASE = "http://127.0.0.1:%d" % PORT


def req(path: str, data: dict | None = None):
    body = None if data is None else json.dumps(data).encode("utf-8")
    method = "POST" if data is not None else "GET"
    r = urllib.request.Request(BASE + path, data=body, method=method,
                               headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(r, timeout=8) as resp:
        return resp.status, resp.read().decode("utf-8", "replace")


def main() -> int:
    if not ZIP.is_file():
        raise SystemExit("找不到 %s，请先运行 build_portable.py" % ZIP)
    if TEST_ROOT.exists():
        shutil.rmtree(TEST_ROOT)
    TEST_ROOT.mkdir(parents=True)
    with zipfile.ZipFile(ZIP) as z:
        names = z.namelist()
        z.extractall(TEST_ROOT)

    forbidden = [n for n in names if n.endswith(("history.jsonl", "uploads.jsonl", "service.log"))]
    if forbidden:
        raise SystemExit("ZIP 里混入了历史/日志文件：%s" % forbidden)

    py = PKG / "runtime" / "python" / "python.exe"
    app = PKG / "app"
    if not py.is_file() or not (app / "bridge_server.py").is_file():
        raise SystemExit("解压后目录结构不对")

    leftovers = [p for d in ("done", "out", "inbox", "discard")
                 for p in (app / d).rglob("*") if p.is_file()]
    if leftovers:
        raise SystemExit("包里混入了真实数据：%s" % [p.name for p in leftovers[:5]])
    print("[1/6] 解压到新路径 OK；done/out/inbox/discard 均为空，无历史付款数据")

    cfgp = app / "config.json"
    cfg = json.loads(cfgp.read_text(encoding="utf-8"))
    cfg["bridge_port"] = PORT
    cfg["open_browser"] = False
    cfg["auto_print"] = False
    cfgp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")

    env = dict(os.environ, PYTHONIOENCODING="utf-8", WB_NO_BROWSER="1")
    env["PATH"] = (str(PKG / "runtime" / "python" / "Lib" / "site-packages" / "pywin32_system32")
                   + os.pathsep + env.get("PATH", ""))

    r = subprocess.run([str(py), "merge_print.py", "--demo", "--demo-count", "3"],
                       cwd=str(app), env=env, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    if r.returncode or "3508 x 2480" not in r.stdout:
        raise SystemExit("demo 拼版失败：\n" + (r.stdout or "") + (r.stderr or ""))
    print("[2/6] 包内 Python 拼版 OK：3 张 -> 2 页，3508x2480 横向 A4，未打印")

    logf = (TEST_ROOT / "server_stdout.txt").open("w", encoding="utf-8")
    proc = subprocess.Popen([str(py), "-u", "bridge_server.py"], cwd=str(app), env=env,
                            stdout=logf, stderr=subprocess.STDOUT)
    ok = False
    try:
        state = None
        for _ in range(40):
            try:
                _, txt = req("/api/state")
                state = json.loads(txt)
                break
            except Exception:
                time.sleep(0.5)
        if not state:
            raise SystemExit("控制台服务未启动，详见 %s" % (TEST_ROOT / "server_stdout.txt"))
        assert state["watcher_alive"], "拼版进程未存活"
        assert state["sumatra_ready"], "SumatraPDF 相对路径未解析成功"
        assert state["page"] == "A4_LANDSCAPE", "版式不是横向"
        assert not state["auto_print"], "测试包不该自动出纸"
        print("[3/6] 控制台服务 OK：拼版进程存活 / SumatraPDF 就绪 / 横向版式 / 自动出纸关闭")

        code, html = req("/")
        code2, up = req("/upload")
        if code != 200 or code2 != 200 or "付款截图" not in html:
            raise SystemExit("页面异常：console=%s upload=%s" % (code, code2))
        print("[4/6] 控制台页与手机上传页均返回 200")

        for name in ("DEMO_01.png", "DEMO_02.png"):
            shutil.copy2(app / "demo" / name, app / "inbox" / ("新电脑_" + name))
        _, txt = req("/api/state")
        if json.loads(txt)["inbox"] != 2:
            raise SystemExit("待处理张数不对")
        req("/flush", {})
        pdfs = []
        for _ in range(40):
            time.sleep(0.5)
            pdfs = [p for p in (app / "out").glob("payment_sheet_*.pdf")
                    if "demo" not in p.name.lower()]
            if pdfs:
                break
        if not pdfs:
            raise SystemExit("结算后未生成 PDF")
        if list((app / "inbox").glob("*.png")):
            raise SystemExit("结算后 inbox 未清空")
        print("[5/6] 上传 2 张 -> 手动结算 -> 生成 %s（dry-run 未出纸），inbox 已清空"
              % pdfs[0].name)

        try:
            req("/api/shutdown", {})
        except Exception:
            pass
        proc.wait(timeout=15)
        print("[6/6] 服务已正常停止，无残留进程")
        ok = True
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
        logf.close()

    if ok:
        shutil.rmtree(TEST_ROOT.parent, ignore_errors=True)
        print("[完成] 便携包端到端验证通过，测试目录已清理")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
