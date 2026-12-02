# 手写轨迹采集端

在浏览器中采集真实手写轨迹，输出与 CASIA-OLHWDB 同构的数据，供书写者验证与伪造检测模块直接使用。

---

## 一、简介

手写笔迹的研究依赖真实轨迹数据。公开数据集格式固定、内容受限，无法覆盖本团队的采集需求；
而常见笔记软件的导出格式又不包含笔序与抬落笔信息。为此，本模块提供一个可在普通浏览器中运行的
采集页面，将自然书写过程记录为结构化轨迹。

采集页面为单个 HTML 文件，不依赖任何第三方库，可离线打开；采集结果以 JSON 保存，
并可通过配套脚本转换为 CASIA 的 `.wptt` 格式。坐标尺度与采样密度按真实数据标定，
下游模块无须为采集数据单独适配。

本仓库只承担采集与格式转换两项职责。模型推理、特征提取与结果汇总不在本仓库范围内，
模块边界见 [`docs/architecture.md`](docs/architecture.md)。

---

## 二、功能

| 功能 | 说明 |
| :--- | :--- |
| 轨迹采集 | 逐点记录 `(x, y, t, 笔状态)`，保留笔序与抬落笔 |
| 仅接受手写笔 | 默认忽略触摸与掌托，避免误写；可在设置面板关闭 |
| 平滑书写 | 采用二次贝塞尔平滑，笔画无折角 |
| 橡皮 | 支持区域擦除（沿擦除边界切开笔画）与整笔擦除 |
| 撤销与恢复 | 覆盖书写与擦除两类操作 |
| 回放 | 按原始时间轴重现整页 |
| 速度着色 | 按逐点瞬时速度着色，便于观察运笔 |
| 缩放与平移 | 双指捏合缩放、双指拖动平移，另提供适应视图 |
| 导出与发送 | 导出 JSON、发送到本机服务、调用系统分享 |
| 格式转换 | 将 JSON 转为 `.wptt`，可由 `casia-toolkit` 直接读取 |
| 采样对齐 | 按 CASIA 实测密度重采样，与训练数据口径一致 |

---

## 三、快速开始

### 3.1 直接打开

下载 `web/index.html`，双击即可使用。无需安装、无需联网、无需构建。

书写完成后点击「导出」，浏览器会下载 JSON 文件。

### 3.2 在平板上使用

将 `index.html` 复制到平板并打开即可书写。若希望书写完成后直接保存到电脑，
可在电脑上启动采集服务：

```powershell
python -m hwcapture.serve --port 8000
```

终端会打印当前可用的访问地址。平板接入同一网络后访问该地址，书写完成点击「发送到电脑」，
文件保存至 `var/captures/`。

平板与电脑之间的连接方式（手机热点、电脑热点、USB 网络共享等）见
[`docs/transport.md`](docs/transport.md)。

### 3.3 转换为 `.wptt`

```powershell
python -m hwcapture.wptt data/samples/example_capture.json out.wptt
```

### 3.4 运行自检

```powershell
python tests/test_contract_roundtrip.py
python tests/test_edge_cases.py
```

---

## 四、使用说明

### 4.1 工具栏

| 按钮 | 作用 |
| :--- | :--- |
| 书写 | 切换至书写模式 |
| 橡皮 | 切换至擦除模式，具体方式在设置面板中选择 |
| 撤销 / 恢复 | 回退或重做上一步操作 |
| 回放 | 按书写顺序重现整页 |
| 清空 | 清空本页全部书写 |
| 适应视图 | 将纸面恢复到 100% 并居中 |
| 发送到电脑 | 将本页数据发送至运行采集服务的电脑 |
| 导出 | 下载 JSON；下载被拦截时可复制或分享 |

### 4.2 手势与快捷键

| 操作 | 效果 |
| :--- | :--- |
| 双指捏合 | 缩放纸面，范围 60%–400% |
| 双指拖动 | 平移纸面 |
| Ctrl + 滚轮 | 以光标为中心缩放 |
| Ctrl + Z / Ctrl + Shift + Z | 撤销 / 恢复 |
| B / E | 切换书写 / 橡皮 |

### 4.3 设置面板

点击右上角菜单按钮展开，包含书写内容、仅接受手写笔、按速度着色、橡皮方式与页面统计。
其中「书写内容」仅写入采集数据，不显示在纸面上。

---

## 五、输出数据

采集结果有三种形态：

| 形态 | 产生方式 | 用途 |
| :--- | :--- | :--- |
| `capture.json` | 采集页导出 | 原始采集数据，可直接归档 |
| `strokes` | `hwcapture/io.py` 读取 | 内存态，供下游模块使用 |
| `.wptt` | `hwcapture/wptt.py` | 与 `casia-toolkit` 及现有脚本互通 |

