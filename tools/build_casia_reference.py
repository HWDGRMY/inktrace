"""从 CASIA-OLHWDB 原始 .wptt 生成采样参照统计。

`tools/compare_to_casia.py` 与采集页的「相对 CASIA」判据都依赖这里产出的常数。
只跑一次，结果提交进仓库；除非换了数据集，不要重复生成。

用法::

    python tools/build_casia_reference.py --raw <CASIA_RAW> \
        --out references/casia_step_stats.json --pages 120 --seed 0

依赖 casia-toolkit 的解析器；用环境变量 CASIA_TOOLKIT 指定其 src 目录。
"""

from __future__ import annotations

import argparse
import datetime as dt
import glob
import json
import os
import random
import sys

import numpy as np

def _load_wptt():
    toolkit = os.environ.get("CASIA_TOOLKIT", "")
    if not toolkit or not os.path.isdir(toolkit):
        raise SystemExit("请设置环境变量 CASIA_TOOLKIT 指向 casia-toolkit 的 src 目录")
    sys.path.insert(0, toolkit)
    from casia_utils.online.load_wptt import load_wptt  # noqa: F401
    return load_wptt


def _pct(a: np.ndarray, ps=(1, 5, 10, 25, 50, 75, 90, 95, 99)) -> dict:
    a = np.asarray(a, dtype=np.float64)
    if a.size == 0:
        return {f"p{k}": 0.0 for k in ps}
    return {f"p{k}": round(float(np.percentile(a, k)), 5) for k in ps}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw", required=True, help="包含 WPTT2.0/2.1/2.2 六个目录的根目录")
    ap.add_argument("--out", default="references/casia_step_stats.json")
    ap.add_argument("--pages", type=int, default=120)
    ap.add_argument("--seed", type=int, default=0)
    args = ap.parse_args()

    load_wptt = _load_wptt()
    files = sorted(glob.glob(os.path.join(args.raw, "WPTT2*", "*.wptt")))
    if not files:
        print(f"没有找到 .wptt：{args.raw}", file=sys.stderr)
        return 2

    random.seed(args.seed)
    sample = random.sample(files, min(args.pages, len(files)))

    steps, step_norm, pts_per_page, strokes_per_page = [], [], [], []
    chars_per_page, pts_per_char = [], []
    span, bbox_w, bbox_h, lines_per_page = [], [], [], []
    bad = 0

    for path in sample:
        try:
            d = load_wptt(path)
        except Exception:  # noqa: BLE001
            bad += 1
            continue

        allp, tot = [], 0
        for s in d["strokes"]:
            if len(s) < 2:
                continue
            allp.append(np.asarray(s, dtype=np.float64))
            tot += len(s)
        if not allp:
            continue

        A = np.vstack(allp)
        lo, hi = A.min(0), A.max(0)
        sp = float(max(hi - lo))
        span.append(sp)
        bbox_w.append(float(hi[0] - lo[0]))
        bbox_h.append(float(hi[1] - lo[1]))
        pts_per_page.append(tot)
        strokes_per_page.append(len(d["strokes"]))
        lines_per_page.append(len(d["lines"]))

        nc = sum(len(l["text"]) for l in d["lines"])
        chars_per_page.append(nc)
        if nc:
            pts_per_char.append(tot / nc)

        for s in allp:
            dd = np.linalg.norm(np.diff(s, axis=0), axis=1)
            dd = dd[dd > 0]
            if dd.size:
                steps.extend(dd.tolist())
                step_norm.extend((dd / sp).tolist())

    steps = np.asarray(steps)
    step_norm = np.asarray(step_norm)

    ref = {
        "name": "CASIA-OLHWDB 2.0-2.2 step statistics",
        "generated_at": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        "source": "CASIA-OLHWDB 2.0-2.2（原始 .wptt）",
        "n_files_total": len(files),
        "n_pages_sampled": len(span),
        "seed": args.seed,
        "n_points_total": int(steps.size),
        "bad_files": bad,
        "step": _pct(steps),
        "step_norm": _pct(step_norm),
        "points_per_page": _pct(pts_per_page),
        "strokes_per_page": _pct(strokes_per_page),
        "chars_per_page": _pct(chars_per_page),
        "points_per_char": _pct(pts_per_char),
        "lines_per_page": _pct(lines_per_page),
        "span": _pct(span),
        "bbox_w": _pct(bbox_w),
        "bbox_h": _pct(bbox_h),
        "median_step_norm": round(float(np.median(step_norm)), 5),
    }

    out = args.out if os.path.isabs(args.out) else os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), args.out)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        json.dump(ref, f, ensure_ascii=False, indent=2)

    print(f"已写入 {out}")
    print(f"  页数 {ref['n_pages_sampled']} / 点 {ref['n_points_total']} / 失败 {bad}")
    print(f"  中位归一化步长 = {ref['median_step_norm']}")
    print(f"  点/页 中位 {ref['points_per_page']['p50']} · 笔画/页 {ref['strokes_per_page']['p50']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
