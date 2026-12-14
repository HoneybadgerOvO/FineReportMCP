# FineReport MCP 实战使用教程

这份教程面向每天要写报表、改口径、调参数、查报错的真实开发场景，带你从挂载 MCP 到日常跑通整个开发闭环。

---

## 1. 能力与边界

把 `finereport-mcp` 挂进 AI 客户端后，最顺手的用法是**让 AI 接管“查库 + 改模板 + 过门禁 + 查报错”这些重复且容易手滑的环节**，你只负责拍板业务口径和在设计器里做最终样式把关。

- **它最擅长的事**：
  - 只读查数据库有哪些表、字段和样本数据，先试跑 SQL 再落进模板；
  - 把几万行 XML 的老 `.cpt` / `.frm` 拆成一眼看懂的结构摘要（有哪些数据集、参数、控件和 JS 事件）；
  - 根据 SQL 和字段清单从零生成一张标准 `.cpt` 报表，或给已有报表同步增加参数控件；
  - 定点替换 SQL / JS 前自动跑静态门禁（拦截 `SELECT *`、`eval()`、BOM、CRLF 等低级坑），默认写新版本号文件，不覆写原版；
  - 设计器开启时，直接请求本地预览接口排查 `11300001` 或核对返回数据是否为空。
- **不建议交给它的事**：
  - 复杂的合并单元格美化、精细图表配色与大屏绝对定位排版（建议自己在设计器画好 1 张母版，再让 AI 克隆母版改数）；
  - 替你决定业务口径（如完成率分母用预算还是上年同期、含税还是未税、软删除标志取哪个字段），这类判断必须由人确认。

---

## 2. 快速开始（图形界面 / 双击免敲命令）

### 方式 A：直接下载 `FineReport-MCP.exe`（最简单，免装 Python）

