<div align="center">

# a2ac

### OpenAI / ChatGPT 账号 → 本地 OpenAI OAuth JSON 凭据文件

将你拥有或明确获授权管理的 **OpenAI / ChatGPT 账号登录信息（邮箱、密码及可选的 2FA 验证器密钥）**，通过浏览器登录与 OpenAI Platform OAuth 授权，导出为**同一账号的本地 JSON 令牌文件**。提供中文 WebUI 和可脚本化的命令行。

**本机 WebUI · 有限重试 · 固定代理 · 断点续跑 · 脱敏报告**

[转换关系](#转换关系) · [快速开始](#快速开始) · [工作台](#工作台) · [命令行](#命令行) · [安全边界](SECURITY.md)

</div>

## 转换关系

| 阶段 | 实际内容 |
| --- | --- |
| 输入：已有账号 | OpenAI / ChatGPT 账号的登录邮箱、登录密码，以及可选的 2FA 验证器 Base32 密钥；按[输入格式](#1-导入与校验)整理为 TXT，也可直接粘贴 |
| 处理：登录与授权 | 每个账号使用独立浏览器上下文，通过内置的 OpenAI Platform OAuth / PKCE 流程登录并交换令牌；不是只把 TXT 改写成 JSON，实际导出需要联网授权 |
| 输出：账号凭据文件 | 每个成功授权的账号对应一个 `openai-<稳定哈希>.json`，`type` 为 `openai`；默认保存在 `output` 目录 |

导出 JSON 包含 `access_token`、`refresh_token`、`id_token`、`email`、`account_id`、`expired` 和 `last_refresh`，以及类型标记 `type`。`account_id` 从授权响应中读取，未提供时为空字符串；不会编造账号 ID。文件名不直接显示邮箱，但文件内容仍包含邮箱和敏感令牌。

**转换的是账号的凭据形式，不是账号身份。** 不会创建、迁移、合并或升级账号，也不生成 API Key。当前实现使用 OpenAI Platform OAuth，**不是 ChatGPT → Codex 账号转换，也不是 Codex 专用授权导出**；是否可供某个下游客户端使用，取决于该客户端接受的授权来源与文件格式，不能只凭 JSON 外形判断兼容。


<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/workbench-dark.png">
  <img src="docs/images/workbench-light.png" alt="a2ac 中文工作台：左侧导入与设置，右侧真实任务进度、逐行结果和脱敏报告下载" width="1440">
</picture>

*截图来自实际运行的工作台与本机合成 OAuth 测试服务，不代表真实线上账号的授权结果。支持浅色、深色和窄屏布局。*

> **只处理你拥有或明确获授权管理的账号。** 输入包含密码及可能的验证器密钥，导出 JSON 包含访问令牌。请像保管密码一样保管它们，不要提交到 GitHub。本工具不是 OpenAI 官方产品，不提供账号注册、验证码代收、人机验证绕过、代理轮换或限流规避。

## 能做什么

| 环节 | 能力 |
| --- | --- |
| 导入 | 拖拽 UTF-8 TXT，或直接粘贴；校验格式、重复邮箱和 2FA 密钥，按源文件行号定位问题 |
| 配置 | 浏览器、输出目录、单账号超时、条数限制、固定 HTTP 代理与有限重试 |
| 运行 | 串行处理、实时进度、逐行结果、失败筛选、停止当前任务 |
| 继续 | 默认跳过完整且账号匹配的已有导出；异常文件不静默覆盖，可显式重新授权 |
| 交付 | 每个账号一个稳定哈希命名的 JSON，每批一份脱敏报告，WebUI 可下载报告 |
| 排查 | 离线环境检查、固定错误码、最近活动；最近 12 个任务保留在当前服务内存中 |
| 自动化 | 中文 CLI、退出码、JSON Lines；不依赖 WebUI |

## 快速开始

需要 **Python 3.11+**，以及 Chrome / Edge，或 Playwright Chromium。输出文件系统需要支持硬链接（如 NTFS）；输出路径及其祖先不能使用符号链接、Windows junction 或其他重解析点。

从仓库根目录，在 Windows PowerShell 依次执行：

```powershell
python -m venv .venv
```

```powershell
.\.venv\Scripts\python.exe -m pip install .
```

```powershell
.\.venv\Scripts\python.exe -m a2ac ui
```

工具会启动仅监听 `127.0.0.1` 的服务并打开浏览器。若没有自动打开，使用终端打印的完整本机链接。**链接包含本地会话权限，不要分享或截图传播。**

- 不需要激活虚拟环境；安装后也可使用 `.\.venv\Scripts\a2ac.exe`。
- macOS / Linux 将解释器路径换为 `.venv/bin/python`，参数相同。
- 若没有可用浏览器，安装 Chromium：

```powershell
.\.venv\Scripts\python.exe -m playwright install chromium
```

端口占用时，指定另一个端口；不想自动打开浏览器可加 `--no-open`：

```powershell
.\.venv\Scripts\python.exe -m a2ac ui --port 8766 --no-open
```

`--port 0` 自动选择空闲端口。退出服务使用终端 `Ctrl+C`。

## 工作台

### 1. 导入与校验

每行由 **邮箱、密码、2FA 验证器 Base32 密钥** 三段组成，用四个连字符分隔。第三段不是当前六位验证码；没有 2FA 时也要保留末尾分隔符。

```text
owner@example.invalid----example-password----
```

上面是虚构示例。支持 UTF-8 BOM、空行和邮箱加号；重复邮箱按大小写不敏感处理。WebUI 每批最多 **1,000 个账号 / 10 MiB**。指定条数限制前仍会校验整个输入。

“校验格式”只访问本机服务，不登录账号、不创建输出目录，也不证明密码或令牌有效。预览只显示源文件行号，不展开原始记录。

### 2. 先跑一条

首次运行建议将“本次条数”设为 `1`，保留可见浏览器。默认按 Chrome → Edge → Chromium 顺序选择。

提交成功后，原始文本、文件内容与代理密码从页面清空。输出目录会在启动浏览器前接受真实写入预检；预检文件自动清理。相对路径以启动工具的目录为基准。

### 3. 观察、停止与继续

- **任务现场**显示实际进度、源行结果、尝试次数和脱敏失败原因，可按状态筛选。
- **停止任务**是协作式停止：已完成导出保留，未处理条目取消。正在进行的浏览器启动、导航或令牌请求可能需要等当前超时结束，不保证瞬停。
- **关闭网页不会停止后台任务**；刷新同一标签页可恢复。服务退出后，内存历史清空，本地文件保留。
- **继续运行**时重新导入同一份输入；完整且邮箱匹配的已有导出会跳过。
- **覆盖已有导出**会重新登录，只有新文件写入成功后才替换旧文件。

已有导出检查只验证结构、必需令牌字段和邮箱，**不验证签名、有效期或远端可用性**。

### 4. 下载报告

报告只含序号、源行、状态、固定错误码、尝试次数及哈希文件名，不含邮箱、密码、2FA 密钥、代理认证或令牌。**下载报告不会下载令牌文件**；令牌文件仍在本地输出目录中。

正常完成或 WebUI 协作式停止后，会写出 `report-<时间>-<随机值>.json`。如果磁盘写入失败，界面可能仍能下载保留在内存中的报告。浏览器清理失败不会丢弃已完成的结果，报告会附带脱敏 `warnings`（例如 `browser_cleanup_failed`）；此时请检查残留窗口。强制结束进程或 CLI 中断不保证写出报告。

## 重试与代理

### 有限重试，而不是反复登录

只在**尚未填写认证信息或提交授权同意**时，重试临时浏览器导航错误或等待超时：

- 最多额外重试 `0–3` 次，每次使用新的浏览器上下文及 OAuth 会话。
- 退避为 `2 / 4 / 8` 秒，可被停止请求打断。
- CLI 默认 `0` 次；WebUI 默认 `1` 次，可在界面修改。
- 密码错误、人机验证、短信 / 邮件验证和限流均不重试。
- 授权码只交换一次；令牌请求失败时不重放授权码。
- 收到限流后，不再提交后续账号。

### 一个固定 HTTP 代理

在工作台展开“固定 HTTP 代理”，启用后填写 `http://主机:端口`，用户名与密码单独填写。浏览器上下文与令牌交换使用同一配置；代理故障不会自动切换为直连。

仅支持 HTTP 代理地址，不支持 SOCKS、代理轮换或在 URL 中嵌入凭据。连接 HTTPS 授权服务时仍启用 TLS 验证。HTTP 代理的认证会发送给该代理，请只使用你信任的代理。

未指定代理时，令牌请求不继承系统代理；浏览器默认行为受本机 Chromium / 系统网络设置影响。

## 命令行

**仅本地校验**（不启动浏览器、不联网、不创建输出目录）：

```powershell
.\.venv\Scripts\python.exe -m a2ac .\accounts.txt --check
```

**先处理一个账号**：

```powershell
.\.venv\Scripts\python.exe -m a2ac .\accounts.txt --limit 1
```

**固定代理与有限重试**：

```powershell
.\.venv\Scripts\python.exe -m a2ac .\accounts.txt --out .\output --proxy http://127.0.0.1:7890 --retries 1
```

CLI 代理认证通过 `A2AC_PROXY_USERNAME` / `A2AC_PROXY_PASSWORD` 环境变量提供，不接受命令行密码参数。不要把真实密码写入脚本、终端历史或 Git 仓库；不熟悉环境变量时，优先使用 WebUI 的独立密码框。

| 参数 | 作用 |
| --- | --- |
| `ui` | 启动本机 WebUI；支持 `--port`、`--no-open` |
| `--help` / `--version` | 帮助及版本，不需要账号文件 |
| `--check` | 仅本地校验输入和配置 |
| `--out PATH` | 输出目录，默认 `output` |
| `--limit N` | 只处理前 N 个账号，必须为正整数 |
| `--browser auto/chrome/msedge/chromium` | 选择浏览器，默认 `auto` |
| `--headless` | 隐藏浏览器，默认显示，不提供任何规避措施 |
| `--timeout N` | 登录等待 10–600 秒，默认 120；不含浏览器启动、退避和令牌请求 |
| `--retries N` | 额外安全重试 0–3 次，CLI 默认 0 |
| `--proxy URL` | 显式固定 HTTP 代理 |
| `--overwrite` | 重新授权，成功后替换已有导出 |
| `--json` | 运行事件输出为 JSON Lines |

### 脚本集成

```powershell
.\.venv\Scripts\python.exe -m a2ac .\accounts.txt --json
```

标准输出每行一个 JSON 对象，不混入说明文字：

| 事件 | 内容 |
| --- | --- |
| `start` | 处理数量和输出目录 |
| `progress` | 序号、源行、状态；重试时附 `attempt`、`delay` 和错误码 |
| `summary` | 总数、成功、失败、跳过数量，及报告绝对路径 |
| `check` | `--check --json` 的校验结果 |
| `error` | 运行级错误码及可用的行号 |

不带 `--json` 的 `--check` 保留兼容输出：`{"valid": true, "accounts": 1}`。参数语法错误遵循 argparse 约定，在标准错误输出用法。

退出码：`0` 全部成功 / 跳过或校验通过；`1` 批次中存在失败；`2` 输入、参数、环境或写入等运行级错误；`130` 用户中断。

## 常见问题

| 提示 | 建议 |
| --- | --- |
| `unauthorized` / 本页会话失效 | 从当前终端重新打开完整链接；无痕模式或禁用会话存储时，刷新后可能需要重新打开 |
| `input_unreadable` / `invalid_record` | 检查 UTF-8 编码、三段格式及提示的源行 |
| `invalid_totp_secret` | 使用验证器 Base32 密钥，不是当前六位验证码 |
| `invalid_proxy` | 使用带端口的 HTTP 地址，认证信息单独配置 |
| `browser_unavailable` | 安装 Chrome / Edge，或执行 Playwright Chromium 安装命令 |
| `output_unwritable` / `unsafe_output_path` | 选择可写的真实本地目录，检查硬链接支持、权限及磁盘空间 |
| `invalid_existing_export` | 检查已有文件；需要重新授权时显式选择覆盖 |
| `challenge_required` / `extra_verification_required` | 工具不会处理这些验证，不会代收验证码；自行检查账号与服务要求 |
| `login_rejected` | 核对凭据，不要连续尝试 |
| `rate_limited` / `token_http_429` | 本批次停止继续登录，遵守服务限制，等待后再手动运行 |
| `token_network_error` | 检查网络与固定代理；授权码不会自动重放 |

环境检查只检查本机依赖与浏览器文件，**不测试代理连通性或线上服务状态**。不要将本地控制台经反向代理、端口转发或公网隧道分享给别人。

## 开发与验证

```powershell
.\.venv\Scripts\python.exe -m pip install -e . build "setuptools>=77"
```

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

测试使用虚构账号、回环 HTTP 服务和真实 Chrome，不访问真实账号。测试套件需要 **Chrome**（程序运行本身还支持 Edge / Chromium）。安装 `build` 后，打包测试会从干净源码构建 wheel，并在源码目录之外验证网页资源可用；未安装时该项会明确跳过。GitHub Actions 配置了 Ubuntu / Python 3.11 和 Windows / Python 3.14 的验证。

目录结构：

```text
a2ac/
  cli.py        命令行入口
  webui.py      仅本机 HTTP 服务与访问校验
  jobs.py       单任务后台工作器与脱敏内存历史
  web/          原生 HTML / CSS / JavaScript 工作台
  runtime.py    共享运行设置、代理校验
  browser.py    独立浏览器上下文与正常登录步骤
  oauth.py      PKCE、回调绑定与导出记录
  runner.py     串行处理、有限重试与取消
  storage.py    写入预检与原子文件发布
  transport.py  TLS 校验、固定代理、禁止重定向的令牌请求
tests/          单元测试、回环集成测试、真实浏览器与打包测试
```

仓库使用 `.gitignore` **允许列表**，未知文件默认忽略。公开内容仅包括源码、测试、指定文档 / 配置和已检查的界面截图。不要用 `git add -f` 绕过保护。Python 包只包含应用及明确列出的三份网页资源，不包含截图、账号或运行输出。

---

服务页面与 OAuth 端点可能发生变化。本地模拟流程通过，不代表线上服务会接受任何账号，也不保证令牌可用于任意客户端。完整授权边界、数据保护说明和泄漏处置见 **[SECURITY.md](SECURITY.md)**。