字段定义与三态之间的映射见 [`docs/data-contract.md`](docs/data-contract.md)。要点如下：

- 坐标为逻辑坐标，单位与 CASIA 一致，不是屏幕像素；
- `pen_state` 为 1 表示落笔、0 表示抬笔，抬笔点仅出现在笔画末尾；
- 逻辑页只是坐标标尺，写出页面之外的笔迹不会被裁剪。

---

## 六、目录结构

```text
handwriting-capture/
├─ README.md                      项目说明（本文件）
├─ LICENSE                        MIT 许可证
├─ pyproject.toml                 包元数据与命令行入口
├─ .gitignore                     忽略 .idea、__pycache__、var 等
├─ .editorconfig                  编码、换行与缩进约定
│
├─ web/                           采集页（前端）
│  ├─ index.html                  单文件应用：HTML、CSS、JS 全部内联
│  └─ README.md                   打开方式、界面说明、操作与真机验收清单
│
├─ hwcapture/                     Python 包
│  ├─ __init__.py                 对外导出 load_capture、validate 等
│  ├─ io.py                       capture.json → 与 load_wptt 同构的字典，含重采样
│  ├─ wptt.py                     capture.json → .wptt
│  ├─ serve.py                    托管采集页并接收上传，按内容去重
│  ├─ compare.py                  采样密度对照，给出参考重采样间隔
│  └─ reference.py                从 CASIA 原始 .wptt 生成参照统计
│
├─ schema/
│  └─ capture.v1.schema.json      采集 JSON 的 JSON Schema（v1）
│
├─ data/                          随仓库分发的数据
│  ├─ reference/
│  │  └─ casia_step_stats.json    CASIA 采样分布参照，脚本生成，勿手工编辑
│  └─ samples/
│     └─ example_capture.json     可直接使用的样例（2 行、12 笔）
│
├─ tests/                         不依赖 pytest，直接以 python 运行
│  ├─ test_contract_roundtrip.py  契约往返：JSON → strokes → .wptt → load_wptt
│  └─ test_edge_cases.py          边界用例：空页、单点、越界、时间回退
│
├─ docs/                          设计文档
│  ├─ architecture.md             仓库定位、模块边界与扩展预案
│  ├─ data-contract.md            数据格式、字段语义与重采样规范
│  ├─ transport.md                平板与电脑之间的传输方案
│  └─ capture-design.md           设计依据、实测数据与参数来源
│
└─ var/                           运行时生成，已被 .gitignore 排除
   └─ captures/                   「发送到电脑」上传的采集文件
```

各目录的职责边界与"什么不该放进来"见 [`docs/architecture.md`](docs/architecture.md)，
数据格式细节见 [`docs/data-contract.md`](docs/data-contract.md)。

---

## 七、环境要求

| 项 | 要求 |
| :--- | :--- |
| 浏览器 | Chromium 内核（Windows Edge/Chrome、Android Chrome、华为浏览器、ArkWeb） |
| Python | 3.10 及以上，仅用于 `hwcapture/` 与 `tests/` |
| 第三方库 | numpy；往返测试另需可选的 `casia-toolkit` |

采集页本身不依赖第三方库，也不发起网络请求。

---

## 八、已知限制

1. 仅验证过 Chromium 内核，Safari 与 Firefox 尚未测试。
2. 重采样是对设备采样率的近似，加速度与曲率通道与 CASIA 存在残差。
3. 压感只记录、不参与建模。
4. 短页的点数与笔画数低于 CASIA 中位水平，页级统计不可直接比较。
5. 不做文本识别，`lines[].text` 取自「书写内容」字段。
6. 同一页面不应在多个标签页中并行采集，数据不会合并。

---

## 九、相关文档

| 文档 | 内容 |
| :--- | :--- |
| [`docs/architecture.md`](docs/architecture.md) | 仓库定位、模块边界与扩展预案 |
| [`docs/data-contract.md`](docs/data-contract.md) | 数据格式、字段语义与重采样规范 |
| [`docs/transport.md`](docs/transport.md) | 平板与电脑之间的数据传输方案 |
| [`docs/capture-design.md`](docs/capture-design.md) | 设计依据、实测数据与参数来源 |

---

## 十、致谢

- 数据格式与解析：[`casia-toolkit`](https://github.com/HWDGRMY/casia-toolkit)；
- 采样假设与通道设计：项目内前期实验总结；
- 数据集：中国科学院自动化研究所 CASIA-OLHWDB 手写数据库
  （Liu C L, Yin F, Wang D H, et al. ICDAR 2011）。

---

## 十一、许可证

本项目采用 MIT 许可证，详见 [`LICENSE`](LICENSE)。

