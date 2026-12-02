"""本地采集服务：静态托管采集页 + 接收上传。

仅在需要"写完即落盘"时使用；采集页本身不依赖本服务，可直接以本地文件打开。

    python -m hwcapture.serve                    # 启动并列出所有可用地址
    python -m hwcapture.serve --list-urls        # 只打印地址，不启动
    python -m hwcapture.serve --allow-firewall   # 尝试放行本端口（需管理员）

只依赖标准库。注意：不要用 ``python -m http.server`` 代替，那个收不了 POST。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import socket
import subprocess
import sys
import threading
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP_DIR = os.path.join(ROOT, "web")
SAVE_DIR = os.path.join(ROOT, "var", "captures")
MAX_BODY = 8 * 1024 * 1024
INDEX_NAME = ".index.json"
_index_lock = threading.Lock()


# ----------------------------------------------------------------------
# 内容去重
# ----------------------------------------------------------------------

def _content_key(doc: dict) -> str:
    """只对内容取哈希：canvas / prompt / strokes。

    session.id 与 meta.exported_at 每次导出都会变，不能参与哈希，
    否则同一页重复发送会被当成新内容。
    """
    core = {
        "canvas": doc.get("canvas"),
        "prompt": doc.get("prompt"),
        "strokes": doc.get("strokes"),
    }
    blob = json.dumps(core, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


def _load_index() -> dict:
    path = os.path.join(SAVE_DIR, INDEX_NAME)
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _save_index(index: dict) -> None:
    path = os.path.join(SAVE_DIR, INDEX_NAME)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(index, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


# ----------------------------------------------------------------------
# 地址探测
# ----------------------------------------------------------------------

def local_ips() -> list[str]:
    """返回本机可用于局域网访问的 IPv4 地址（不含回环与链路本地）。"""
    ips: set[str] = set()

    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.add(info[4][0])
    except OSError:
        pass

    # 默认路由出口地址：能拿到"当前真正在用的那块网卡"
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))          # UDP 不会真正发包
        ips.add(s.getsockname()[0])
        s.close()
    except OSError:
        pass

    return sorted(i for i in ips
                  if not i.startswith("127.") and not i.startswith("169.254."))


def primary_ip() -> str:
    """默认路由出口地址，通常是平板最该先试的那一个。"""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except OSError:
        return ""


def print_urls(port: int) -> None:
    print(f"采集页（本机）  http://127.0.0.1:{port}/")
    ips = local_ips()
    if not ips:
        print("未探测到局域网地址；平板请使用本地文件方式（见 docs/transport.md）")
        return

    main = primary_ip()
    if main in ips:
        ips = [main] + [i for i in ips if i != main]

    print("平板可尝试（按顺序）：")
    for idx, ip in enumerate(ips, 1):
        notes = []
        if ip == main:
            notes.append("当前主网卡")
        if ip.startswith("192.168.137."):
            notes.append("电脑移动热点")
        elif ip.startswith("192.168.42."):
            notes.append("USB 网络共享")
        elif ip.startswith(("192.168.43.", "172.20.10.")):
            notes.append("手机热点")
        elif ip.startswith(("192.168.56.", "192.168.99.", "10.0.2.")):
            notes.append("虚拟网卡，通常不可用")
        suffix = ("  ← " + "、".join(notes)) if notes else ""
        print(f"  {idx}. http://{ip}:{port}/{suffix}")

    print("若平板打不开，先用 `--allow-firewall` 放行端口；仍不行请改用本地文件方式。")


def allow_firewall(port: int) -> bool:
    """添加一条入站放行规则。需管理员权限，失败时打印手动命令。"""
    rule = f"hwcapture {port}"
    cmd = ["netsh", "advfirewall", "firewall", "add", "rule",
           f"name={rule}", "dir=in", "action=allow",
           "protocol=TCP", f"localport={port}", "profile=any"]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True)
    except OSError as exc:
        print(f"无法调用 netsh：{exc}")
        return False
    if r.returncode == 0:
        print(f"已添加防火墙规则「{rule}」，端口 {port} 入站放行。")
        return True
    print("添加防火墙规则失败（通常需要管理员权限）。请以管理员身份执行：")
    print(f'  netsh advfirewall firewall add rule name="{rule}" '
          f"dir=in action=allow protocol=TCP localport={port} profile=any")
    if r.stderr.strip():
        print(f"  错误信息：{r.stderr.strip()}")
    return False


# ----------------------------------------------------------------------
# HTTP
# ----------------------------------------------------------------------

def _safe_name(s: str) -> str:
    keep = "".join(c for c in str(s) if c.isalnum() or c in "-_.")
    return keep[:80] or time.strftime("%Y%m%dT%H%M%S")


class Handler(SimpleHTTPRequestHandler):
    server_version = "hwcapture/0.2"

    def __init__(self, *a, **kw):
        super().__init__(*a, directory=APP_DIR, **kw)

    def do_GET(self):  # noqa: N802
        if self.path.split("?")[0] == "/api/health":
            body = json.dumps({"ok": True, "app": "hwcapture"}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        super().do_GET()

    def do_POST(self):  # noqa: N802
        if self.path.split("?")[0] != "/api/capture":
            self.send_error(404, "not found")
            return

        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        if n <= 0 or n > MAX_BODY:
            self.send_error(413, "bad length")
            return

        raw = self.rfile.read(n)
        try:
            doc = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self.send_error(400, "invalid json")
            return

        if doc.get("schema") != "hwcapture.capture/v1":
            self.send_error(400, "unsupported schema")
            return
        if not doc.get("strokes"):
            self.send_error(400, "empty strokes")
            return

        os.makedirs(SAVE_DIR, exist_ok=True)
        key = _content_key(doc)
        rel_path = None
        deduped = False

        with _index_lock:
            index = _load_index()
            known = index.get(key)
            if known and os.path.exists(os.path.join(ROOT, known)):
                rel_path = known
                deduped = True
            else:
                sid = _safe_name((doc.get("session") or {}).get("id") or "")
                path = os.path.join(SAVE_DIR, sid + ".json")
                n_suffix = 1
                while os.path.exists(path):
                    n_suffix += 1
                    path = os.path.join(SAVE_DIR, f"{sid}_{n_suffix}.json")

                with open(path, "w", encoding="utf-8") as f:
                    json.dump(doc, f, ensure_ascii=False, indent=1)

                rel_path = os.path.relpath(path, ROOT).replace("\\", "/")
                index[key] = rel_path
                _save_index(index)

        body = json.dumps({
            "ok": True,
            "path": rel_path,
            "strokes": len(doc.get("strokes", [])),
            "deduped": deduped,
        }).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

        if deduped:
            print(f"[capture] 内容重复，已忽略（{rel_path}）", flush=True)
        else:
            print(f"[capture] {rel_path}  {len(doc.get('strokes', []))} 笔", flush=True)

    def end_headers(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def log_message(self, fmt, *args):  # 静音静态请求，只保留上传日志
        if "/api/" in (self.path or ""):
            super().log_message(fmt, *args)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--list-urls", action="store_true", help="只打印可用地址")
    ap.add_argument("--allow-firewall", action="store_true",
                    help="尝试放行本端口（需管理员权限）")
    args = ap.parse_args()

    if not os.path.isdir(APP_DIR):
        print(f"找不到采集页目录：{APP_DIR}")
        return 2

    if args.list_urls:
        print_urls(args.port)
        return 0

    if args.allow_firewall:
        allow_firewall(args.port)

    srv = ThreadingHTTPServer((args.host, args.port), Handler)
    print("=" * 56)
    print_urls(args.port)
    print("=" * 56)
    print(f"上传目录 {SAVE_DIR}")
    print("提示：采集页可直接以本地文件打开，本服务仅为可选的上传通道。")
    print("Ctrl+C 停止")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")
    finally:
        srv.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