1. 在 GitHub Releases 下载 `FineReport-MCP.exe`，放到你顺手的工具目录（例如 `D:\Tools\FineReport-MCP\`）。
2. **直接双击 `FineReport-MCP.exe`** 打开中文图形配置窗口：
   - 点击第一行「浏览...」选中你的 FineReport 安装目录（界面会自动填充 `reportlets` 和 `FRDemo.db` 路径并标绿验证）；
   - 如果平台开了登录校验，填入账号和密码（可选）；
   - 勾选你要用的客户端（默认已勾选 `Antigravity` 和 `WorkBuddy`）；
   - 点击 **「一键保存并挂载」**。
3. 工具会自动在 `.exe` 同目录生成 `.env` 并自动备份、合并写入客户端配置文件（绝不会覆盖你原本配置的其他 MCP）。如需给「小e」等其他客户端使用，点 **「复制通用 JSON」** 即可。

### 方式 B：下载了源码仓库 — 双击 `setup.cmd`

如果你从 GitHub 下载或克隆了源码（且电脑上有 Python 3.10+）：

1. 直接**双击仓库根目录的 `setup.cmd`**（不会遇到 PowerShell 权限报错）；
2. 它会自动建好 `.venv`、装好依赖，随后直接弹出**可视化配置窗口**；
3. 按上面同样步骤浏览选择 FineReport 目录并点击 **「一键保存并挂载」** 即可。

### 方式 C：命令行脚本 / 手动配置（适合终端或 macOS / Linux）

```powershell
# Windows (PowerShell)
.\setup.ps1
```

```bash
# macOS / Linux
./setup.sh
```

已安装过本包时，也可以随时运行：

```bash
finereport-mcp-gui                   # 打开图形配置界面
finereport-mcp-setup                 # 命令行交互式向导
finereport-mcp-setup --doctor        # 仅做环境体检，不改文件
```

如果你希望手动配置或自己从源码打包 `.exe`：

1. **确认 FineReport 11.x 目录与运行环境**
   - 准备好 FineReport 安装目录 `<FR_HOME>`，确认里面存在 `webapps/webroot/WEB-INF/reportlets`（模板目录）和 `webapps/webroot/help/FRDemo.db`（个人版演示库）。
   - 准备好 Python **3.10+** 环境（推荐用独立虚拟环境或 conda 环境，如 `fr-mcp`）。

2. **安装 `finereport-mcp`**
   ```bash
   git clone <REPO_URL> finereport-mcp
   cd finereport-mcp
   pip install -e .
   ```
   记住当前环境的 Python 解释器完整路径（记为 `<PYTHON_PATH>`，Windows 可在激活环境后执行 `where python` 查看）。如需自行生成单文件 `.exe`，可运行 `.\scripts\build_exe.ps1`（需要连接 MySQL 等外部只读库可加 `-IncludeDb`）。

3. **准备 `.env` 配置文件**
   在项目根目录 `<PROJECT_DIR>` 下把 `.env.example` 复制为 `.env`，按实际目录修改：
   ```dotenv
   FR_HOME=<FR_HOME>
   FR_REPORTLETS_DIR=<FR_HOME>/webapps/webroot/WEB-INF/reportlets
   FR_DEMO_DB=<FR_HOME>/webapps/webroot/help/FRDemo.db
   FR_BASE_URL=http://localhost:8075/webroot/decision
   ```
   - 如需连接业务测试库（MySQL / PostgreSQL / SQL Server / Oracle），额外安装 `pip install -e ".[db]"` 并在 `.env` 配置只读连接串 `FR_READONLY_DSN`。
   - 如需无头截图验收，额外安装 `pip install -e ".[browser]"` 后执行 `playwright install chromium`。

---

## 3. 如何挂载 MCP

`finereport-mcp` 采用 STDIO 传输，支持挂载到 Antigravity、WorkBuddy、小e、Codex、Claude Desktop 等客户端（推荐直接通过上面图形界面的「一键保存并挂载」完成）：

- **Antigravity**：配置自动写入 `~/.gemini/config/mcp_config.json`（Windows 为 `%USERPROFILE%\.gemini\config\mcp_config.json`）；刷新后可在界面 **Additional Options (`...`) > MCP Servers** 查看已挂载的 13 个工具。
- **WorkBuddy**：配置自动写入 `%USERPROFILE%\.workbuddy\mcp.json`（或 `~/.workbuddy/mcp.json`），也可以在界面「连接器 / MCP 管理」新增 STDIO 服务。
- **小e / 其他 STDIO 客户端**：在图形配置界面点「复制通用 JSON（小e等）」，或导入下方 JSON：

独立 EXE 版示例（免 Python）：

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

源码 / Python 版示例：

```json
{
  "mcpServers": {
    "finereport": {
      "command": "<PYTHON_PATH>",
      "args": ["-B", "-m", "finereport_mcp.server"],
      "env": {
        "PYTHONIOENCODING": "utf-8",
        "FR_MCP_ENV_FILE": "<PROJECT_DIR>/.env"
      }
    }
  }
}
```

> **Windows 路径提醒**：JSON 字符串里的反斜杠须双写（如 `D:\\envs\\fr-mcp\\python.exe`）或改用正斜杠 `/`；加上 `FR_MCP_ENV_FILE` 后，无论你在哪个工作区开新对话，MCP 都能稳定读取同一份 `.env` 里的 FineReport 路径。刷新后在工具列表看到 `fr_env_status` 等 13 个工具即代表接入成功。

### 挂载后第一句验收 + 常见启动报错排查

保存配置并刷新 MCP 状态后，新开一个对话，直接发送：

> **「帮我检查一下 FineReport 环境状态，看看有哪些数据连接，并列出 `demo/analytics/financial` 下的前 5 张报表。」**

如果能正常返回 `fr_env_status` 与 `fr_list_templates` 的结果，就说明挂载成功。如果启动失败或结果异常，按下面排查：

| 现象 | 常见原因 | 解决动作 |
|---|---|---|
| 客户端提示 MCP 启动失败 / `No module named finereport_mcp` | `command` 填了系统默认 Python，没指向安装 `finereport-mcp` 的环境 | 在目标环境执行 `python -c "import finereport_mcp; print(finereport_mcp.__file__)"` 确认路径并更新 `command` |
| 提示 `mcp.json` 解析失败 | Windows 路径用了单反斜杠 `\` 或多了尾逗号 | 把 `\` 改成 `\\` 或 `/`，用编辑器检查 JSON 语法 |
| 中文表名/字段名返回乱码 | 未设置 UTF-8 输出编码 | 在 `env` 中补上 `"PYTHONIOENCODING": "utf-8"` |
| `preview_service.online` 为 `false` | 本机 FineReport 设计器没开 | 正常现象：查库和改模板不受影响；要跑 `fr_preview_check` 时先打开设计器即可 |

---

## 4. 日常怎么用：5 个高频实战场景

日常不需要背工具名，直接按业务意图说话即可，AI 会自己组合调用。下面这 5 套提示词可以直接套用。

### 场景 1：摸清库表结构并试跑 SQL（不写盲写代码）

- **适用情况**：刚接手新需求，不确定库里有哪些表、字段名怎么拼、某个筛选条件有没有数据。
- **你可以这样发**：
  > 「先查一下 `FRDemo` 库里有哪些表，看看 `应收应付` 表的字段和前 5 行数据，再试跑一条按 `地区` 汇总 `金额`（过滤 `类型标注='1'`）的 SQL。」
- **AI 会自动做什么**：调用 `fr_db_probe`（查表、查列、数据画像）→ 调用 `fr_db_dry_run`（包一层 `LIMIT` 在只读库试跑，返回真实列名、行数和耗时）。
- **你确认什么**：核对试跑返回的数值和业务直觉是否一致，提前发现空集或脏数据。

### 场景 2：从一条 SQL 一键生成全新 `.cpt` 报表

- **适用情况**：简单的明细表、汇总查询表，不想在设计器里一遍遍建数据集、拖字段、摆参数控件。
- **你可以这样发**：
  > 「用刚才试跑通过的逻辑，帮我在 `ai_test/ar_by_region.cpt` 生成一张汇总报表：标题叫『应收应付地区汇总』，列标签显示『地区』和『总金额』，按地区分组，再配一个 `leixing` 下拉参数控件（默认值为 `1`）。」
- **AI 会自动做什么**：先跑内置 SQL 静态门禁（拦截 `SELECT *` 等风险）→ 门禁通过后调用 `fr_create_cpt_from_sql` 生成标准 `.cpt`（含表头、数据列绑定、参数面板和查询按钮），并自动做 XML 卫生检查。
- **你在设计器里怎么收尾**：在 FineReport 设计器左侧目录点一下刷新，打开 `ai_test/ar_by_region.cpt` 点「分页预览」，确认数据出来后再按需要微调列宽字体。

### 场景 3：接手老报表——先读结构，再安全改 SQL 和补参数

- **适用情况**：老报表里有好几个数据集和隐藏联动，不敢直接上手改 XML，怕改完设计器打不开或参数不联动。
- **你可以这样发**：
  > 「先帮我分析 `demo/analytics/financial/应收应付账款图表联动.cpt` 的内部结构。看完后把 `前五` 数据集改成按金额降序取前 10 条，同时给报表补一个 `region` 文本参数控件（默认空值），输出成新版本文件。」
- **AI 会自动做什么**：
  1. `fr_inspect_template` 抽取老报表的数据集 SQL、参数和控件清单，并检查“SQL 参数 vs 模板参数 vs 控件名”是否一致；
  2. `fr_patch_dataset_sql` 过 SQL 门禁后定点替换 `<Query>`；
  3. `fr_upsert_param` 同步更新数据集参数、模板参数与参数面板控件，生成 `_v2` / `_v3` 新文件，**不动原文件**。
- **你在设计器里怎么收尾**：关闭旧版标签页，打开 AI 返回的 `output_viewlet`（例如 `*_v3.cpt`）预览确认。

### 场景 4：给控件改写 JS 事件并过门禁

- **适用情况**：需要给下拉框、输入框或按钮加校验、联动赋值、弹窗提示，但经常记混 `contentPane` 和 `_g()` 或漏写控件校验。
- **你可以这样发**：
  > 「看一下 `demo/analytics/financial/在线切换统计维度.cpt` 里 `jian21` 控件的 `stopedit` 事件逻辑，帮我改成用 `FR.Msg.toast` 提示并保留大于 `jian1` 的校验，输出新版本。」
- **AI 会自动做什么**：先用 `fr_inspect_template` 查看原 JS → 调用 `fr_patch_js_event` 跑 `node --check` 语法检查与 J01–J11 禁区扫描（比如拦掉 `eval()`、提示 `frm` 误用 `contentPane.` 等）→ 定点替换并保持 UTF-8 无 BOM + LF。
- **你在设计器里怎么收尾**：打开新文件在浏览器预览，按 `F12` 触发一次编辑后事件，确认控制台无报错且交互符合预期。

### 场景 5：交付前全量体检 + 本地预览排错 `11300001`

- **适用情况**：模板改完准备交给业务或提交上线，或者预览报错 `11300001` 不知道卡在哪个数据集或参数。
- **你可以这样发**（本地预览校验需先打开设计器）：
  > 「对 `ai_test/ar_by_region.cpt` 做一次全量静态审计，并按 `leixing=1` 请求本地预览接口校验数据非空。」
- **AI 会自动做什么**：
  - `fr_validate_template`：一次检查文件卫生、所有数据集 SQL、所有 JS 事件以及参数三处一致性（如果是 `.frm` 会额外执行 `.frm` 规则检查）；
  - `fr_preview_check`：访问本地预览接口抓 HTTP 状态和 JSON 返回行数；一旦遇到 `11300001`，自动截取报错前半句关键词（如 `CASE` 语法错误、`ORDER BY` 别名无效等）给出定位建议。
  - 若环境安装了 `playwright`，还可让 AI 调 `fr_preview_screenshot` 截图检查图表空白或留白。

---

## 5. 和 `finereport-dev-workbench` 技能配合用效果更好

如果你同时启用了 `finereport-dev-workbench` 技能，两者的分工非常清晰：
- **技能当大脑**：负责把模糊需求变成《数据资产卡》和《口径确认单》，提供跨方言 SQL 模式（同比/环比/TopN/多选 `IN`）、`.cpt` 层次坐标/行式引擎建议与点击级操作指导；
- **MCP 当手脚**：负责去库里查真实字段、在库里试跑 SQL、把确认好的代码安全写进模板、最后在预览服务里验收。

建议的复杂报表开发节奏：**1. 让 AI 查库出资产卡与口径确认单 → 2. 你勾选确定业务口径 → 3. 让 AI 试跑 SQL 并生成/改写模板 → 4. 跑全量审计 + 你在设计器预览收尾**。

---

## 6. 日常使用避坑清单（6 条）

1. **改完务必打开新版本文件**：MCP 每次改写都会输出 `_v2`、`_v3` 文件；如果设计器还开着旧版标签页，千万不要在旧标签页点保存，否则会把刚改好的逻辑刷掉（因为设计器保存会用内存旧副本覆写）。
2. **`localhost:8075` 随设计器启停**：本地预览接口依赖个人版设计器自带的服务；只要出现连接超时，先确认设计器开着即可。
3. **复杂样式走“母版克隆”**：不要让 AI 凭空手搓复杂合并单元格和大屏布局；自己在设计器摆好布局存成母版后，用 `fr_clone_template` 复制再改数，效率最高。
4. **不要在聊天里发数据库密码**：外部业务库的只读连接串 `FR_READONLY_DSN` 和平台账号 `FR_USERNAME`/`FR_PASSWORD` 只配在 `.env` 或系统环境变量里，MCP 在内存读取且会自动脱敏。
5. **留意个人版并发限制**：个人版内置预览通常有低并发限制，不要同时批量并发压测几十个 `fr_preview_check` 请求，顺序逐张验收即可。
6. **区分 `.cpt` / `.frm` 与 `.fvs`**：本 MCP 的创建与参数同步主要针对 `.cpt`（解析/审计/改写同时兼容 `.cpt` 与 `.frm`）；`.fvs` 可在目录中检索，但不适用传统 `contentPane`/`_g()` 脚本体系。
