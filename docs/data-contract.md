# 数据契约

三个形态，一条链路：

```text
capture.json  ──load_capture()──▶  strokes（内存态）  ──▶  读取方
      │
      └──inktrace.wptt()──▶  *.wptt  ──▶  casia-toolkit.load_wptt()
```

| 形态 | 谁生产 | 谁消费 | 是否持久化 |
| :--- | :--- | :--- | :--- |
| `capture.json` | 采集页 | `inktrace/io.py` | 是（原始证据） |
| `strokes` | `io.py` | 读取方 | 否（内存） |
| `.wptt` | `inktrace/wptt.py` | casia-toolkit 及任何现有 loader | 是（互操作） |

---

## 一、`capture.json`（schema v1）

机器可读定义：[`schema/capture.v1.schema.json`](../schema/capture.v1.schema.json)。
下面是**语义**，不是字段罗列。

### 1.1 坐标

- 单位与 CASIA 一致：一个"页面跨度"约 **620**；小数保留两位。
- **不是像素**。像素只用于渲染，逻辑坐标由 `(clientX - rect.left) / rect.width * 620` 得到。
- **不裁剪**：写出 620×390 之外不会被丢弃，只会让 span 变大。逻辑页只是标尺，不是边界。

### 1.2 时间

- `t`：相对本页第一个落笔点的毫秒数，整数，单调不减。
- 用途只有两个：重采样与回放，不进入坐标序列。

### 1.3 笔状态

- `pen_state = 1`：落笔（该点属于笔画）；
- `pen_state = 0`：抬笔（笔画结束标记，坐标取最后位置，便于调试）。
- 一笔的点都在 `strokes[i].points` 里，**只在末尾出现一次 0**。

> 与 `(N,3)` 生成页格式的关系：`pen < 0` ↔ `pen_state = 0`，其余为 `1`。

### 1.4 不做行分组

`.wptt` 的行记录只承载"该行笔画索引 + 该行文本"，不包含行高、行距或基线；
读取方只使用笔画序列，不读行信息。因此采集端**不做行分割**：

- `strokes[]` 中不再有 `line` 字段；
- 读取时全部笔画归为一行，`lines[0].stroke_indices` 覆盖所有笔画；
- 旧数据中残留的 `line` 字段会被忽略，不影响读取。

### 1.5 书写内容

`prompt.text` 是书写者抄写的原文，作为数据标注使用。
导出 `.wptt` 时去掉换行后写入行文本，长度受 GBK 与字符数限制。

---

## 二、`strokes`（内存态）

