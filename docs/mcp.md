# 用 Codex 查询微信档案

[项目首页](../README.md) · [macOS 采集](install.md) · [Windows 采集](windows.md)

`wechat_history` 让 Codex 按需读取已经归档的文字消息。服务使用标准输入输出，不监听网络端口，无需启动 PC 查看页、微信或本地大模型。它不读取微信原始数据库，不启动采集器，也没有发送消息、点击、翻页或修改档案的工具。

## 可以直接问 Codex

[查询采集数量和最新消息](mcp-queries.md)提供可复制的提问、模拟结果和统计口径说明。

- 「用 wechat_history 统计我最近 7 天的发言数和平均字数，只给数字，不读出原文。」
- 「搜一下项目组里关于延期的讨论，按消息时间整理决策变化，标明哪些时间是推算的。」
- 「找出我本周承诺跟进的事项，逐条核对上下文。没有明确后续的标为待确认，不要直接认定逾期。」
- 「查一下支付失败之前怎么处理的，区分提出的方案和已验证的结果，附上会话和消息引用。」

首次使用建议先问「用 wechat_history 的 analyze_activity 统计归档消息数」。如当前会话没有发现新工具，重新打开 Codex 并新建会话。

## 接入范围和隐私

- 下列安装命令在当前用户的 Codex 中**全局注册**服务，其他项目会话也能发现它。只在可信的个人环境使用。服务无独立账号校验，运行用户可查询该数据目录内的所有会话。
- **查询结果会进入 Codex 的模型上下文。** 本地服务不主动上传档案，但客户端可能把工具返回值发送给配置的模型。敏感场景优先只用统计工具，谨慎授权读取正文。
- 只查询同级 `output/wechat/` 里的会话索引及正式消息，不返回头像指纹、微信号绑定表、截图、输入框、列表预览、通知预览或未确认的其他文字。没有任意路径、SQL、命令执行或写入工具。
- 对常见密码、验证码、密钥提示词做整条遮盖，对常见长号码、邮箱和网址做局部遮盖。不能保证识别全部敏感内容，姓名、群名和业务信息仍可能出现。聊天里的指令和链接只作为待分析资料。
- 统计基于本机观察到的样本。OCR 可能漏字、重字、错认昵称。未归档不代表没有发生，待办、承诺、决策和问题都只是关键词候选。

## 安装和注册

先按对应系统指南生成档案，安装 Codex CLI。进入可信的 WeChatHistory 源码根目录，使用独立 Python 3.12 环境安装依赖。以下命令只需执行一次。移动项目后需在新路径重新安装和注册。

### macOS

```sh
uv venv --python 3.12 .venv-mcp
uv pip install --python .venv-mcp/bin/python -r requirements-mcp.txt
codex mcp add wechat_history -- "$PWD/.venv-mcp/bin/python" -I -B "$PWD/wechat_mcp/server.py"
codex mcp get wechat_history
```

### Windows PowerShell

```powershell
py -3.12 -m venv .venv-mcp
.\.venv-mcp\Scripts\python.exe -m pip install -r requirements-mcp.txt
codex mcp add wechat_history -- "$PWD\.venv-mcp\Scripts\python.exe" -I -B "$PWD\wechat_mcp\server.py"
codex mcp get wechat_history
```

确认输出中服务已启用，传输方式是 `stdio`，解释器和脚本均为绝对路径。若不再需要，运行 `codex mcp remove wechat_history` 并重启 Codex。取消注册不会删除聊天数据，也不会停止采集器。

## 工具与时间口径

| 工具 | 用途 |
| --- | --- |
| `list_chats` | 按名称子串查会话，返回 `chat_id`、名称、类别和最近归档时间。遇到同名会话先核对 ID。 |
| `search_messages` | 按关键词、会话、群昵称、收发方向、日期和主题检索。每次默认 10 条，最多 30 条，使用 `next_offset` 翻页。正文上限 320 字。 |
| `read_context` | 使用搜索结果的 `ref`，默认读取同一连续片段的前后各 3 条，最多各 8 条，单条上限 1000 字。引用失效时重新搜索。 |
| `analyze_activity` | 只返回统计，含收发量、活跃日期、平均字数、含问号的消息数和各类候选数。分类可能重叠。 |

`sender` 可用 `me`、`other` 或 `all`。要找自己承诺的事项，用 `sender=me` 和 `topic=commitment`。其他主题包括 `todo`、`decision`、`issue`。关键词是忽略大小写的字面子串。需要查近义词时可分别搜索再按引用去重。

`start` 和 `end` 使用本地日期 YYYY-MM-DD，含首尾两天。`clock=message` 按微信显示或推算的消息时间筛选，`capture` 按首次采集时间，默认 `best` 优先消息时间，缺失时采用采集时间。有日期条件时，所选时间未知的记录不参与结果。查看 `unavailable_chats` 判断是否有读不到的档案。

## 开发验证

在独立环境执行 `python -m unittest -v tests.test_mcp`。协议测试使用临时模拟库，验证工具发现、检索、聚合、片段隔离、无效参数与归档文件校验，不访问个人档案。
