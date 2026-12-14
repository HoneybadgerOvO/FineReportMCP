# FineReport MCP (`finereport-mcp`)

> 新手上手与 Antigravity / WorkBuddy / 小e 挂载指南，请见 [完整实战使用教程](USER_GUIDE.md)。

面向 **FineReport 11.x**（兼容设计器本地 `reportlets/` 与内置/测试服决策平台）的 FastMCP Server，内置 SQL/JS/FRM 静态门禁，让 AI 安全接管从「只读查库 → 解析/新建报表 → 参数同步 → 门禁改写 → 预览验收」的完整开发链路。

## 核心特性

1. **防覆盖、防破坏**：所有写操作默认生成带版本号的新文件（如 `sales_v2.cpt`），不覆盖原版文件，防止与设计器内存打开中的模板产生冲突；写盘前强制规范 UTF-8 无 BOM + 纯 LF 换行并复检 XML 合法性。
2. **零外部依赖的内置门禁**：包内直接内置 `SQL`（S01–S12，支持 `dataset` / `writeback` / `proc` 与 `${if(...)}` 动态参数）、`JS`（J01–J11，含可选 `node --check`、`frm` 误用 `contentPane.` 告警）及 `.frm` 校验规则，FAIL 直接阻断落盘。若环境额外配置了 `FR_FRM_SKILL_DIR`，可联动更细粒度的 `.frm` 门禁。
3. **从 SQL 一键生成 `.cpt` 与三处参数同步**：支持通过 `fr_create_cpt_from_sql` 从零生成标准可预览 `.cpt` 报表，以及通过 `fr_upsert_param` 同步更新数据集参数、模板参数与参数面板控件。
4. **只读探库与试跑**：`fr_db_probe` 与 `fr_db_dry_run` 仅允许 `SELECT/WITH/PRAGMA` 等只读语句，SQLite 使用 `?mode=ro` 只读打开；读取 `finedb` 时自动屏蔽用户名、密码等凭据字段。
5. **路径安全边界**：所有 `viewlet` 操作严格限制在 `FR_REPORTLETS_DIR` 目录内，拒绝 `..` 路径穿越。

## 工具清单（13 Tools + 2 Resources）

| 分类 | 工具 / 资源 | 说明 |
|---|---|---|
| 环境与目录 | `fr_env_status`、`fr_list_templates` | 检查目录、预览服务、脱敏数据源与门禁状态；列出可用模板 |
| 模板解析与审计 | `fr_inspect_template`、`fr_validate_template` | 抽取数据集 SQL、参数、控件、JS 事件与参数一致性；一键全量审计 |
| 新建与改写 | `fr_create_cpt_from_sql`、`fr_upsert_param`、`fr_clone_template`、`fr_patch_dataset_sql`、`fr_patch_js_event` | 新建 `.cpt`、同步参数三处一致、克隆与定点替换 SQL/JS（全走门禁且不覆盖原文件） |
| 只读数据库 | `fr_db_probe`、`fr_db_dry_run` | 直连内置 `FRDemo.db` SQLite 或外部库（无 DSN 时自动降级输出只读探查 SQL） |
| 预览验收 | `fr_preview_check`、`fr_preview_screenshot` | 校验预览接口（支持 `token/login` 自动鉴权与 `11300001` 诊断）与可选 Playwright 截图 |
| 只读资源 | `finereport://env/datasources`、`finereport://templates/catalog` | 脱敏数据源列表与模板目录树 |

## 安装与配置

### 方式一：独立版 EXE（零门槛，无需安装 Python，推荐普通用户）

从 GitHub Releases 下载 **`FineReport-MCP.exe`**（单文件可执行程序，同时内置图形配置向导与 STDIO MCP 服务）：

1. **直接双击运行 `FineReport-MCP.exe`**，弹出中文可视化配置界面；
2. 点击「浏览...」选择 FineReport 安装目录（自动识别 `reportlets` 模板目录与 `FRDemo.db`），按需填写决策平台账号或外部只读 DSN；
3. 勾选目标客户端（支持 **Antigravity** / **WorkBuddy** / **Claude Desktop**），点击 **「一键保存并挂载」**（写入前自动备份原配置，保留已有其他 MCP；使用「小e」等其他客户端可点「复制通用 JSON」）。