与 [`casia-toolkit`](https://github.com/HWDGRMY/casia-toolkit) 的 `load_wptt()` 的返回值**逐键对齐**：

```python
{
  "format_code": "JSON",
  "illustration": "inktrace",
  "code_type": "GB", "code_length": 2, "data_type": "short",
  "sample_length": 0, "page_index": 0,
  "strokes": [np.ndarray((n, 2), float32), ...],
  "lines":   [{"stroke_indices": [int, ...], "text": str}, ...],
  "meta":    {...}   # 额外键，读取方可忽略
}
```

这样 `from casia_utils.online.load_wptt import load_wptt` 的调用点只需换成
`from inktrace.io import load_capture`，其余代码不动。

---

## 三、`.wptt` 映射

按 `casia-toolkit` 的 `load_wptt()` 反推写出，保证能被它读回。

| 字段 | 取值 |
| :--- | :--- |
| `header_size` | `54 + len(illustration) + 1` |
| `format_code` | `"WPTT"`（8 字节） |
| `illustration` | ASCII，`\0` 结尾 |
| `code_type` | `"GB"`（20 字节） |
| `code_length` | `2` |
| `data_type` | `"short"`（20 字节） |
| `sample_length` | `0`（该字段不参与定位） |
| `page_index` | `0` |
| `stroke_num` | uint32 |
| 每笔 | `point_num`(uint16) + 每点 `x,y` 为 **uint16 = round(坐标 × 10)** |
| 行 | `line_num`(uint16) + 每行 `stroke_num`(uint16) + 索引(2×n) + `char_num`(uint16) + GBK 两字节/字 |

**写入前必须校验**（超限报错，不静默截断）：

- `0 ≤ round(x×10) ≤ 65535` → 单页坐标必须落在 `[0, 6553.5]`；
- 每笔点数 ≤ 65535，每页笔画 ≤ 65535；
- 文本必须能 GBK 编码，否则替换为 `?` 并记警告。

---

## 四、重采样

### 4.1 重采样的必要性

CASIA 是**恒定采样间隔**，所以 `speed ∝ |Δp|`。浏览器事件间隔不恒定，
真机实测中位归一化步长约 0.0030–0.0040（CASIA 为 0.00296），因此需要重采样统一密度。

### 4.2 处理步骤

对每一笔：

1. 取出 `pen_state=1` 的点列 `(x, y, t)`；
2. 用**向心 Catmull-Rom**样条在 `(x, y)` 上按时间参数化插值（不是直线插值，
   直线会让转角趋近于 0）；
3. 在 `t ∈ [t0, t1]` 上以固定 `Δt` 取样，`np.interp` 得到坐标。

### 4.3 四种模式

| 模式 | Δt | 适用场景 |
| :--- | :--- | :--- |
| `target_step`（默认） | 每页自适应 | 强制中位步长等于 0.00296×span；用于与参照数据对齐 |
| `native` | 设备原生间隔（取页面中位数） | 只统一抖动，不补点；保留真实采样间隔 |
| `fixed` | 需显式指定 | 全局同一间隔，用于复现或对照 |
| `none` | 原始 | 调试 |

> 真机实测（一份两行样本：122 笔 / 1416 点）：原生事件间隔约 17–50 ms，中位归一化步长 0.0040。
> 按 3 ms 重采样会膨胀到 7919 点，反而偏离分布；`target_step` 得到 2025 点，中位步长回到 0.00296。
> 因此默认采用 `target_step`，使输出与参照数据的密度口径一致；如需保留设备原生采样间隔，改用 `native`。

### 4.4 常数的来源

5092 页真实数据、随机 120 页抽样：

| 量 | p25 | **中位** | p75 |
| :--- | ---: | ---: | ---: |
| Δp（逻辑单位） | 0.922 | **1.844** | 3.441 |
| Δp / span | 0.00148 | **0.00296** | 0.00549 |

`0.00296` 是"点密度对齐"的目标量。改它等于改数据分布，必须在
[`design.md`](design.md) 留记录。

---

## 五、校验清单

一份合格的 `capture.json` 必须满足：

- [ ] `schema == "inktrace.capture/v1"`
- [ ] 每笔至少 2 个落笔点，且最后一个点 `pen_state == 0`
- [ ] 同一笔内 `t` 单调不减
- [ ] 坐标有限（无 NaN/Inf），且 `|x|, |y| ≤ 6553.5`（否则不能转 `.wptt`）

`tests/test_contract_roundtrip.py` 覆盖上述各项。

---

## 六、与 CASIA 的实测差异

**「同构」仅指字段与文件格式可以一一对应，统计分布并不相同。** 以下数字来自本仓库的实测，
样本量小，仅用于说明量级。

**结构（逐项对齐）**

| 项 | 结果 | 依据 |
| :--- | :--- | :--- |
| 字段与 `load_wptt()` 对齐 | 一致 | `tests/test_contract_roundtrip.py` 逐键断言 |
| `.wptt` 往返坐标误差 | 最大 0.0500 | 0.1 量化上限 |
| 行记录 | 单行，文本取自 `prompt.text` | 读取时统一归为一行 |

**分布（6 份 100 笔以上的真机页面；另有 2 份不足 10 笔的测试页未计入）**

| 指标 | 本项目采集 | CASIA 中位 | 说明 |
| :--- | ---: | ---: | :--- |
| 归一化中位步长 | 0.0030–0.0040 | 0.00296 | 约 1.00–1.35 倍 |
| 中位步长（逻辑单位） | 0.91–1.30 | 1.84 | 与书写大小有关 |
| 点数 / 笔画 | 10.3–11.9 | 12.2 | 采样率与运笔速度共同决定 |
| 点数 / 页 | 1335–1977 | 11030 | 短页，约为 12%–18% |
| 笔画 / 页 | 115–171 | 930 | 短页，约为 12%–18% |

差异来源：真机事件间隔约 16 ms，且书写内容只有两行。短页的页级统计不可与 CASIA
直接比较，仅可比较单笔内部的步长与曲率。参照数据由 `inktrace/reference.py` 生成，
见 `data/reference/casia_step_stats.json`。
