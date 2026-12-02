"""把一次采集（或一个目录）与 CASIA 的采样分布对照。

两个用途：

1. **质检**：这一页采得像不像真实数据；
2. **标定**：多页汇总后给出推荐的 ``--dt-ms``，用于 ``capture_io`` 的 fixed 模式。

用法::

    python tools/compare_to_casia.py samples/example_capture.json
    python tools/compare_to_casia.py captures/ --glob "*.json"
    python tools/compare_to_casia.py captures/ --json
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import statistics
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from capture_io import CASIA_MEDIAN_STEP_NORM, page_metrics  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_REF = os.path.join(ROOT, "references", "casia_step_stats.json")


def _load_ref(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def _band(ref: dict, key: str) -> tuple:
    d = ref.get(key, {})
    return d.get("p5", 0.0), d.get("p50", 0.0), d.get("p95", 0.0)


def _verdict(ratio: float) -> str:
    if ratio == 0:
        return "无数据"
    if 0.6 <= ratio <= 1.6:
        return "对齐"
    if ratio <= 2.6:
        return "偏稀"
    return "过稀"


def report_one(path: str, ref: dict) -> dict:
    m = page_metrics(path)
    ratio = (m["step_norm_median"] / CASIA_MEDIAN_STEP_NORM) if m["step_norm_median"] else 0.0
    m["ratio"] = ratio
    m["verdict"] = _verdict(ratio)
    m["file"] = os.path.basename(path)
    return m


def print_table(rows: list, ref: dict) -> None:
    print(f"CASIA 参照：中位归一化步长 {ref['median_step_norm']}，"
          f"点/页中位 {ref['points_per_page']['p50']:.0f}，"
          f"笔画/页中位 {ref['strokes_per_page']['p50']:.0f}")
    print()
    head = f"{'文件':<28}{'笔画':>6}{'点数':>7}{'跨度':>8}{'步长/跨度':>11}{'比值':>8}  判定"
    print(head)
    print("-" * len(head) * 2)
    for r in rows:
        print(f"{r['file'][:26]:<28}{r['n_strokes']:>6}{r['n_points']:>7}"
              f"{r['span']:>8.1f}{r['step_norm_median']:>11.5f}"
              f"{r['ratio']:>8.2f}  {r['verdict']}")


def print_bands(ref: dict, rows: list) -> None:
    """把本次采集的中位数放进 CASIA 的 5%–95% 区间里看。"""
    if not rows:
        return
    med = statistics.median([r["step_norm_median"] for r in rows])
    lo, mid, hi = _band(ref, "step_norm")
    width = 46
    pos = 0.0 if hi <= lo else max(0.0, min(1.0, (med - lo) / (hi - lo)))
    bar = [" "] * width
    bar[int(pos * (width - 1))] = "▲"
    print()
    print("归一化步长（5%–95% 区间）")
    print(f"  {lo:.5f} [{''.join(bar)}] {hi:.5f}")
    print(f"          本次中位 {med:.5f}（CASIA 中位 {mid:.5f}）")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("path", help="capture.json 或目录")
    ap.add_argument("--ref", default=DEFAULT_REF)
    ap.add_argument("--glob", default="*.json")
    ap.add_argument("--json", action="store_true", help="输出机器可读结果")
    args = ap.parse_args()

    if not os.path.exists(args.ref):
        print(f"缺少参照文件 {args.ref}，先运行 tools/build_casia_reference.py", file=sys.stderr)
        return 2
    ref = _load_ref(args.ref)

    if os.path.isdir(args.path):
        files = sorted(glob.glob(os.path.join(args.path, args.glob)))
    else:
        files = [args.path]
    if not files:
        print("没有找到采集文件", file=sys.stderr)
        return 2

    rows = [report_one(p, ref) for p in files]
    rows = [r for r in rows if r["n_points"] > 0]
    if not rows:
        print("所有文件的笔画都为空", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps({"reference": ref.get("median_step_norm"), "pages": rows},
                         ensure_ascii=False, indent=2))
        return 0

    print_table(rows, ref)
    print_bands(ref, rows)

    dts = [r["suggested_dt_ms"] for r in rows if r["suggested_dt_ms"] > 0]
    if dts:
        print()
        print(f"推荐 --dt-ms = {statistics.median(dts):.2f}"
              f"（{len(dts)} 页，使中位归一化步长落到 {CASIA_MEDIAN_STEP_NORM}）")
        print("写进 tools/capture_io.py 的 DEFAULT_DT_MS，并在此记录改因。")

    if len(rows) == 1 and rows[0]["n_points"] < 2000:
        print()
        print("提示：单页点数偏少时，页级统计（点数/笔画数）不可与 CASIA 直接比较，只看步长。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
