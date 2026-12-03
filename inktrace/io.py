"""capture.json -> 与 casia-toolkit.load_wptt() 同构的字典。

职责只有两件：读 JSON、按时间重采样。**不做任何特征提取**。
特征属于下游模块，这个文件必须保持"只搬运、不变换语义"。

用法::

    from inktrace.io import load_capture
    cap = load_capture("a.json")   # 默认按目标步长对齐 CASIA 密度
    cap["strokes"]   # list[np.ndarray(n,2) float32]
    cap["lines"]     # list[{"stroke_indices": [...], "text": "..."}]
"""

from __future__ import annotations

import json
import os
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np

SCHEMA = "inktrace.capture/v1"

#: 默认重采样间隔（毫秒）。真机标定后可能调整，见 docs/data-contract.md §4.4。
DEFAULT_DT_MS = 3.0

#: CASIA 实测中位归一化步长（Δp / 页面跨度）。
#: 取自 data/reference/casia_step_stats.json 的 median_step_norm（120 页 / 118 万点）。
#: 改动此值等于改动数据分布，须同步更新参照文件与 docs/data-contract.md。
CASIA_MEDIAN_STEP_NORM = 0.00296

#: target_step 模式下 dt 的合理区间，防止病态数据算出荒谬值。
DT_CLAMP_MS = (0.5, 24.0)


# ----------------------------------------------------------------------
# 读取
# ----------------------------------------------------------------------

def _load_json(path: str) -> Dict:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def _stroke_series(stroke: Dict) -> Optional[np.ndarray]:
    """取出一笔的 (n, 3) = (x, y, t)，只保留 pen_state == 1 的点。"""
    pts = [[float(p[0]), float(p[1]), float(p[2])]
           for p in stroke.get("points", []) if int(p[3]) == 1]
    if len(pts) < 2:
        return None
    arr = np.asarray(pts, dtype=np.float64)
    # 时间必须单调；同刻多点时保留后者（浏览器偶发时钟回退）
    keep = np.concatenate([[True], np.diff(arr[:, 2]) >= 0])
    if keep.sum() < 2:
        return None
    return arr[keep]


def _median_interval(strokes: Sequence[np.ndarray]) -> float:
    """页面内相邻采样点的中位时间间隔（毫秒），即设备原生采样率。"""
    vals = []
    for a in strokes:
        dt = np.diff(a[:, 2])
        vals.extend(dt[dt > 0].tolist())
    return float(np.median(vals)) if vals else 16.0


def _page_span(strokes: Sequence[np.ndarray]) -> float:
    allp = np.vstack([a[:, :2] for a in strokes])
    lo, hi = allp.min(0), allp.max(0)
    return float(max(hi - lo))


def _median_speed(strokes: Sequence[np.ndarray]) -> float:
    """中位瞬时速度（逻辑单位 / ms），用于 target_step 模式。"""
    vals = []
    for a in strokes:
        d = np.linalg.norm(np.diff(a[:, :2], axis=0), axis=1)
        dt = np.diff(a[:, 2])
        ok = dt > 0
        if not np.any(ok):
            continue
        vals.extend((d[ok] / dt[ok]).tolist())
    return float(np.median(vals)) if vals else 1.0


# ----------------------------------------------------------------------
# 向心 Catmull-Rom 重采样
# ----------------------------------------------------------------------

_EPS = 1e-9


def _cr_point(p0, p1, p2, p3, u: float, alpha: float = 0.5):
    """向心 Catmull-Rom 在 [p1, p2] 段上取 u ∈ [0,1)。"""
    def knot(ti, a, b):
        return ti + max(float(np.linalg.norm(b - a)), _EPS) ** alpha

    t0 = 0.0
    t1 = knot(t0, p0, p1)
    t2 = knot(t1, p1, p2)
    t3 = knot(t2, p2, p3)
    tt = t1 + (t2 - t1) * u

    a1 = (t1 - tt) / (t1 - t0 + _EPS) * p0 + (tt - t0) / (t1 - t0 + _EPS) * p1
    a2 = (t2 - tt) / (t2 - t1 + _EPS) * p1 + (tt - t1) / (t2 - t1 + _EPS) * p2
    a3 = (t3 - tt) / (t3 - t2 + _EPS) * p2 + (tt - t2) / (t3 - t2 + _EPS) * p3

    b1 = (t2 - tt) / (t2 - t0 + _EPS) * a1 + (tt - t0) / (t2 - t0 + _EPS) * a2
    b2 = (t3 - tt) / (t3 - t1 + _EPS) * a2 + (tt - t1) / (t3 - t1 + _EPS) * a3

    return (t2 - tt) / (t2 - t1 + _EPS) * b1 + (tt - t1) / (t2 - t1 + _EPS) * b2


