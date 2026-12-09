# InkTrace · 手写轨迹采集

在浏览器中采集真实手写轨迹，输出与 CASIA-OLHWDB 结构同构的数据，供后续处理直接读取。

![InkTrace 采集页：按速度着色的手写轨迹与设置面板](docs/images/screenshot.jpg)

*采集页在平板浏览器中通过局域网地址访问（图示为 HTTP，地址栏提示「不安全」属正常）；笔画按运笔速度着色，右侧设置面板包含笔迹粗细、橡皮方式、回放速度与页面统计。*

---

## 一、快速开始

### 1.1 打开采集页

下载 `web/index.html`，双击即可使用，无需安装、无需联网、无需构建。
书写完成后点击「导出」，浏览器下载 JSON 文件。

### 1.2 保存到电脑（可选）

若希望书写完成后直接保存到电脑，在电脑上启动采集服务：

```powershell
python -m inktrace.serve --port 8000
```

终端会打印可用地址，形如 `http://<电脑地址>:8000/`。平板接入同一网络后访问该地址，
书写完成点击「发送到电脑」，文件保存至 `var/captures/`。

端口被占用时，服务会自动改用下一个可用端口，并在终端说明；网络地址变化时，
服务会自动重建监听并重新打印地址。

平板与电脑须处于同一网络。同一 Wi-Fi 并不保证互通，接入方式与排查见
[`docs/transport.md`](docs/transport.md)。

### 1.3 启用加密（可选）

默认使用明文 HTTP，适用于可信局域网。如需加密，先安装一次依赖：

```powershell
pip install cryptography
```

再改用下列命令之一：

```powershell
python -m inktrace.serve --tls --port 8000      # 自签证书
python -m inktrace.serve --tls-ca --port 8000   # 本地根证书
```

两种模式的差异、根证书安装与浏览器信任限制见 [`docs/transport.md`](docs/transport.md)。

### 1.4 转换为 `.wptt`

```powershell
python -m inktrace.wptt data/samples/example_capture.json out.wptt
```

### 1.5 运行自检

