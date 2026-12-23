# Multica Desktop Bridge

[English](README_EN.md) | 简体中文

将 **Multica** 守护进程（`multica daemon`）桥接到本地 **AI 桌面端**，让 Multica 派发的任务直接在桌面端 GUI 会话中运行——**复用桌面端登录态、左侧边栏实时会话界面、模型目录、Skills、MCP/插件与权限配置**，无需单独登录或维护 headless CLI。

本项目采用 **三层解耦架构**（原生启动器 → 协议适配 Shim → 桌面端后端契约），当前已完整实现并端到端实测 **Antigravity 桌面端**，并定义统一的 [`DesktopBackend`](adapters/base.py) 契约与扩展指南，提供实验性的 macOS Codex 桌面适配器和 Claude 扩展蓝图。

---

## 桌面端适配矩阵

| 目标桌面端 | 当前状态 | Multica `protocol_family` | 说明 |
|---|---|---|---|
| **Antigravity 桌面端** | ✅ 已实测可用（`v1.0.0`） | `antigravity` | 内置 Sidecar（`sidecar/server.py`）+ `agy-desktop-shim` |
| **Codex 桌面端 (macOS)** | 实验性 | `codex` | [原生队列适配器与验证范围](adapters/codex_desktop/README.md) · [可选私聊与 Vanish 预览（Vanish 需支持 vanishagentbot 的定制 CLI）](adapters/codex_desktop/README.md#optional-communication-preview) |
| **Claude 桌面端** | 📋 契约与扩展蓝图（欢迎 PR） | `claude` | 复用本仓启动器与 NDJSON 契约，见 [桌面端适配指南](docs/DESKTOP_ADAPTERS.md#claude-desktop-adapter-blueprint) |

> 本仓库坚持只发布经过端到端验证的实现，因此不会包含未经验证的 Codex/Claude 桌面端假实现；具体接口规范、安全隔离与 PR 验收清单见 [docs/DESKTOP_ADAPTERS.md](docs/DESKTOP_ADAPTERS.md)。

---

## 使用效果预览

> 以下截图均来自真实运行环境，敏感信息（Issue 单号、本地项目路径、端口、会话 UUID、无关项目）已打码或裁剪。

### 1. Antigravity 桌面端侧边栏（自动创建与续聊）
![Antigravity Desktop Sidebar](docs/images/01-desktop-sidebar.png)

### 2. CLI 状态检查与项目目录切换（`v1.1.0`）
![CLI Project Switching Demo](docs/images/02-cli-project-switching.png)

### 3. Sidecar 运行与多轮续聊日志
![Sidecar Lifecycle Log](docs/images/03-bridge-lifecycle-log.png)

---

## 核心特性

- **复用桌面端环境**：任务直接作为真实会话出现在桌面端侧边栏（Antigravity 自动命名 `[Multica] <ISSUE-KEY>` 并打上 `multica` 标签），支持多轮评论续聊。
- **三层可插拔架构**：统一的 `DesktopBackend` 契约（`/healthz`、`/v1/models`、`/v1/logs`、`/v1/run` NDJSON）解耦 Multica 协议与具体桌面端控制逻辑，方便扩展 Codex Desktop / Claude Desktop。
- **零第三方依赖**：Sidecar、Shim 与 Adapter 契约均仅使用 Python 标准库；原生启动器 `agy-desktop-shim.exe` 使用 Windows 自带的 `.NET Framework 4.0 csc.exe` 编译，无需额外安装 SDK。
- **绕过 Windows `.cmd` 转义坑**：使用原生 `.exe` 启动器转发参数，避免多行 Prompt、引号、`&`、`|`、`>` 被批处理解析破坏，并强制 `PYTHONUTF8=1`。
- **安全透传任务凭据**：将守护进程注入的 `MULTICA_*` 环境变量（含任务级 `mat_*` Token）写入临时文件 `<workdir>\.multica\task_env.ps1` 供桌面端终端点源加载，**不进入 Prompt 或聊天记录**，任务结束时在 `finally` 中自动删除。
- **完整流式协议兼容**：实现 Multica `antigravity` 协议家族（`--version`、`models`、`login --status`、`--print`、`--output-format stream-json|json|text`、`--input-format stream-json`、`--conversation`、`--print-timeout`），实时推送工具调用、回复增量与 token 用量。
- **可移植设计**：不硬编码个人用户名或 Python 绝对路径，支持环境变量、`sidecar.json`、`PATH` 自动定位 Python（自动跳过 `Microsoft\WindowsApps` 商店占位符）。
- **子代理与模型回退支持**：自动等待子代理唤醒回复；请求模型不可用时自动回退到桌面端默认模型。
- **支持切换项目目录**：通过 `CreateConversation(projectId=...)` 与 `bridge_config.json`，支持查看本地所有 Antigravity 项目、一键切换默认项目、按 Multica 工作空间绑定不同项目目录，以及单次运行通过 `--project` / `--cwd` / `--cwd-mode` 指定目标目录。

---

## 工作原理

```mermaid
flowchart LR
    M["Multica Server"] --> D["multica daemon"]
    D -->|"原生 *.exe 启动器"| S["Protocol Shim"]
    S -->|"HTTP + Bearer Token (127.0.0.1)"| B["Desktop Backend (/v1/run NDJSON)"]
    B --> A["Antigravity Desktop (✅ v1.0.0)"]
    B -.-> C["Codex Desktop (macOS preview)"]
    B -.-> L["Claude Desktop (📋 Blueprint)"]
    A -->|"transcript_full.jsonl"| B
    B -->|"NDJSON 流式事件"| S
    S -->|"stream-json / json / text"| D
    D -->|"回写状态与评论"| M
```

详细接口与生命周期见 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) 与 [docs/DESKTOP_ADAPTERS.md](docs/DESKTOP_ADAPTERS.md)。

---

## 目录结构

```text
multica-desktop-bridge/
├── adapters/
│   ├── base.py                   # 通用 DesktopBackend 契约与事件构造函数
│   └── README.md                 # 新增桌面端后端指南
├── sidecar/                      # Antigravity Desktop 参考实现（已实测）
│   ├── sidecar.json              # Antigravity Sidecar 清单模板
│   ├── server.py                 # Sidecar 主程序（本地 HTTP + NDJSON API）
│   ├── agy-desktop-shim.py       # Multica antigravity 协议适配层
│   └── shim_launcher.cs          # Windows 原生启动器源码
├── scripts/
│   ├── install.ps1               # Windows 一键安装脚本（Antigravity Desktop）
│   ├── build.ps1                 # 编译 agy-desktop-shim.exe
│   └── uninstall.ps1             # 卸载 / 禁用脚本
├── examples/
│   ├── antigravity-config.snippet.json
│   └── multica-config.snippet.json
├── docs/
│   ├── ARCHITECTURE.md           # 架构与协议详解
│   └── DESKTOP_ADAPTERS.md       # Antigravity / Codex / Claude 桌面端适配指南
├── .github/workflows/ci.yml      # GitHub Actions 语法与构建校验
├── CONTRIBUTING.md
├── CHANGELOG.md
└── LICENSE
```

> Release 压缩包中已预编译包含 `sidecar/agy-desktop-shim.exe`；从 Git 源码克隆安装时，`install.ps1` 会自动调用系统 `csc.exe` 现场编译。

---

## 环境要求（Antigravity Desktop）

- **操作系统**：Windows 10 / 11（64 位）
- **Antigravity 桌面端**：已安装并登录
- **Python**：3.9+（安装时避免使用 Windows Store 空壳占位符）
- **Multica CLI**：已安装并完成登录（如 `multica login`）
- **.NET Framework 4.0 `csc.exe`**：Windows 默认自带（用于编译 `shim_launcher.cs`）

---

## 快速安装（Antigravity Desktop）

### 方式一：一键安装脚本（推荐）

在仓库根目录或解压目录打开 PowerShell 执行：

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\install.ps1
```

脚本会自动完成以下操作：
1. 自动探测本机可用的 Python 3.9+（跳过 `WindowsApps` 占位符）；
2. 将 Sidecar 文件复制到 `%USERPROFILE%\.gemini\config\sidecars\multica-bridge\`；
3. 将检测到的 Python 绝对路径写入目标目录的 `sidecar.json`（UTF-8 无 BOM）；
4. 使用 `csc.exe` 编译原生 `agy-desktop-shim.exe`（若使用含预编译 `.exe` 的压缩包且无 `csc.exe`，自动回退复制预编译文件，也可加 `-SkipBuild`）；
5. 自动备份并更新 `%USERPROFILE%\.gemini\config\config.json`，启用 `sidecars.multica-bridge`；
6. 执行 `--version` 冒烟测试并打印下一步 Multica 注册命令。

常用可选参数：
- `-PythonPath "C:\Path\To\python.exe"`：手动指定 Python 路径
- `-TargetDir "D:\custom\multica-bridge"`：自定义安装目录
- `-SkipBuild`：跳过编译（使用包内预编译的 `agy-desktop-shim.exe`）
- `-SkipConfig`：不自动修改 Antigravity `config.json`

### 方式二：手动安装

1. 将 `sidecar/` 目录下的 `sidecar.json`、`server.py`、`agy-desktop-shim.py`、`shim_launcher.cs` 复制到：
   `%USERPROFILE%\.gemini\config\sidecars\multica-bridge\`
2. 修改 `sidecar.json` 的 `"command"` 字段为本机真实 `python.exe` 路径（注意 JSON 双反斜杠转义，且保存为 **UTF-8 无 BOM**）。
3. 编译启动器：
   ```powershell
   .\scripts\build.ps1 -SourcePath "$env:USERPROFILE\.gemini\config\sidecars\multica-bridge\shim_launcher.cs" -OutputPath "$env:USERPROFILE\.gemini\config\sidecars\multica-bridge\agy-desktop-shim.exe"
   ```
4. 参考 [examples/antigravity-config.snippet.json](examples/antigravity-config.snippet.json)，在 `%USERPROFILE%\.gemini\config\config.json` 中合并 `sidecars.multica-bridge`（`enabled: true`, `schemaVersion: 1`）。

---

## 接入 Multica

### 1. 重启 Antigravity 桌面端
重启后，Antigravity 会自动拉起 `multica-bridge` Sidecar（`restart_policy: always`）。

验证 Sidecar 是否就绪：
```powershell
& "$env:USERPROFILE\.gemini\config\sidecars\multica-bridge\agy-desktop-shim.exe" login --status
& "$env:USERPROFILE\.gemini\config\sidecars\multica-bridge\agy-desktop-shim.exe" models
```
输出 `Signed in via Antigravity Desktop Bridge.` 即代表就绪。

### 2. 注册 Custom Runtime Profile 并绑定本机路径

```powershell
# 1) 在当前工作空间创建一个基于 antigravity 协议的 Runtime Profile（记下返回的 id）
multica runtime profile create `
  --display-name "Antigravity Desktop" `
  --command-name "agy-desktop-shim" `
  --protocol-family "antigravity" `
  --description "Bridge Multica daemon to local Antigravity Desktop app"

# 2) 将该 Profile 绑定到本机的 agy-desktop-shim.exe（仅影响本机 ~/.multica/config.json）
multica runtime profile set-path <PROFILE_ID> --path "$env:USERPROFILE\.gemini\config\sidecars\multica-bridge\agy-desktop-shim.exe"
```

也可参考 [examples/multica-config.snippet.json](examples/multica-config.snippet.json)。

### 3. 启动守护进程

```powershell
multica daemon restart
# 可选：开启开机/登录自启
multica daemon autostart enable
```

在 Multica 网页端查看 Runtimes，确认出现 `online` 状态的 `Antigravity Desktop`，即可创建智能体（Agent）并选择该 Runtime。

> **重要提示**：在 Multica 中将 Issue 从「待办」移到「进行中」**本身不会自动触发智能体执行**，必须把该 Issue 的**经办人（Assignee）**指派给对应智能体（或在评论中触发）。

---

## 切换项目目录（Project Switching）

默认情况下，新创建的会话会落在 Sidecar 自身绑定的项目里。现在你可以通过 `agy-desktop-shim.exe`（或 Sidecar HTTP API）随时切换到任意项目目录：

### 1. 查看本地已注册的 Antigravity 项目
```powershell
& "$env:USERPROFILE\.gemini\config\sidecars\multica-bridge\agy-desktop-shim.exe" projects
& "$env:USERPROFILE\.gemini\config\sidecars\multica-bridge\agy-desktop-shim.exe" current-project
```

### 2. 切换默认项目目录（持久化到 `data/bridge_config.json`）
支持传 **项目名称 / 项目 UUID / 本地目录路径**：
```powershell
# 按项目名切换（推荐）
& "$env:USERPROFILE\.gemini\config\sidecars\multica-bridge\agy-desktop-shim.exe" use-project my-service

# 按本地目录切换，并让默认工作目录也切换到该项目目录（cwd_mode=project）
& "$env:USERPROFILE\.gemini\config\sidecars\multica-bridge\agy-desktop-shim.exe" use-project "D:\Code\my-service" --cwd-mode project

# 按 Multica Workspace 绑定不同的项目目录（多空间并行工作）
& "$env:USERPROFILE\.gemini\config\sidecars\multica-bridge\agy-desktop-shim.exe" use-project my-frontend --workspace <MULTICA_WORKSPACE_ID>

# 清除默认覆盖，恢复使用 Sidecar 自身绑定的项目
& "$env:USERPROFILE\.gemini\config\sidecars\multica-bridge\agy-desktop-shim.exe" use-project --clear
```

### 3. 单次运行指定项目与工作目录
```powershell
& "$env:USERPROFILE\.gemini\config\sidecars\multica-bridge\agy-desktop-shim.exe" `
  --project "D:\Code\my-service" --cwd-mode project -p "运行测试并汇总结果"
```
也支持通过环境变量 `MULTICA_BRIDGE_PROJECT` 与 `MULTICA_BRIDGE_CWD_MODE`（`daemon` | `project`）覆盖。

### 解析优先级（从高到低）
1. 请求显式传入的 `--project` / `project` / `MULTICA_BRIDGE_PROJECT`
2. 请求 `cwd` 命中某个已注册非 Sidecar Antigravity 项目目录（最长路径前缀匹配）
3. `bridge_config.json` 中的 `workspace_mappings[MULTICA_WORKSPACE_ID]`
4. `bridge_config.json` 中的 `default_project_id` / `default_cwd`
5. Sidecar 自身的 `ANTIGRAVITY_PROJECT_ID`

> **`cwd_mode` 说明**：默认 `daemon`（保留 Multica 守护进程分配的临时 git worktree 作为工作目录，同时把会话归入目标 Antigravity 项目并提示项目目录）；设为 `project` 时直接将工作目录切换为目标项目目录。

---

## 扩展适配 Codex 桌面端 / Claude 桌面端

本项目将 **桌面端通信协议** 抽象为 [`adapters/base.py`](adapters/base.py) 中的 `DesktopBackend` 契约，只需实现一个仅监听 `127.0.0.1` 的适配后端 + 对应的协议 Shim，即可复用本仓的 Windows 原生启动器、`runtime.json` 发现与 `task_env.ps1` 凭据隔离机制：

- **Codex 桌面端适配步骤**：详见 [docs/DESKTOP_ADAPTERS.md#codex-desktop-adapter-blueprint](docs/DESKTOP_ADAPTERS.md#codex-desktop-adapter-blueprint)
- **Claude 桌面端适配步骤**：详见 [docs/DESKTOP_ADAPTERS.md#claude-desktop-adapter-blueprint](docs/DESKTOP_ADAPTERS.md#claude-desktop-adapter-blueprint)

---

## 日志与排查

| 用途 | 路径 |
|---|---|
| Sidecar 运行日志 | `%USERPROFILE%\.gemini\antigravity\sidecar_data\multica-bridge\data\server.log` |
| Shim 调用日志 | `%USERPROFILE%\.gemini\antigravity\sidecar_data\multica-bridge\data\shim.log` |
| 运行时端口/令牌文件 | `%USERPROFILE%\.gemini\antigravity\sidecar_data\multica-bridge\data\runtime.json` |
| Multica 守护进程日志 | `%USERPROFILE%\.multica\daemon.log` |

### 常见问题

1. **`Antigravity Desktop Bridge Sidecar (multica-bridge) 未运行`**
   - 确认 Antigravity 桌面端已打开且 `%USERPROFILE%\.gemini\config\config.json` 中 `sidecars.multica-bridge.enabled` 为 `true`。
   - 检查 `sidecar.json` 中 `"command"` 是否指向真实 `python.exe`（不能是 `WindowsApps` 占位符），且文件为 **UTF-8 无 BOM**。
2. **`multica-bridge Sidecar 未获取到 ANTIGRAVITY_LS_ADDRESS`**
   - 不要直接手动运行 `server.py`；必须由 Antigravity 桌面端作为 Sidecar 拉起，才会注入 `ANTIGRAVITY_LS_ADDRESS` / `ANTIGRAVITY_CSRF_TOKEN` / `ANTIGRAVITY_AGENTAPI_EXE`。
3. **指定特定 Python 解释器**
   - 可设置环境变量 `MULTICA_BRIDGE_PYTHON` 指向目标 `python.exe`，`agy-desktop-shim.exe` 会优先使用它。
4. **分享前注意事项**
   - **切勿**分享 `runtime.json`、`task_env.ps1`、`*.log`、`events/`、`~/.multica/config.json` 或 `~/.gemini/config/config.json`（包含本机 Token、工作空间 ID 或会话记录）。

---

## 安全机制

- 后端服务 **仅监听 `127.0.0.1` 本地回环地址**。
- 每次启动生成全新的 48 位随机十六进制 Bearer Token，除 `/healthz` 外所有接口均强制鉴权。
- 任务级 `mat_*` Token 仅写入 `<workdir>\.multica\task_env.ps1`，不写入 Prompt 或聊天记录，并在调用结束后 `finally` 块中自动删除。

---

## 卸载

```powershell
# 仅禁用，保留文件
powershell -ExecutionPolicy Bypass -File .\scripts\uninstall.ps1 -DisableOnly

# 移除 Sidecar 文件与配置（保留日志）
powershell -ExecutionPolicy Bypass -File .\scripts\uninstall.ps1

# 彻底移除（含日志和 runtime.json）
powershell -ExecutionPolicy Bypass -File .\scripts\uninstall.ps1 -RemoveData

# 清理 Multica 本机路径绑定
multica runtime profile unset-path <PROFILE_ID>
```

---

## 贡献与许可

欢迎提交 Issue 或 Pull Request（特别欢迎贡献 **Codex Desktop** 和 **Claude Desktop** 适配器实现），详情见 [CONTRIBUTING.md](CONTRIBUTING.md)。  
本项目基于 [MIT License](LICENSE) 开源。