def _catmull_dense(arr: np.ndarray, sub: int = 8) -> Tuple[np.ndarray, np.ndarray]:
    """把原始点列加密成稠密折线，返回 (点 (m,2), 时间 (m,))。"""
    if len(arr) < 3:
        return arr[:, :2].copy(), arr[:, 2].copy()

    pts = [arr[0, :2]]
    ts = [arr[0, 2]]
    for i in range(len(arr) - 1):
        p0 = arr[max(i - 1, 0), :2]
        p1 = arr[i, :2]
        p2 = arr[i + 1, :2]
        p3 = arr[min(i + 2, len(arr) - 1), :2]
        for u in np.linspace(0.0, 1.0, sub, endpoint=False)[1:]:
            pts.append(_cr_point(p0, p1, p2, p3, float(u)))
            ts.append(arr[i, 2] + (arr[i + 1, 2] - arr[i, 2]) * float(u))
    pts.append(arr[-1, :2])
    ts.append(arr[-1, 2])
    return np.asarray(pts, dtype=np.float64), np.asarray(ts, dtype=np.float64)


def resample_stroke(arr: np.ndarray, dt_ms: float) -> np.ndarray:
    """按固定时间间隔重采样一笔，返回 (m, 2) float32。

    不能按弧长重采样：那会把速度通道抹成常数，动态分支直接失效。
    也不能用直线插值：段内方向恒定会让转角通道塌缩为 0，分布与 CASIA 不符。
    """
    if len(arr) < 2:
        return arr[:, :2].astype(np.float32)

    dense, dts = _catmull_dense(arr)
    order = np.concatenate([[True], np.diff(dts) > 0])
    dense, dts = dense[order], dts[order]
    if len(dts) < 2:
        return arr[:, :2].astype(np.float32)

    if dts[-1] - dts[0] < dt_ms:
        return np.asarray([dense[0], dense[-1]], dtype=np.float32)

    tq = np.arange(dts[0], dts[-1], dt_ms)
    if len(tq) < 2:
        tq = np.asarray([dts[0], dts[-1]])
    x = np.interp(tq, dts, dense[:, 0])
    y = np.interp(tq, dts, dense[:, 1])
    return np.stack([x, y], axis=1).astype(np.float32)


# ----------------------------------------------------------------------
# 主入口
# ----------------------------------------------------------------------

def load_capture(path: str,
                 resample: str = "target_step",
                 dt_ms: float = DEFAULT_DT_MS,
                 min_points: int = 2,
                 keep_meta: bool = True) -> Dict:
    """读取 capture.json，返回与 load_wptt() 逐键对齐的字典。

    Args:
        path: capture.json 路径。
        resample: ``"native"``（默认）| ``"fixed"`` | ``"none"`` | ``"target_step"``。
        dt_ms: fixed 模式的时间间隔（毫秒）。
        min_points: 少于该点数的笔画被丢弃（毛刺、误触）。
        keep_meta: 是否在返回值里附带 ``meta``（下游可忽略）。

    Returns:
        dict，键：format_code / illustration / code_type / code_length /
        data_type / sample_length / page_index / strokes / lines（+ meta）。
    """
    if resample not in ("native", "fixed", "none", "target_step"):
        raise ValueError(f"未知重采样模式: {resample}")

    doc = _load_json(path)
    schema = doc.get("schema")
    if schema != SCHEMA:
        raise ValueError(
            f"schema 不匹配：期望 {SCHEMA}，实际 {schema!r}（{os.path.basename(path)}）"
        )

    raw: List[Tuple[int, np.ndarray]] = []
    for stroke in doc.get("strokes", []):
        arr = _stroke_series(stroke)
        if arr is None or len(arr) < min_points:
            continue
        raw.append(arr)

    if not raw:
        strokes: List[np.ndarray] = []
    elif resample == "none":
        strokes = [a[:, :2].astype(np.float32) for a in raw]
    elif resample == "native":
        # 只把设备原生采样间隔统一，不凭空加密：保留真实书写速度
        dt = float(np.clip(_median_interval(raw), *DT_CLAMP_MS))
        strokes = [resample_stroke(a, dt) for a in raw]
    elif resample == "fixed":
        strokes = [resample_stroke(a, float(dt_ms)) for a in raw]
    else:  # target_step
        span = max(_page_span(raw), _EPS)
        v = max(_median_speed(raw), _EPS)
        dt = float(np.clip(CASIA_MEDIAN_STEP_NORM * span / v, *DT_CLAMP_MS))
        strokes = [resample_stroke(a, dt) for a in raw]

    lines = _build_lines(strokes, doc)

    out = {
        "format_code": "JSON",
        "illustration": "inktrace",
        "code_type": "GB",
        "code_length": 2,
        "data_type": "short",
        "sample_length": 0,
        "page_index": int(doc.get("page_index", 0) or 0),
        "strokes": strokes,
        "lines": lines,
    }
    if keep_meta:
        out["meta"] = {
            "source": os.path.abspath(path),
            "schema": doc.get("schema"),
            "resample": resample,
            "dt_ms": float(dt_ms) if resample == "fixed" else resample,
            "n_strokes_raw": len(doc.get("strokes", [])),
            "n_strokes_kept": len(strokes),
            "canvas": doc.get("canvas", {}),
            "session": doc.get("session", {}),
        }
    return out


