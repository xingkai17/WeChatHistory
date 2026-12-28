# Windows 10 / 11 微信 4.x 使用指南

[返回首页](../README.md) · [PC 页面指南](viewer.md) · [macOS 安装](install.md) · [Windows 自动化验证](https://github.com/xingkai17/WeChatHistory/actions/workflows/windows.yml)

Windows 版处于试用阶段。使用 Windows Graphics Capture 按窗口句柄读取微信主窗口，通过本地 RapidOCR 识别文本。仅观察当前聊天区和可见侧栏，不截取整个桌面，不点击头像、不滚动、不切换会话、不读剪贴板、不操作鼠标键盘。Windows 可能显示系统截图边框。若系统无法创建图形采集对象，程序只在确认目标窗口未设置显示保护后尝试读取该窗口客户区。不会对全透明或被拒绝的画面重复尝试其他截图接口。

## 1. 准备环境

- Windows 10 1903 及以上或 Windows 11，x64，微信 4.x 桌面客户端。不同微信版本、缩放和主题下的布局仍需真机验证。
- 安装 [Python 3.12 x64](https://www.python.org/downloads/windows/)，保留 Python Launcher。执行 `py -3.12 --version` 确认版本。若提示缺少运行库，检查 [Visual C++ x64 运行库](https://learn.microsoft.com/zh-cn/cpp/windows/latest-supported-vc-redist)。
- 下载并解压[项目 ZIP](https://github.com/xingkai17/WeChatHistory/archive/refs/heads/master.zip)，或使用 Git 克隆。放在有写权限且不会同步到云盘的个人目录，避免与其他账号共用上级目录。

打开含有 `windows.cmd` 的目录，在地址栏输入 `powershell` 并回车。后续每个终端都从这个目录启动。首次安装需要联网，完成后采集可离线运行。

```powershell
.\windows.cmd install
```

命令创建独立的 `.venv`，安装 Windows 专用依赖，检查 OCR 引擎并初始化档案。无需安装 Swift、Xcode 或 MLX。

## 2. 先验证窗口

打开微信浅色主窗口，保留左侧会话列表，选一个能看到文字气泡和输入区的单聊。关闭弹窗、收起右侧详情栏并停止滚动，建议把主窗口拉宽至 1000 像素以上。

```powershell
.\windows.cmd --check
```

看到「标题可识别」且气泡候选数大于零后再开始采集。自检不保存图片、会话名或正文，不启动持续采集。气泡数为零时，请换到有普通文字气泡的聊天重试。

## 3. 采集与查看

终端 A 运行下方命令。默认切到其他应用后，仍会尝试读取未最小化、可正常获取画面的微信窗口。保留终端运行。

```powershell
.\windows.cmd --hours 1
```

若只在微信位于前台时采集，改用 `.\windows.cmd --foreground --hours 1`。时长为 1 到 24 小时，同一数据目录只能启动一个持续采集器。锁屏、最小化或找不到唯一主窗口时暂停读取。

终端 B 启动独立的查看服务。

```powershell
.\windows.cmd viewer
```

- 打开[历史记录](http://127.0.0.1:18765/)，搜索刚在微信中显示的一句新消息。核对发送方向和群昵称。切换会话再返回，检查同一屏消息是否重复入库。
- 打开[采集覆盖](http://127.0.0.1:18765/#coverage)查看窗口状态。侧栏只保存可识别的预览，未展示的历史消息需要自己翻到聊天区并停留数秒。
- Windows 入口暂不采集系统通知横幅。可使用搜索、语言画像、规则分类和快捷草稿。默认不安装语义模型或生成模型，macOS 的 MLX 安装步骤不适用。

## 停止和隐私

在终端 A 按 `Ctrl+C`，或在另一个终端执行下面的停止命令。等待当前识别完成和进程退出。查看服务在终端 B 另按 `Ctrl+C` 停止。

```powershell
.\windows.cmd --stop
```

档案与项目目录同级，保存在 `..\output\wechat\`。数据库、预览和本人消息导出包含明文。查看页只监听本机回环地址，没有登录验证。在「账号管理」中可切换查看档案。更换采集目标前先停止采集，核对微信登录身份，点「设为采集账号」后重新启动采集。不要将数据目录、微信截图或终端中的私人信息提交到公开仓库。

## 常见问题

| 现象 | 处理方式 |
| --- | --- |
| 找不到 py 或依赖安装失败 | 检查 Python 3.12 x64 和 Launcher。安装完成后重新打开 PowerShell，再运行安装命令。 |
| unavailable | 确认微信已登录，主窗口标题为「微信」「WeChat」或「Weixin」，未最小化，无多个主窗口。 |
| paused / locked | 前台限定模式下切回微信，或解锁电脑后再观察。 |
| unstable、黑屏或自检失败 | 恢复默认浅色主题和微信字体大小，关闭弹窗，尝试 100% 系统缩放并放大窗口。受保护、透明或无法辨认的画面会跳过。 |
| 窗口正常但长期无新增 | 检查是否真的有新文字气泡。侧栏预览、视频和表情不等于聊天正文。请记录系统版本、微信版本、缩放比例及自检状态，反馈时无需提供私人聊天。 |
