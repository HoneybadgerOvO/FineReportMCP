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

### 方式一：一键安装与配置（推荐）

克隆仓库后直接运行对应平台的一键脚本，会自动创建 `.venv`、安装依赖、引导填写 `.env` 并安全合并写入 Antigravity / WorkBuddy / Claude Desktop 配置（保留原有其他 MCP，并在写入前自动备份），最后执行环境体检：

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

如果已经在已有 Python 环境中安装过本包，也可以直接运行 CLI 向导或只读体检：

```bash
finereport-mcp-setup                 # 交互式向导
finereport-mcp-setup --doctor        # 仅运行环境体检（不修改任何文件）
```

### 方式二：手动安装与配置（Python ≥ 3.10）

```bash
pip install -e .
# 如需连接外部数据库或启用无头截图验收，按需加装可选依赖：
# pip install -e ".[db,browser]"
```

复制 `.env.example` 为 `.env`，填入你的 FineReport 安装目录或直接通过系统环境变量注入：

```dotenv
FR_HOME=<FR_HOME>
FR_REPORTLETS_DIR=<FR_HOME>/webapps/webroot/WEB-INF/reportlets
FR_DEMO_DB=<FR_HOME>/webapps/webroot/help/FRDemo.db
FR_BASE_URL=http://localhost:8075/webroot/decision
```

> 若目标决策平台开启了登录验证，可在环境变量中提供只读服务账号 `FR_USERNAME` / `FR_PASSWORD`；如需试跑外部数据库（MySQL / PostgreSQL / SQL Server / Oracle），配置只读连接串 `FR_READONLY_DSN`。凭据仅在内存中读取，绝不写入任何模板或日志。

## MCP 客户端配置示例

将以下配置加入支持 stdio MCP 的客户端（如 Antigravity / WorkBuddy / Claude Desktop / Codex）：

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
python -B -m unittest tests/test_finereport_mcp.py tests/test_setup_cli.py -v

# 运行全部测试（包含可选的本机 FineReport 11.x 实机集成测试，未安装时自动跳过）
python -B -m unittest discover -s tests -v
```