def _build_lines(strokes: Sequence[np.ndarray], doc: Dict) -> List[Dict]:
    """全部笔画归为一行。

    wptt 的行记录只用来承载文本与笔画索引，下游（下游模块）并不使用，
    因此这里不做行分割，统一输出一行，文本取自 prompt.text。
    """
    text = (doc.get("prompt") or {}).get("text") or ""
    text = text.replace("\r", "").replace("\n", "")
    return [{"stroke_indices": list(range(len(strokes))), "text": text}]


def page_metrics(path: str, min_points: int = 2) -> Dict:
    """单页统计量，供质检与采样标定使用（不做重采样）。

    Returns:
        dict，含 ``n_strokes`` / ``n_points`` / ``span`` / ``step_median`` /
        ``step_norm_median`` / ``speed_median`` / ``duration_ms`` /
        ``suggested_dt_ms``。
    """
    doc = _load_json(path)
    raw: List[np.ndarray] = []
    for stroke in doc.get("strokes", []):
        arr = _stroke_series(stroke)
        if arr is None or len(arr) < min_points:
            continue
        raw.append(arr)

    empty = {
        "n_strokes": 0, "n_points": 0, "span": 0.0,
        "step_median": 0.0, "step_norm_median": 0.0,
        "speed_median": 0.0, "duration_ms": 0.0, "suggested_dt_ms": 0.0,
    }
    if not raw:
        return empty

    span = _page_span(raw)
    steps: List[float] = []
    speeds: List[float] = []
    for a in raw:
        d = np.linalg.norm(np.diff(a[:, :2], axis=0), axis=1)
        dt = np.diff(a[:, 2])
        moved = d > 0
        steps.extend(d[moved].tolist())
        ok = moved & (dt > 0)
        speeds.extend((d[ok] / dt[ok]).tolist())

    step_med = float(np.median(steps)) if steps else 0.0
    speed_med = float(np.median(speeds)) if speeds else 0.0
    return {
        "n_strokes": len(raw),
        "n_points": int(sum(len(a) for a in raw)),
        "span": span,
        "step_median": step_med,
        "step_norm_median": (step_med / span) if span > 0 else 0.0,
        "speed_median": speed_med,
        "duration_ms": float(max(a[-1, 2] for a in raw)),
        "suggested_dt_ms": (CASIA_MEDIAN_STEP_NORM * span / speed_med) if speed_med > 0 else 0.0,
    }


# ----------------------------------------------------------------------
# 自检
# ----------------------------------------------------------------------

def validate(path: str) -> List[str]:
    """检查一份 capture.json 是否满足 docs/data-contract.md §5。返回问题列表。"""
    problems: List[str] = []
    doc = _load_json(path)

    if doc.get("schema") != SCHEMA:
        problems.append(f"schema 应为 {SCHEMA}，实际 {doc.get('schema')!r}")

    for si, s in enumerate(doc.get("strokes", [])):
        pts = s.get("points", [])
        if len(pts) < 2:
            problems.append(f"strokes[{si}] 点数 {len(pts)} < 2")
            continue
        if int(pts[-1][3]) != 0:
            problems.append(f"strokes[{si}] 末点 pen_state != 0")
        ts = [float(p[2]) for p in pts]
        if any(b < a for a, b in zip(ts, ts[1:])):
            problems.append(f"strokes[{si}] 时间非单调")
        if not (0 <= int(s.get("line", 0)) < 10) and "line" in s:
            problems.append(f"strokes[{si}] line={s.get('line')} 越界")
        for p in pts:
            if not np.isfinite(p[0]) or not np.isfinite(p[1]):
                problems.append(f"strokes[{si}] 含 NaN/Inf")
                break
            if abs(p[0]) > 6553.5 or abs(p[1]) > 6553.5:
                problems.append(f"strokes[{si}] 坐标超出 .wptt 可表达范围")
                break
    return problems
