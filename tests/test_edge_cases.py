"""采集链路边界用例。

    python tests/test_edge_cases.py
"""

from __future__ import annotations

import json
import os
import sys
import tempfile

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "tools"))

from capture_io import SCHEMA, load_capture, page_metrics, validate  # noqa: E402
from capture_to_wptt import _quantize, write_wptt  # noqa: E402

CHECKS = []


def check(name):
    def deco(fn):
        CHECKS.append((name, fn))
        return fn
    return deco


def write_tmp(doc, name="c.json"):
    d = tempfile.mkdtemp(prefix="sa_edge_")
    p = os.path.join(d, name)
    with open(p, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False)
    return p


def base_doc(strokes, schema=SCHEMA):
    return {
        "schema": schema,
        "session": {"id": "t", "started_at": "2026-12-02T00:00:00+08:00", "duration_ms": 100},
        "canvas": {"logical_w": 620, "logical_h": 390},
        "prompt": {"text": "测试", "lines": ["测试"]},
        "strokes": strokes,
    }


@check("空 strokes 不崩，返回空列表")
def _empty(_):
    p = write_tmp(base_doc([]))
    cap = load_capture(p, resample="none")
    assert cap["strokes"] == []
    m = page_metrics(p)
    assert m["n_points"] == 0 and m["span"] == 0.0


@check("schema 不匹配直接报错")
def _bad_schema(_):
    p = write_tmp(base_doc([], schema="hwcapture.capture/v2"))
    try:
        load_capture(p)
    except ValueError as e:
        assert "schema" in str(e)
    else:
        raise AssertionError("应当抛 ValueError")


@check("单点笔画被丢弃")
def _single_point(_):
    strokes = [{"line": 0, "points": [[10, 10, 0, 1], [10, 10, 10, 0]]}]
    p = write_tmp(base_doc(strokes))
    cap = load_capture(p, resample="none")
    assert cap["strokes"] == [], cap["strokes"]


@check("负坐标写 .wptt 时报错而非静默截断")
def _negative(_):
    try:
        _quantize(np.array([[-1.0, 5.0], [2.0, 3.0]], dtype=np.float32))
    except ValueError as e:
        assert "负值" in str(e)
    else:
        raise AssertionError("应当抛 ValueError")


@check("超上限坐标写 .wptt 时报错")
def _too_big(_):
    try:
        _quantize(np.array([[7000.0, 5.0], [2.0, 3.0]], dtype=np.float32))
    except ValueError as e:
        assert "上限" in str(e)
    else:
        raise AssertionError("应当抛 ValueError")


@check("时间回退被丢弃，不破坏单调性")
def _time_backwards(_):
    strokes = [{"line": 0, "points": [
        [10, 10, 100, 1], [12, 10, 50, 1], [14, 10, 120, 1], [14, 10, 120, 0]]}]
    p = write_tmp(base_doc(strokes))
    cap = load_capture(p, resample="none")
    assert len(cap["strokes"]) == 1
    assert len(cap["strokes"][0]) == 2, cap["strokes"][0].tolist()


@check("零长度笔画不参与统计")
def _zero_length(_):
    strokes = [{"line": 0, "points": [[10, 10, 0, 1], [10, 10, 8, 1], [10, 10, 16, 0]]}]
    p = write_tmp(base_doc(strokes))
    m = page_metrics(p)
    assert m["n_points"] == 2
    assert m["step_median"] == 0.0


@check("正常页 page_metrics 给出可用标定量")
def _metrics(_):
    strokes = []
    for k in range(5):
        pts = []
        for i in range(12):
            pts.append([20 + k * 40 + i * 2.0, 30 + i * 0.5, i * 8, 1])
        pts.append([pts[-1][0], pts[-1][1], 12 * 8, 0])
        strokes.append({"line": 0, "points": pts})
    p = write_tmp(base_doc(strokes))
    m = page_metrics(p)
    assert m["n_strokes"] == 5 and m["n_points"] == 60
    assert m["span"] > 0 and m["step_norm_median"] > 0
    assert m["suggested_dt_ms"] > 0


@check("空页写 .wptt 产生 0 笔画文件（由 CLI 拦截，不在写库层抛错）")
def _write_empty(_):
    p = write_tmp(base_doc([]))
    cap = load_capture(p)
    out = os.path.join(tempfile.mkdtemp(), "empty.wptt")
    info = write_wptt(cap, out)
    assert info["strokes"] == 0 and os.path.exists(out)


@check("validate 能发现末点 pen_state 错误")
def _validate(_):
    strokes = [{"line": 0, "points": [[10, 10, 0, 1], [12, 10, 8, 1]]}]
    p = write_tmp(base_doc(strokes))
    problems = validate(p)
    assert any("pen_state" in x for x in problems), problems


def main() -> int:
    failed = 0
    for name, fn in CHECKS:
        try:
            fn(None)
            print(f"[ ok ] {name}")
        except AssertionError as e:
            failed += 1
            print(f"[FAIL] {name}\n       {e}")
        except Exception as e:  # noqa: BLE001
            failed += 1
            print(f"[ERR ] {name}\n       {type(e).__name__}: {e}")

    print(f"\n结果：{len(CHECKS) - failed} 项通过，{failed} 项失败（{len(CHECKS)} 项检查）")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
