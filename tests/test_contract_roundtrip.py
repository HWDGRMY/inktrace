"""契约往返自检：capture.json -> strokes -> .wptt -> casia-toolkit.load_wptt。

不依赖 pytest，直接运行：

    python tests/test_contract_roundtrip.py
    python tests/test_contract_roundtrip.py --emit-sample   # 顺带刷新样例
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

from capture_io import load_capture, validate, SCHEMA  # noqa: E402
from capture_to_wptt import write_wptt  # noqa: E402

CASIA_TOOLKIT = os.environ.get("CASIA_TOOLKIT", "")

PROMPT_LINES = ["床前明月光，疑是地上霜。", "举头望明月，低头思故乡。"]


# ----------------------------------------------------------------------
# 合成一份"有人写过"的采集数据
# ----------------------------------------------------------------------

def synth_capture() -> dict:
    rng = np.random.default_rng(7)
    strokes = []
    t = 0.0

    # 每行 6 笔，每笔 10~14 个点，模拟 60~120Hz 的设备采样
    for line in range(2):
        base_y = 28 + line * 33
        for k in range(6):
            n = int(rng.integers(10, 15))
            x0 = 20 + k * 96 + float(rng.normal(0, 1.5))
            y0 = base_y + float(rng.normal(0, 3))
            pts = []
            x, y = x0, y0
            for i in range(n):
                x += 4.0 + float(rng.normal(0, 0.6))
                y += float(rng.normal(0, 1.2))
                t += 8.0
                pts.append([round(x, 2), round(y, 2), int(t), 1])
            pts.append([pts[-1][0], pts[-1][1], int(t), 0])
            strokes.append({"points": pts})
            t += 40.0  # 抬笔间隔

    return {
        "schema": SCHEMA,
        "session": {
            "id": "20261202T223000-test",
            "started_at": "2026-12-02T22:30:00+08:00",
            "duration_ms": int(t),
            "device": {"pointer_type": "pen", "dpr": 2.0, "ua": "synthetic"},
        },
        "canvas": {
            "logical_w": 620, "logical_h": 390,
            "css_w": 1100, "css_h": 692,
            "line_count": 10, "line_pitch": 33, "first_line_y": 28,
        },
        "prompt": {"text": "\n".join(PROMPT_LINES),
                   "source": "preset", "chars": sum(len(x) for x in PROMPT_LINES)},
        "strokes": strokes,
        "meta": {"app": "hwcapture", "version": "0.1.0", "synthetic": True},
    }


# ----------------------------------------------------------------------
# 断言
# ----------------------------------------------------------------------

CHECKS = []


def check(name: str):
    def deco(fn):
        CHECKS.append((name, fn))
        return fn
    return deco


@check("schema 与必填键")
def _check_schema(ctx):
    assert ctx["doc"]["schema"] == SCHEMA
    for k in ("session", "canvas", "prompt", "strokes"):
        assert k in ctx["doc"], k


@check("validate() 无告警")
def _check_validate(ctx):
    problems = validate(ctx["path"])
    assert not problems, problems


@check("load_capture 返回 load_wptt 同构键")
def _check_shape(ctx):
    cap = ctx["none"]
    for k in ("format_code", "illustration", "code_type", "code_length",
              "data_type", "sample_length", "page_index", "strokes", "lines"):
        assert k in cap, k
    st = cap["strokes"]
    assert isinstance(st, list) and len(st) == len(ctx["doc"]["strokes"])
    assert all(isinstance(a, np.ndarray) and a.ndim == 2 and a.shape[1] == 2 for a in st)
    assert len(cap["lines"]) == 1
    assert cap["lines"][0]["text"] == "".join(PROMPT_LINES)


@check("lines 包含全部笔画")
def _check_lines(ctx):
    cap = ctx["none"]
    assert len(cap["lines"]) == 1
    assert cap["lines"][0]["stroke_indices"] == list(range(len(cap["strokes"])))


@check("重采样后点数增加且无 NaN")
def _check_resample(ctx):
    raw = sum(len(a) for a in ctx["none"]["strokes"])
    fixed = ctx["fixed"]["strokes"]
    got = sum(len(a) for a in fixed)
    assert got > raw, f"重采样未加密: {raw} -> {got}"
    for a in fixed:
        assert np.isfinite(a).all()
        assert len(a) >= 2


@check("target_step 模式可运行")
def _check_target(ctx):
    for a in ctx["target"]["strokes"]:
        assert np.isfinite(a).all()


@check(".wptt 往返：坐标误差 <= 0.05（量化上限 + fp32 余量）")
def _check_wptt(ctx):
    if not ctx.get("load_wptt"):
        return "skip"
    data = ctx["load_wptt"](ctx["wptt"])
    src = ctx["none"]["strokes"]
    assert len(data["strokes"]) == len(src), (len(data["strokes"]), len(src))
    worst = 0.0
    for a, b in zip(src, data["strokes"]):
        assert len(a) == len(b)
        worst = max(worst, float(np.abs(np.asarray(a) - np.asarray(b)).max()))
    # .wptt 以 0.1 为最小单位存储，理论上限 0.05；fp32 运算会多出约 1e-7
    assert worst <= 0.0501, f"最大坐标误差 {worst:.4f}"
    ctx["_worst"] = worst


@check(".wptt 行文本往返一致")
def _check_wptt_text(ctx):
    if not ctx.get("load_wptt"):
        return "skip"
    data = ctx["load_wptt"](ctx["wptt"])
    texts = [ln["text"] for ln in data["lines"]]
    assert texts[0] == "".join(PROMPT_LINES), (texts[0], "".join(PROMPT_LINES))


# ----------------------------------------------------------------------
# 主流程
# ----------------------------------------------------------------------

def main() -> int:
    emit = "--emit-sample" in sys.argv

    tmpdir = tempfile.mkdtemp(prefix="hwcapture_")
    doc = synth_capture()
    capture_path = os.path.join(tmpdir, "capture.json")
    with open(capture_path, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)

    wptt_path = os.path.join(tmpdir, "out.wptt")

    try:
        sys.path.insert(0, CASIA_TOOLKIT)
        from casia_utils.online.load_wptt import load_wptt  # noqa: F401
        has_loader = True
    except Exception as exc:  # noqa: BLE001
        print(f"[warn] 未找到 casia-toolkit（CASIA_TOOLKIT={CASIA_TOOLKIT or '未设置'}）：{exc}")
        print("       跳过 .wptt 往返两项；可用环境变量 CASIA_TOOLKIT 指定路径。")
        load_wptt = None
        has_loader = False

    ctx = {
        "doc": doc,
        "path": capture_path,
        "none": load_capture(capture_path, resample="none"),
        "fixed": load_capture(capture_path, resample="fixed"),
        "target": load_capture(capture_path, resample="target_step"),
        "load_wptt": load_wptt,
    }
    write_wptt(ctx["none"], wptt_path)
    ctx["wptt"] = wptt_path

    failed = 0
    for name, fn in CHECKS:
        try:
            res = fn(ctx)
            if res == "skip":
                print(f"[skip] {name}")
            else:
                print(f"[ ok ] {name}")
        except AssertionError as exc:
            failed += 1
            print(f"[FAIL] {name}\n       {exc}")
        except Exception as exc:  # noqa: BLE001
            failed += 1
            print(f"[ERR ] {name}\n       {type(exc).__name__}: {exc}")

    if "_worst" in ctx:
        print(f"       .wptt 最大坐标误差 {ctx['_worst']:.4f}（阈值 0.05）")

    if emit:
        out_dir = os.path.join(ROOT, "samples")
        os.makedirs(out_dir, exist_ok=True)
        out = os.path.join(out_dir, "example_capture.json")
        with open(out, "w", encoding="utf-8") as f:
            json.dump(doc, f, ensure_ascii=False, indent=1)
        print(f"\n样例已写入 {out}")

    print(f"\n结果：{len(CHECKS) - failed} 项通过，{failed} 项失败"
          f"（{len(CHECKS)} 项检查）")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
