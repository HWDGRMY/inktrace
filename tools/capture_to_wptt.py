"""capture.json -> .wptt（供 casia-toolkit 的 load_wptt 直接读取）。

用法::

    python tools/capture_to_wptt.py samples/example_capture.json out.wptt
    python tools/capture_to_wptt.py a.json out.wptt --resample none
"""

from __future__ import annotations

import argparse
import os
import struct
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from capture_io import load_capture  # noqa: E402

COORD_SCALE = 10.0          # .wptt 以 ×10 的整数存储
COORD_MAX = 65535
ILLUSTRATION = b"hwcapture"


def _quantize(stroke: np.ndarray) -> np.ndarray:
    q = np.rint(stroke.astype(np.float64) * COORD_SCALE)
    if not np.isfinite(q).all():
        raise ValueError("坐标含 NaN/Inf，无法写入 .wptt")
    if q.min() < 0:
        raise ValueError(
            f"坐标出现负值（最小 {q.min() / COORD_SCALE:.2f}）："
            ".wptt 只能表达非负坐标，请先在采集端平移到原点"
        )
    if q.max() > COORD_MAX:
        raise ValueError(
            f"坐标超出 .wptt 上限（{q.max() / COORD_SCALE:.2f} > {COORD_MAX / COORD_SCALE:.1f}）"
        )
    return q.astype("<u2")


def _gbk_tag(ch: str) -> bytes:
    """一个字符 -> 2 字节标签。半角补 \\x00，不可编码用 '?' 兜底。"""
    try:
        b = ch.encode("gbk")
    except UnicodeEncodeError:
        b = b"?"
    if len(b) == 1:
        b = b + b"\x00"
    elif len(b) != 2:
        b = b"?"
    return b


def write_wptt(cap: dict, out_path: str, page_index: int = 0) -> dict:
    """把 load_capture() 的结果写成 .wptt，返回统计信息。"""
    strokes = cap["strokes"]
    lines = cap["lines"]

    if len(strokes) > 65535:
        raise ValueError(f"笔画数 {len(strokes)} 超过 uint16 上限")

    headers: list[bytes] = []
    headers.append(struct.pack("<I", 54 + len(ILLUSTRATION) + 1))
    headers.append(b"WPTT" + b"\x00" * (8 - 4))
    headers.append(ILLUSTRATION + b"\x00")
    headers.append(b"GB".ljust(20, b"\x00"))
    headers.append(struct.pack("<H", 2))
    headers.append(b"short".ljust(20, b"\x00"))
    headers.append(struct.pack("<I", 0))            # sample_length，loader 不用
    headers.append(struct.pack("<I", int(page_index)))
    headers.append(struct.pack("<I", len(strokes)))

    body: list[bytes] = []
    n_points = 0
    for s in strokes:
        q = _quantize(s)
        if len(q) > 65535:
            raise ValueError(f"单笔点数 {len(q)} 超过 uint16 上限")
        body.append(struct.pack("<H", len(q)))
        body.append(q.tobytes())
        n_points += len(q)

    body.append(struct.pack("<H", len(lines)))
    n_chars = 0
    for ln in lines:
        idx = ln.get("stroke_indices", [])
        body.append(struct.pack("<H", len(idx)))
        if idx:
            body.append(np.asarray(idx, dtype="<u2").tobytes())
        text = ln.get("text", "") or ""
        body.append(struct.pack("<H", len(text)))
        for ch in text:
            body.append(_gbk_tag(ch))
        n_chars += len(text)

    with open(out_path, "wb") as f:
        for h in headers:
            f.write(h)
        for b in body:
            f.write(b)

    return {
        "path": os.path.abspath(out_path),
        "bytes": os.path.getsize(out_path),
        "strokes": len(strokes),
        "points": n_points,
        "lines": len(lines),
        "chars": n_chars,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="capture.json -> .wptt")
    ap.add_argument("capture", help="capture.json 路径")
    ap.add_argument("out", help="输出 .wptt 路径")
    ap.add_argument("--resample", default="native",
                    choices=["native", "fixed", "none", "target_step"])
    ap.add_argument("--dt-ms", type=float, default=3.0)
    args = ap.parse_args()

    cap = load_capture(args.capture, resample=args.resample, dt_ms=args.dt_ms)
    if not cap["strokes"]:
        print("没有可用笔画，未生成文件", file=sys.stderr)
        return 2

    info = write_wptt(cap, args.out)
    print("已写入 {path}".format(**info))
    print("  笔画 {strokes} · 点 {points} · 行 {lines} · 字 {chars} · {bytes} 字节".format(**info))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
