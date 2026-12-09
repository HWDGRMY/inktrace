"""本地采集服务：静态托管采集页 + 接收上传。

仅在需要"写完即落盘"时使用；采集页本身不依赖本服务，可直接以本地文件打开。

    python -m inktrace.serve                    # 启动并列出所有可用地址
    python -m inktrace.serve --list-urls        # 只打印地址，不启动
    python -m inktrace.serve --allow-firewall   # 尝试放行本端口（需管理员）
    python -m inktrace.serve --tls              # HTTPS（自签证书，自动生成）
    python -m inktrace.serve --tls-ca           # HTTPS + 本地根证书签发（防冒充）
    python -m inktrace.serve --no-watch-network # 不监测网络变化

只依赖标准库。注意：不要用 ``python -m http.server`` 代替，那个收不了 POST。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import socket
import ssl
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP_DIR = os.path.join(ROOT, "web")
SAVE_DIR = os.path.join(ROOT, "var", "captures")
TLS_DIR = os.path.join(ROOT, "var", "tls")
TLS_CERT = os.path.join(TLS_DIR, "cert.pem")
TLS_KEY = os.path.join(TLS_DIR, "key.pem")
CA_CERT = os.path.join(TLS_DIR, "ca.crt")
CA_KEY = os.path.join(TLS_DIR, "ca.key")
CA_SERVER_CERT = os.path.join(TLS_DIR, "ca-server.crt")
CA_SERVER_KEY = os.path.join(TLS_DIR, "ca-server.key")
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


def print_urls(port: int, scheme: str = "http") -> None:
    print(f"采集页（本机）  {scheme}://127.0.0.1:{port}/")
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
        print(f"  {idx}. {scheme}://{ip}:{port}/{suffix}")

    print("若平板打不开，先用 `--allow-firewall` 放行端口；仍不行请改用本地文件方式。")


def _cert_sans() -> tuple[list[str], list[str]]:
    """证书的主题备用名：本机名与回环用 DNS/IP，其余为本机局域网 IPv4。"""
    dns = ["localhost"]
    ips = ["127.0.0.1"] + [ip for ip in local_ips() if ip != "127.0.0.1"]
    return dns, ips


def ensure_cert(cert_path: str = TLS_CERT, key_path: str = TLS_KEY) -> tuple[str, str]:
    """返回自签证书；不存在则生成一次，私钥只保留在本机。"""
    if os.path.exists(cert_path) and os.path.exists(key_path):
        return cert_path, key_path

    try:
        import ipaddress
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        from cryptography.x509.oid import NameOID
    except ImportError as exc:
        raise SystemExit(
            "启用 HTTPS 需要 cryptography，请先安装：pip install cryptography\n"
            f"（{exc}）"
        )

    os.makedirs(os.path.dirname(cert_path), exist_ok=True)
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    dns, ips = _cert_sans()

    subject = x509.Name([
        x509.NameAttribute(NameOID.COMMON_NAME, "inktrace-local"),
        x509.NameAttribute(NameOID.ORGANIZATION_NAME, "inktrace"),
    ])
    now = datetime.now(timezone.utc)
    san = [x509.DNSName(d) for d in dns]
    san += [x509.IPAddress(ipaddress.ip_address(i)) for i in ips]

    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=365))
        .add_extension(x509.SubjectAlternativeName(san), critical=False)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )

    with open(key_path, "wb") as f:
        f.write(key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ))
    with open(cert_path, "wb") as f:
        f.write(cert.public_bytes(serialization.Encoding.PEM))
    return cert_path, key_path


def cert_fingerprint(cert_path: str) -> str:
    """证书的 SHA-256 指纹，供用户在浏览器中核对。"""
    with open(cert_path, encoding="ascii") as f:
        der = ssl.PEM_cert_to_DER_cert(f.read())
    return hashlib.sha256(der).hexdigest()


def format_fingerprint(hexdigest: str) -> str:
    """把指纹排成四字符一组，便于人工逐段比对。"""
    up = hexdigest.upper()
    return " ".join(up[i:i + 4] for i in range(0, len(up), 4))


def ensure_ca(ca_cert: str = CA_CERT, ca_key: str = CA_KEY,
              srv_cert: str = CA_SERVER_CERT, srv_key: str = CA_SERVER_KEY) -> tuple[str, str]:
    """生成本地根证书，并用它签发服务器证书。

    平板安装一次根证书后，浏览器即可验证服务器身份，不再出现警告；
    中间人没有根证书私钥，无法伪造可被信任的证书。
    """
    try:
        import ipaddress
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
    except ImportError as exc:
        raise SystemExit(
            "启用 HTTPS 需要 cryptography，请先安装：pip install cryptography\n"
            f"（{exc}）"
        )

    os.makedirs(os.path.dirname(ca_cert), exist_ok=True)
    now = datetime.now(timezone.utc)

    # 1. 根证书
    if not (os.path.exists(ca_cert) and os.path.exists(ca_key)):
        ca_private = rsa.generate_private_key(public_exponent=65537, key_size=3072)
        ca_name = x509.Name([
            x509.NameAttribute(NameOID.COMMON_NAME, "InkTrace Local CA"),
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, "inktrace"),
        ])
        ca = (
            x509.CertificateBuilder()
            .subject_name(ca_name)
            .issuer_name(ca_name)
            .public_key(ca_private.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(minutes=5))
            .not_valid_after(now + timedelta(days=3650))
            .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
            .add_extension(x509.KeyUsage(
                digital_signature=True, content_commitment=False,
                key_encipherment=False, data_encipherment=False,
                key_agreement=False, key_cert_sign=True, crl_sign=True,
                encipher_only=False, decipher_only=False,
            ), critical=True)
            .sign(ca_private, hashes.SHA256())
        )
        with open(CA_KEY, "wb") as f:
            f.write(ca_private.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            ))
        with open(ca_cert, "wb") as f:
            f.write(ca.public_bytes(serialization.Encoding.PEM))

    with open(ca_cert, "rb") as f:
        ca_cert_obj = x509.load_pem_x509_certificate(f.read())
    with open(CA_KEY, "rb") as f:
        ca_private = serialization.load_pem_private_key(f.read(), password=None)

    # 2. 服务器证书（由根证书签发）
    if not (os.path.exists(srv_cert) and os.path.exists(srv_key)):
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        dns, ips = _cert_sans()
        san = [x509.DNSName(d) for d in dns]
        san += [x509.IPAddress(ipaddress.ip_address(i)) for i in ips]
        cert = (
            x509.CertificateBuilder()
            .subject_name(x509.Name([
                x509.NameAttribute(NameOID.COMMON_NAME, "inktrace-local"),
                x509.NameAttribute(NameOID.ORGANIZATION_NAME, "inktrace"),
            ]))
            .issuer_name(ca_cert_obj.subject)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(minutes=5))
            .not_valid_after(now + timedelta(days=365))
            .add_extension(x509.SubjectAlternativeName(san), critical=False)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .sign(ca_private, hashes.SHA256())
        )
        with open(srv_key, "wb") as f:
            f.write(key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            ))
        with open(srv_cert, "wb") as f:
            f.write(cert.public_bytes(serialization.Encoding.PEM))

    return srv_cert, srv_key


def allow_firewall(port: int) -> bool:
    """添加一条入站放行规则。需管理员权限，失败时打印手动命令。"""
    rule = f"inktrace {port}"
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
    server_version = "inktrace/0.2"

    def __init__(self, *a, **kw):
        super().__init__(*a, directory=APP_DIR, **kw)

    def do_GET(self):  # noqa: N802
        if self.path.split("?")[0] == "/api/ca":
            # 根证书是公开信息，提供下载便于在设备上安装
            if not os.path.exists(CA_CERT):
                self.send_error(404, "ca not generated; run with --tls-ca")
                return
            with open(CA_CERT, "rb") as f:
                data = f.read()
            self.send_response(200)
            self.send_header("Content-Type", "application/x-x509-ca-cert")
            self.send_header("Content-Disposition", 'attachment; filename="inktrace-ca.crt"')
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return

        if self.path.split("?")[0] == "/api/health":
            body = json.dumps({"ok": True, "app": "inktrace"}).encode()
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

        if doc.get("schema") != "inktrace.capture/v1":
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


class Server(ThreadingHTTPServer):
    """禁止端口复用：Windows 下允许复用会导致两个实例绑定同一端口。"""
    allow_reuse_address = False
    allow_reuse_port = False

    def handle_error(self, request, client_address):
        """客户端提前断开属于正常情况，不打印堆栈。"""
        exc = sys.exc_info()[1]
        if isinstance(exc, (ConnectionResetError, ConnectionAbortedError, BrokenPipeError)):
            return
        super().handle_error(request, client_address)


def _port_free(host: str, port: int) -> bool:
    """用普通套接字探测端口是否可绑定。"""
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        probe.bind((host, port))
        return True
    except OSError:
        return False
    finally:
        probe.close()


def bind_server(host: str, port: int, tries: int = 10) -> tuple[Server, int]:
    """绑定端口；若被占用，依次尝试后续端口并返回实际使用的端口。"""
    for p in range(port, port + tries):
        if not _port_free(host, p):
            print(f"端口 {p} 已被占用")
            continue
        try:
            return Server((host, p), Handler), p
        except OSError as exc:
            print(f"端口 {p} 绑定失败：{exc}")
    raise SystemExit(f"端口 {port}–{port + tries - 1} 均不可用，请用 --port 指定其他端口。")


def _make_server(host: str, port: int, use_tls: bool, use_ca: bool):
    """创建监听，返回 (server, 实际端口, 证书路径)。"""
    srv, actual = bind_server(host, port)
    fp_path = None
    if use_tls:
        if use_ca:
            cert_path, key_path = ensure_ca()
            fp_path = CA_SERVER_CERT
        else:
            cert_path, key_path = ensure_cert()
            fp_path = TLS_CERT
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(cert_path, key_path)
        srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
    return srv, actual, fp_path


def _refresh_cert_files(use_ca: bool) -> None:
    """网络变化后删除旧证书，重建时按新地址重新签发。"""
    targets = (CA_SERVER_CERT, CA_SERVER_KEY) if use_ca else (TLS_CERT, TLS_KEY)
    for p in targets:
        try:
            if os.path.exists(p):
                os.remove(p)
        except OSError:
            pass


def _print_tls_info(fp_path: str, use_ca: bool) -> None:
    print(f"证书 SHA-256  {format_fingerprint(cert_fingerprint(fp_path))}")
    if use_ca:
        print(f"根证书文件    {CA_CERT}")
        print(f"根证书指纹    {format_fingerprint(cert_fingerprint(CA_CERT))}")
        print("在设备上安装一次根证书后，浏览器不再警告，且能识别伪造证书。")
    else:
        print("自签证书会触发浏览器警告，确认指纹一致后选择继续访问。")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--list-urls", action="store_true", help="只打印可用地址")
    ap.add_argument("--allow-firewall", action="store_true",
                    help="尝试放行本端口（需管理员权限）")
    ap.add_argument("--tls", action="store_true",
                    help="启用 HTTPS（自签证书，首次运行自动生成）")
    ap.add_argument("--tls-ca", action="store_true",
                    help="启用 HTTPS，并由本地根证书签发（需在设备安装一次根证书）")
    ap.add_argument("--watch-network", dest="watch", action="store_true", default=True,
                    help="网络变化时自动重建监听并重新打印地址（默认开启）")
    ap.add_argument("--no-watch-network", dest="watch", action="store_false",
                    help="不监测网络变化")
    args = ap.parse_args()

    if not os.path.isdir(APP_DIR):
        print(f"找不到采集页目录：{APP_DIR}")
        return 2

    use_ca = args.tls_ca
    use_tls = args.tls or use_ca
    scheme = "https" if use_tls else "http"
    if args.list_urls:
        print_urls(args.port, scheme)
        return 0

    srv, port, fp_path = _make_server(args.host, args.port, use_tls, use_ca)
    if port != args.port:
        print(f"端口 {args.port} 已被占用，改用 {port}。")
        print(f"若平板打不开，需放行新端口：netsh advfirewall firewall add rule "
              f"name=inktrace_{port} dir=in action=allow protocol=TCP localport={port} profile=any")

    if args.allow_firewall:
        allow_firewall(port)

    def banner() -> None:
        print("=" * 56)
        print_urls(port, scheme)
        if use_tls and fp_path:
            _print_tls_info(fp_path, use_ca)
        print("=" * 56)

    banner()
    print(f"上传目录 {SAVE_DIR}")
    print("提示：采集页可直接以本地文件打开，本服务仅为可选的上传通道。")
    if args.watch:
        print("网络变化监测已开启：地址变化时会自动重建监听并重新打印地址。")
    print("Ctrl+C 停止")

    threading.Thread(target=srv.serve_forever, daemon=True).start()
    last_ips = tuple(sorted(local_ips()))
    try:
        while True:
            time.sleep(3)
            cur_ips = tuple(sorted(local_ips()))
            if cur_ips == last_ips:
                continue
            last_ips = cur_ips
            if not args.watch:
                print("检测到网络变化（监测已关闭，不重建监听）")
                continue
            print("\n检测到网络变化，重建监听……")
            try:
                srv.shutdown()
                srv.server_close()
            except OSError:
                pass
            _refresh_cert_files(use_ca)
            srv, port, fp_path = _make_server(args.host, port, use_tls, use_ca)
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            banner()
    except KeyboardInterrupt:
        print("\n已停止")
    finally:
        try:
            srv.shutdown()
        except OSError:
            pass
        srv.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
