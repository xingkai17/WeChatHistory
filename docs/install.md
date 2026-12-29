# macOS 从零安装与首次使用

已完成安装可直接查看 [PC 页面指南](viewer.md)。Windows 10 / 11 用户请转到 [Windows 安装指南](windows.md)。

[返回首页](../README.md) · [基础安装](#基础安装) · [三路采集环境](#三路采集环境) · [本地模型](#本地模型) · [常见问题](#常见问题)

如果只想先看到一条聊天记录，完成基础安装和授权即可。已有本机环境时，直接看[macOS 命令行启动](../README.md#macos-命令行启动)，不用重建虚拟环境或重复下载模型。

## 基础安装

### 1. 检查 Mac 和源码

准备 Mac 微信 4.x、浅色界面、Swift 编译器和 [uv](https://docs.astral.sh/uv/getting-started/installation/)。以下步骤使用 Python 3.12。本地 AI 按 Apple Silicon Mac 配置，基础采集不需要 MLX。

在本地工作目录执行以下命令。

```sh
git clone https://github.com/xingkai17/WeChatHistory.git
cd WeChatHistory
```

保留完整的 `WeChatHistory` 目录名。程序会在它旁边创建 `output/wechat/`，原生备用识别工具也按这两个目录的相对位置查找脚本。请放在自己可写、无云端同步的目录中。

若已下载源码，请先将解压目录改名为 `WeChatHistory`。在终端输入 `cd` 和一个空格，把 Finder 中的项目文件夹拖入终端，回车。每个新终端都需要进入该目录。

```sh
pwd
ls run.sh viewer.py native/vision.swift
xcode-select -p
swiftc --version
uv --version
```

- 缺少 Swift 时执行 `xcode-select --install`，安装完成后重新检查。若编译提示找不到系统 API，检查当前使用的 Xcode 与 macOS SDK。
- 已安装 Homebrew 但没有 uv 时执行 `brew install uv`，也可以按上方 uv 官方指南安装。
- 如源码解压后丢失执行权限，执行 `chmod +x run.sh 查看微信记录.command`。

### 2. 编译并准备空档案

```sh
uv python install 3.12
UV_PYTHON=3.12 ./run.sh --all --help
UV_PYTHON=3.12 ./run.sh --all --groups >/dev/null
```

首次运行会编译 `native/vision.swift`，并通过 uv 准备 NumPy 和 OpenCV。帮助信息中应出现 `--hours`。最后一条命令初始化会话索引和群组视图，已有记录会保留。以上步骤不启动持续采集。重定向用于避免把已有群名打印到终端。

### 3. 配置权限

进入 Mac「系统设置 → 隐私与安全性」。按系统提示给**实际启动采集的应用**授权，例如从「终端」运行时检查「终端」。不必给所有应用授权。

| 功能 | 需要检查的设置 | 缺失时的表现 |
| --- | --- | --- |
| 当前聊天与可见侧栏 | [录屏与系统录音](https://support.apple.com/zh-cn/guide/mac-help/mchld6aa7d23/mac)中的屏幕录制权限 | 窗口不可读、截图透明或无正文 |
| 三路模式的微信横幅 | [辅助功能](https://support.apple.com/zh-cn/guide/mac-help/mh43185/mac)中允许对应启动应用 | 通知来源提示缺少权限，其他来源可单独工作 |
| 横幅内容 | 「系统设置 → 通知 → 微信」中的横幅和预览选项 | 只有提示、无可读正文，或完全没有横幅 |

若列表中还没有启动应用，先运行下面的采集命令触发系统提示。系统要求重启应用时，退出并重新打开对应应用，再重新进入项目目录。横幅监听不会主动请求辅助功能权限。可保留隐藏通知正文的隐私设置，接受该来源可能缺失。

### 4. 采集并验收

1. Mac 微信只留一个未最小化的主窗口，打开一段可用于测试的文字聊天，避开弹窗。
2. 在终端 A 运行 `UV_PYTHON=3.12 ./run.sh --all --hours 1`，切回微信，保持画面稳定数秒。
3. 在终端 B 进入项目目录，运行 `uv run --python 3.12 python viewer.py`，打开 [历史记录](http://127.0.0.1:18765/)。有可用的 `python3` 时也可用 `python3 viewer.py`。
4. 搜索当前会话里的一句文字，核对气泡和发送方向。向上翻半屏、暂停几秒，再回到网页刷新。文本重复出现时，以相邻消息查验去重结果。

前台模式下切到浏览器后会暂停观察微信。未安装语义模型时，工作助手可能显示分析重试，仍可检索已归档的正文。若只需前台采集，到此即可。

## 三路采集环境

三路模式同时读取当前窗口、会话列表预览和系统可见的微信横幅。**不依赖生成模型**，但需要固定位置的 Python 环境和 RapidOCR。以下命令只对本项目同级的虚拟环境安装依赖。

### 1. 准备运行环境

```sh
umask 077
AI=../output/wechat/ai
mkdir -p "$AI"
test -x "$AI/env/bin/python" || uv venv --python 3.12 "$AI/env"
uv pip install --python "$AI/env/bin/python" \
  'cryptography>=44' 'pypdf>=6' 'openpyxl>=3.1' defusedxml 'Pillow>=10' 'numpy<3' opencv-python-headless 'onnxruntime==1.32.0' \
  Pillow PyYAML Shapely six pyclipper tqdm
uv pip install --python "$AI/env/bin/python" --no-deps 'rapidocr-onnxruntime==1.4.4'
"$AI/env/bin/python" -c 'import cv2, numpy, onnxruntime; from collector.ocr_fallback import engine; engine(); print("OCR OK")'
./run.sh --combined --help
```

看到 `OCR OK` 和运行时长参数即通过。单独安装 RapidOCR 时使用 `--no-deps`，因为上一条命令已经显式准备依赖，并选用无界面的 OpenCV，避免额外安装另一套同名模块。首次构建需要联网。

### 2. 切换采集器

如果前台采集仍在运行，先在另一个终端执行 `UV_PYTHON=3.12 ./run.sh --all --stop`，等原采集命令退出。不要删除锁文件来强行启动。

```sh
./run.sh --combined --hours 24
```

打开 [工作助手 → 采集覆盖](http://127.0.0.1:18765/#coverage)。先确认微信窗口显示「前台」或「后台」，再看列表读取时间。通知「监听中」仅表示监听器运行，收到可识别的微信横幅后才会有通知预览。手动打开对应聊天后，查看预览能否匹配到正文。

- 查看本地预览不会切换微信，也不会自动把预览当作正文。
- 锁屏、休眠、最小化、窗口内容透明或同时存在多个大窗口，都可能造成缺失。
- 停止命令与前台模式相同。采集时长为 1–24 小时，到期不续期。查看服务独立运行。

## 本地模型

需要语义检索、自动报告或生成式回复时再安装。以下以 Apple Silicon、Python 3.12 为例。先完成上面的环境准备步骤，无需启动三路采集。建议预留至少 3 GB 空间供依赖、模型和安装缓存使用，聊天档案还需额外空间。

### 1. 安装推理依赖

安装 [Node.js](https://nodejs.org/) 供后台统计使用。已有 Homebrew 时可用 `brew install node`。在同一个终端继续执行。

```sh
uname -m
node --version
AI=../output/wechat/ai
uv pip install --python "$AI/env/bin/python" 'mlx-lm==0.32.2' tokenizers huggingface-hub
"$AI/env/bin/hf" download --help
```

架构应为 `arm64`。Intel Mac 请跳过 MLX 步骤，本指南没有验证 Intel 推理方案。

### 2. 下载两套模型

仅首次下载需要访问模型仓库。已有完整模型时直接跳到校验。命令分别从 [Qwen3 量化模型](https://huggingface.co/mlx-community/Qwen3-1.7B-4bit) 和 [BGE 中文向量模型](https://huggingface.co/Xenova/bge-small-zh-v1.5) 取文件，不提交聊天内容。

```sh
AI=../output/wechat/ai
"$AI/env/bin/hf" download mlx-community/Qwen3-1.7B-4bit \
  config.json model.safetensors model.safetensors.index.json \
  special_tokens_map.json tokenizer.json tokenizer_config.json \
  --local-dir "$AI/model"
"$AI/env/bin/hf" download Xenova/bge-small-zh-v1.5 \
  tokenizer.json onnx/model_quantized.onnx --local-dir "$AI/encoder"
cp "$AI/encoder/onnx/model_quantized.onnx" "$AI/encoder/model_quantized.onnx"
```

最后一步将 ONNX 权重复制到分析器实际读取的位置。网络受限时，可在能访问仓库的设备下载相同文件后离线搬入。不要混用两套模型的 `tokenizer.json`。

### 3. 离线校验并重启查看服务

```sh
../output/wechat/ai/env/bin/python - <<'PY'
from analysis.analyst import Encoder
from analysis.local_model import infer
from project_paths import DATA
root = DATA / "ai"
print("向量维度", Encoder(root / "encoder").encode(["测试"]).shape)
print("回复草稿", infer(root, {"task": "reply", "content": "对方问收到没。我的意图是已收到。"}))
PY
```

应得到一个非空向量和一条中文草稿。若查看服务正在运行，在对应终端按 `Ctrl+C`，再执行 `python3 viewer.py`。服务会使用已创建的独立环境。进入 [工作助手](http://127.0.0.1:18765/#desk) 查看分析状态。无需重启采集器。

## 常见问题

| 现象 | 处理方法 |
| --- | --- |
| `No such file or directory` | 确认当前目录包含 `run.sh`。若缺少 `ai/env/bin/python`，执行三路采集环境第 1 步。 |
| 页面打不开 | 检查终端 B 是否仍在运行。网页地址应为 `http://127.0.0.1:18765/`，不能直接双击 HTML。 |
| 页面报读取失败 | 执行基础安装中的 `--groups` 初始化命令，确认当前账号有权访问同级数据目录，再刷新。不要删除原库。 |
| 提示被动采集已运行 | 现有进程持有锁。只需查看时打开网页。切换模式前先发停止命令并等待。 |
| 聊天布局未确认、读取超时或长时间无更新 | 对照[状态提示表](collection.md#布局变化与被动恢复)，分别检查窗口布局、截图权限和采集时限。 |
| 截不到微信聊天框，截图空白、全透明或一直等待画面稳定 | 按[微信聊天框截图失败](#微信聊天框截图失败)逐项排查。 |
| 预览有内容，消息数没变 | 预览和正文分开存储。手动打开对应会话并停留，确认消息气泡已出现。 |
| 分析反复重试 | 检查 Node.js、独立环境、两个模型目录及剩余磁盘空间。运行上方离线校验，区分向量与生成故障。 |
| 没有自动报告 | 查看服务需要持续运行，且工作消息需要可用日期。时间未知的记录单独列出。 |

### 微信聊天框截图失败

「工作助手 → 采集覆盖」显示「标题区空白」时，打开一个有文字消息的会话即可。若显示「标题未确认」，采集器会在当前标题区域调整缩放和对比度重试。两次补识别结果冲突时跳过该帧，不沿用上个会话的名称。期间侧栏和通知预览仍可独立更新。

微信里能看到消息，但采集器提示窗口不可读、截图全透明，或只能看到通知预览时，先检查采集器能否拿到完整的微信主窗口。**原图没有文字时，切换 OCR 引擎也无法恢复正文。**

1. **检查窗口。** 退出最小化状态，关闭独立聊天窗口和弹窗，只留一个浅色微信主窗口。让左侧会话列表、聊天标题、文字气泡和输入框同时可见。把微信放在前台，停止滚动约 5 秒。
2. **检查录屏权限。** 在「系统设置 → 隐私与安全性 → 录屏与系统录音」中，确认实际启动采集器的应用已获授权。例如从终端运行就检查「终端」。只开启「文件与文件夹」里的微信共享数据权限，不能代替录屏授权。
3. **重新验证。** 若刚调整权限，按系统提示退出并重开启动应用，确认旧采集进程已退出后再启动原采集模式。若只有微信窗口仍为空白，保存草稿后完全退出并重开微信，再重复第 1 步。在[历史记录](http://127.0.0.1:18765/)中搜索一条此前未归档的可见消息，确认正文是否入库。
4. **尝试手动导入。** 按 `⌘ + Shift + 4` 框选完整微信主窗口，先打开 PNG 确认文字可见。如果手动截图也为空白，先不要导入。若图片正常，停止现有采集器，等它退出后在项目根目录运行以下命令。

```sh
UV_PYTHON=3.12 ./run.sh --all --hours 1 --inbox
```

将可读的 PNG 放入 `../output/wechat/inbox/`。该命令会同时开启一小时前台被动采集，不会自动恢复之前的三路模式。导入后原图仍留在本机，请妥善保管。详见[截图格式和导入限制](collection.md#微信窗口截图为空时)。

#### 全透明截图的实际恢复经过

有一次，录屏权限检查通过，其他应用和微信设置页都能截图，只有微信聊天主窗口和独立聊天窗口返回全透明图片。重启微信、关闭自动点击头像、换回旧版截图工具都没有立即恢复。

当时先完全停止采集。约 24 小时后复测仍全透明，暂停约 3 天后再次单次截图，成功识别聊天区和 6 个消息气泡。随后恢复纯被动采集，确认有新消息入库。**根因未确认，也没有证据表明必须等待 3 天或暂停本身能修复问题。** 手动导入 PNG 只能临时补充记录。

如果遇到相同现象，可按当时的方式分步验证。以下命令均在项目根目录执行。

1. **停止采集。** 执行 `UV_PYTHON=3.12 ./run.sh --all --stop`，等原采集进程退出，保留已有档案。
2. **稍后单次复测。** 打开浅色微信主窗口，选一个有文字气泡的聊天，保持画面稳定。运行下面的命令，只输出检测结果，不保存截图、不写入聊天档案，也不启动持续采集。

```sh
UV_PYTHON=3.12 uv run --with opencv-python-headless --with numpy python - <<'PY'
from collector.history import BlankFrame, boxes, capture_once
from collector.passive import title, viewport

try:
    _, frame = capture_once()
except BlankFrame as error:
    raise SystemExit(str(error))
print("窗口画面可读")
_, start, _, _ = title(frame)
chat = viewport(frame, start)
print("检测到的气泡数", len(list(boxes(chat))))
PY
```

3. **区分截图和识别问题。** 仍提示「微信窗口截图全透明」时，可保持暂停，稍后再试。若出现「窗口画面可读」但识别不到气泡，请检查聊天标题、浅色界面和文字气泡是否完整可见。气泡数量取决于当前画面，无需达到 6 个。
4. **恢复纯被动采集。** 能识别气泡后执行 `UV_PYTHON=3.12 ./run.sh --all --hours 1`，不加空闲补采或头像点击参数。切回微信，让一条未归档的文字消息稳定显示，再到[历史记录](http://127.0.0.1:18765/)核对是否新增。单次截图正常只能说明画面可读。

## 开发验证

以下操作使用测试数据。先完成三路采集环境配置并编译 Swift 工具。页面测试要求本机查看服务和 Chrome 已就绪。

```sh
../output/wechat/ai/env/bin/python -m unittest discover
```

如果尚未安装 Playwright，可用临时目录安装测试依赖，避免在项目中创建 Node 工程。

```sh
TEST_DIR=$(mktemp -d)
npm install --prefix "$TEST_DIR" playwright-core
NODE_PATH="$TEST_DIR/node_modules" node tests/test_desk.cjs
```

验证跟进中心时，在一个终端运行 `../output/wechat/ai/env/bin/python -m tests.library_fixture`，另一个终端使用上面的测试依赖运行 `NODE_PATH="$TEST_DIR/node_modules" node tests/test_focus.cjs`。测试使用 18769 端口和虚构记录，完成后可停止临时服务。

[返回首页](../README.md) · [更多采集模式](collection.md) · [工作助手使用说明](assistant.md)