```powershell
python tests/test_contract_roundtrip.py
python tests/test_edge_cases.py
```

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
| 速度着色 | 按平滑后的运笔速度着色，慢为蓝、快为红 |
| 缩放与平移 | 双指捏合缩放、双指拖动平移，另提供适应视图；放大时自动提高渲染分辨率 |
| 导出与发送 | 导出 JSON、发送到本机服务、导出后可调用系统分享 |
| 格式转换 | 将 JSON 转为 `.wptt`，可由 [`casia-toolkit`](https://github.com/HWDGRMY/casia-toolkit) 直接读取 |
| 采样对齐 | 默认按目标步长对齐 CASIA 密度；可切换为设备原生间隔 |

---

## 三、使用

### 3.1 工具栏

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

### 3.2 手势与快捷键

| 操作 | 效果 |
| :--- | :--- |
| 双指捏合 | 缩放纸面，范围 60%–400% |
| 双指拖动 | 平移纸面 |
| Ctrl + 滚轮 | 以光标为中心缩放 |
| Ctrl + Z / Ctrl + Shift + Z | 撤销 / 恢复 |
| B / E | 切换书写 / 橡皮 |

放大后画布会按缩放倍数提高分辨率，减少位图放大带来的模糊与锯齿。

### 3.3 设置面板

点击右上角菜单按钮展开，包含书写内容、仅接受手写笔、按速度着色、橡皮方式与大小、
笔迹粗细、回放速度与页面统计。

---

## 四、数据

### 4.1 保存在哪里

| 操作 | 保存位置 | 说明 |
| :--- | :--- | :--- |
| 点击「发送到电脑」 | 电脑上的 `var/captures/` 目录 | 文件名为 `session.id` 加 `.json` 后缀，例如 `20261203T133302-6d74.json`；页面底部状态栏显示完整路径 |
| 点击「导出」 | 浏览器的下载目录 | 位置由浏览器决定，通常为设备的「下载」文件夹 |
| 导出后使用弹窗中的「分享」 | 由目标应用决定 | 仅在浏览器支持系统分享时出现该按钮，数据据此发送至微信、邮件、云盘等应用 |

`var/` 目录在服务启动时自动创建。

### 4.2 三种形态

| 形态 | 产生方式 | 用途 |
| :--- | :--- | :--- |
| `capture.json` | 采集页导出 | 原始采集数据，可直接归档 |
| `strokes` | `inktrace/io.py` 读取 | 内存态，供读取方使用 |
| `.wptt` | `inktrace/wptt.py` | CASIA 的 `.wptt` 格式，可由 [`casia-toolkit`](https://github.com/HWDGRMY/casia-toolkit) 的 `load_wptt()` 读取 |

字段定义与三态之间的映射见 [`docs/data-contract.md`](docs/data-contract.md)。要点如下：

- 坐标为逻辑坐标，单位与 CASIA 一致，不是屏幕像素；
- `pen_state` 为 1 表示落笔、0 表示抬笔，抬笔点仅出现在笔画末尾；
- 逻辑页只是坐标标尺，写出页面之外的笔迹不会被裁剪。

### 4.3 与 CASIA 的关系

**「结构同构」指字段与文件格式可以一一对应，并不表示数据分布与 CASIA 相同。**
字段与 `casia-toolkit.load_wptt()` 逐键对应，导出 `.wptt` 后往返读取的最大坐标误差为 0.0500
（0.1 的量化上限）；但按 6 份真机页面统计，归一化中位步长在 0.0030–0.0040 之间，约为 CASIA
中位 0.00296 的 1.00–1.35 倍，两者分布并不一致。逐项对照见
[`docs/data-contract.md`](docs/data-contract.md)。

---

## 五、连接问题

按以下顺序检查：

1. 平板与电脑是否接入同一网络；
2. 平板能否打开终端打印的地址；
3. 防火墙是否放行服务端口。

同一 Wi-Fi 并不保证互通：AP 隔离、VLAN 划分与访客网络都可能阻断；热点能否建立、
客户端之间能否互访，取决于设备系统与厂商实现。各接入方式、防火墙设置与排查步骤见
[`docs/transport.md`](docs/transport.md)。

---

## 六、隐私与安全

- **默认部署下数据不出局域网。** 「发送到电脑」把 JSON 发到本机地址，不经过云服务、不上报、无遥测；未做端口映射时外部网络无法访问。
- **传输默认明文，可按需加密。** `--tls` 启用自签 HTTPS，`--tls-ca` 由本地根证书签发；不可信网络建议使用后两者。
- **证书警告属正常现象。** 自签证书无法被浏览器验证，加密仍然生效；根证书模式在部分移动浏览器上仍可能提示，原因与处理见 [`docs/transport.md`](docs/transport.md)。
- **热点不消耗移动数据。** 热点是本地链路，手机热点即使关闭移动数据也可建立局域网。
- **笔迹是敏感个人信息。** 采集前应取得书写者同意。

---

## 七、环境要求

| 项 | 要求 |
| :--- | :--- |
| 浏览器 | Chromium 内核；需支持 Pointer Events |
| Python | 3.10 及以上，仅用于 `inktrace/` 与 `tests/` |
| 第三方库 | numpy；往返测试另需可选的 [`casia-toolkit`](https://github.com/HWDGRMY/casia-toolkit)；启用 HTTPS 另需可选的 `cryptography`（`pip install cryptography`） |

采集页本身不依赖第三方库，也不发起网络请求。

**实测范围**：

| 设备 | 浏览器 | 状态 |
| :--- | :--- | :--- |
| 开发机（Windows 桌面） | Chromium 内核（Edge） | 已验证：书写、上传 |
| 一台 HarmonyOS 平板 | 系统浏览器（ArkWeb） | 已验证：书写、上传 |
| 其他 Windows 机型 | Edge / Chrome | 未验证 |
| Android 手机与平板 | 未记录具体浏览器 | 已验证：书写、上传 |
| iPadOS / iOS | Safari | 未适配：Pointer Events 行为与下载方式不同 |
| 桌面 Firefox | Firefox | 未验证 |

导出与系统分享依赖浏览器能力，页面会先检测后使用；上表中的「上传」指「发送到电脑」。

跨设备能否连通，取决于网络是否允许互访、防火墙是否放行端口，以及能否开启热点，
详见 [`docs/transport.md`](docs/transport.md)。

---

## 八、目录结构

```text
inktrace/
├─ README.md                      项目说明（本文件）
├─ LICENSE                        MIT 许可证
├─ pyproject.toml                 包元数据与命令行入口
├─ .gitignore                     忽略 .idea、__pycache__、var 等
├─ .editorconfig                  编码、换行与缩进约定
│
├─ web/                           采集页（前端）
│  └─ index.html                  单文件应用：HTML、CSS、JS 全部内联
│
├─ inktrace/                      Python 包
│  ├─ __init__.py                 对外导出 load_capture、validate 等
│  ├─ io.py                       capture.json → 与 load_wptt 同构的字典，含重采样
│  ├─ wptt.py                     capture.json → .wptt
│  ├─ serve.py                    托管采集页并接收上传，按内容去重，可选 HTTPS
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
├─ docs/                          三份文档，各有明确分工
│  ├─ design.md                   定位、边界、采集设计与验收
│  ├─ data-contract.md            数据格式、字段语义与实测差异
│  ├─ transport.md                网络、传输、加密与隐私
│  └─ images/
│     └─ screenshot.jpg           采集页截图，供 README 引用
│
└─ var/                           运行时生成
   ├─ captures/                   「发送到电脑」上传的采集文件
   └─ tls/                        自签证书与私钥（启用 HTTPS 时生成）
```

各目录的职责与边界见 [`docs/design.md`](docs/design.md)，
数据格式细节见 [`docs/data-contract.md`](docs/data-contract.md)。

---

## 九、已知限制

1. 仅验证过 Chromium 内核，Safari 与 Firefox 尚未测试。
2. 重采样是对设备采样率的近似，加速度与曲率与 CASIA 存在残差。
3. 压感只记录、不参与建模。
4. 短页的点数与笔画数低于 CASIA 中位水平，页级统计不可直接比较。
5. 不做文本识别，`lines[].text` 取自「书写内容」字段。
6. 同一页面不应在多个标签页中并行采集，数据不会合并。
7. 局域网互访不是必然：同一 Wi-Fi、甚至同一 AP 也可能因客户端隔离或 VLAN 划分而互不可达；校园网地址同属一个网段也不例外。
8. 电脑能否开热点取决于无线网卡与驱动；手机热点的行为也因系统而异，客户端之间能否互访由系统与厂商决定。
9. 「发送到电脑」为明文 HTTP，仅建议在可信局域网内使用；不可信网络请改用文件导出。

---

## 十、相关文档

| 文档 | 内容 | 适用场景 |
| :--- | :--- | :--- |
| [`docs/design.md`](docs/design.md) | 定位、边界、采集设计与验收 | 了解设计依据与验收方式 |
| [`docs/data-contract.md`](docs/data-contract.md) | 数据格式、字段语义与实测差异 | 需要读写 `capture.json` 或 `.wptt` |
| [`docs/transport.md`](docs/transport.md) | 网络、传输、加密与隐私 | 设备无法连接、需要加密或关注数据安全 |

---

## 十一、致谢

- 数据格式与解析：[`casia-toolkit`](https://github.com/HWDGRMY/casia-toolkit)；
- 数据集：中国科学院自动化研究所 CASIA-OLHWDB 手写数据库
  （Liu C L, Yin F, Wang D H, et al. ICDAR 2011）。

---

## 十二、许可证

本项目采用 MIT 许可证，详见 [`LICENSE`](LICENSE)。