> 在已安装客户端后刷新或重启 MCP 服务即可开始使用。该独立版内置双模入口：双击无参数启动界面，客户端调用时自动以 `FineReport-MCP.exe --serve` 拉起 STDIO MCP 服务，无需本机配置 Python。

### 方式二：源码双击启动（Windows `setup.cmd`）

如果你克隆了本仓库且本机装有 Python 3.10+，直接**双击根目录的 `setup.cmd`** 即可（无需手动敲 PowerShell 命令，也不会被执行策略拦截）：

- 自动探测本机 Python 3.10+ 并创建隔离的 `.venv` 虚拟环境；
- 自动安装 `finereport-mcp` 依赖；
- 弹出同样的**中文图形配置界面**，点选目录后一键保存并挂载。

### 方式三：命令行一键脚本与手动配置

适合习惯终端或在 macOS / Linux 上部署的用户：

```powershell
# Windows (PowerShell)
.\setup.ps1
# 可选：同时安装外部数据库驱动或 Playwright 截图依赖
# .\setup.ps1 -WithDb -WithBrowser
```

```bash
# macOS / Linux
./setup.sh
# 可选：./setup.sh --with-db --with-browser
```

已在 Python 环境安装过本包时，也可直接调用：

```bash
finereport-mcp-gui                   # 启动图形配置界面
finereport-mcp-setup                 # 命令行交互向导
finereport-mcp-setup --doctor        # 仅运行环境体检（不修改任何文件）
```

如需手动安装或打包独立 `.exe`：

```bash
# 手动安装（Python >= 3.10）
pip install -e .
# 可选增强：pip install -e ".[db,browser]"
```

```powershell
# 自行打包单文件 dist\FineReport-MCP.exe（按需加 -IncludeDb 打入 MySQL/SQLAlchemy 支持）
.\scripts\build_exe.ps1
```

手动配置 `.env` 时复制 `.env.example` 为 `.env`：

```dotenv
FR_HOME=<FR_HOME>
FR_REPORTLETS_DIR=<FR_HOME>/webapps/webroot/WEB-INF/reportlets
FR_DEMO_DB=<FR_HOME>/webapps/webroot/help/FRDemo.db
FR_BASE_URL=http://localhost:8075/webroot/decision
```

> 若目标决策平台开启了登录验证，可在 `.env` 或环境变量中提供只读服务账号 `FR_USERNAME` / `FR_PASSWORD`；如需试跑外部数据库（MySQL / PostgreSQL / SQL Server / Oracle），配置只读连接串 `FR_READONLY_DSN`。凭据仅在内存中读取，绝不写入任何模板或日志。

## MCP 客户端配置示例

独立版 `FineReport-MCP.exe`（免 Python）：

```json
{
  "mcpServers": {
    "finereport": {
      "command": "<PATH_TO_FineReport-MCP.exe>",
      "args": ["--serve"],
      "env": {
        "PYTHONIOENCODING": "utf-8",
        "FR_MCP_ENV_FILE": "<DIR>/.env"
      }
    }
  }
}
```

源码 / Python 环境版：

```json
{
  "mcpServers": {
    "finereport": {
      "command": "<PYTHON_PATH>",
      "args": ["-B", "-m", "finereport_mcp.server"],
      "env": {
        "PYTHONIOENCODING": "utf-8",
        "FR_HOME": "<FR_HOME>"
      }
    }
  }
}
```

## 运行测试

```bash
# 运行独立自包含单元测试（不依赖本机 FineReport 安装目录）
python -B -m unittest tests/test_finereport_mcp.py tests/test_setup_cli.py tests/test_setup_gui.py -v

# 运行全部测试（包含可选的本机 FineReport 11.x 实机集成测试，未安装时自动跳过）
python -B -m unittest discover -s tests -v
```
