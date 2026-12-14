"""FineReport 11.x 个人版 FastMCP Server（stdio）。"""
from __future__ import annotations

import importlib.util
import json
import shutil
from datetime import datetime
from typing import Any

from fastmcp import FastMCP

from .config import (
    Settings,
    read_finedb_datasources,
    resolve_viewlet_path,
    to_viewlet_relpath,
)
from .db_probe import dry_run_sql, probe_database
from .gates import run_frm_gate, run_js_gate, run_sql_gate
from .grid_engine import build_cpt_from_spec, edit_cpt_grid, inspect_grid
from .preview_client import check_service_alive, preview_check, preview_screenshot
from .xml_engine import (
    clone_template,
    create_cpt_from_sql,
    inspect_template,
    next_version_viewlet,
    patch_dataset_sql,
    patch_js_event,
    upsert_param,
)

mcp = FastMCP(
    "finereport-mcp",
    instructions=(
        "FineReport 11.x 个人版报表开发 MCP 服务（v0.5.0）。规则：\n"
        "1) 优先使用 fr_build_cpt / fr_edit_cpt_grid / fr_inspect_grid 语义网格工具，绝不手写 FineReport 原始 XML；\n"
        "2) 改写模板一律输出带版本号的新文件，严禁覆盖原版或设计器内存打开中的文件；\n"
        "3) 写入 SQL/JS 前强制走静态门禁与 XML 语义检查，FAIL 时不落盘；\n"
        "4) 交付前必须调用 fr_validate_template 与 fr_preview_check(format='csv') 完成实机自检；\n"
        "5) 数据库操作严格只读，绝不回显或写入连接凭据。"
    ),
)


def _coerce_json_arg(val: Any, expected_type: type, name: str) -> Any:
    if val is None:
        return None
    if isinstance(val, expected_type):
        return val
    if isinstance(val, str):
        try:
            parsed = json.loads(val)
        except json.JSONDecodeError as exc:
            raise ValueError(f"{name} 不是合法的 JSON: {exc}") from exc
        if not isinstance(parsed, expected_type):
            raise ValueError(f"{name} 解析后类型必须为 {expected_type.__name__}")
        return parsed
    raise ValueError(f"{name} 参数类型必须为 {expected_type.__name__} 或 JSON 字符串")


def _list_templates_impl(
    subdir: str = "",
    ext: str = "all",
    limit: int = 100,
    settings: Settings | None = None,
) -> dict[str, Any]:
    cfg = settings or Settings.load()
    if cfg.reportlets_dir is None:
        return {"reportlets_dir": "", "count": 0, "templates": [], "error": "未配置 FR_REPORTLETS_DIR 或 FR_HOME"}
    root = cfg.reportlets_dir.resolve()
    if subdir.strip():
        cleaned = subdir.strip().replace("\\", "/").lstrip("/")
        if ".." in cleaned.split("/"):
            raise ValueError("非法 subdir 参数，禁止 '..' 穿越")
        base = (root / cleaned).resolve()
        base.relative_to(root)
    else:
        base = root

    if not base.is_dir():
        return {"reportlets_dir": str(root), "count": 0, "templates": [], "error": f"目录不存在: {base}"}

    wanted = {"cpt", "frm", "fvs"} if ext == "all" else {ext.lower().lstrip(".")}
    items: list[dict[str, Any]] = []
    for p in sorted(base.rglob("*")):
        if not p.is_file():
            continue
        suf = p.suffix.lower().lstrip(".")
        if suf not in wanted:
            continue
        st = p.stat()
        items.append(
            {
                "viewlet": to_viewlet_relpath(p, cfg),
                "type": suf,
                "size_bytes": st.st_size,
                "modified_at": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
            }
        )
        if len(items) >= max(1, min(limit, 500)):
            break

    return {
        "reportlets_dir": str(root),
        "subdir": subdir,
        "ext": ext,
        "count": len(items),
        "templates": items,
    }


@mcp.tool
def fr_env_status() -> dict[str, Any]:
    """检查 FineReport 11.x 目录、内置预览服务、脱敏数据连接、内置门禁与鉴权配置状态。"""
    cfg = Settings.load()
    datasources = read_finedb_datasources(cfg)
    preview = check_service_alive(cfg)
    ext_frm = bool(cfg.frm_skill_dir and (cfg.frm_skill_dir / "scripts" / "validate_frm.py").is_file())
    return {
        "fr_home_exists": bool(cfg.fr_home and cfg.fr_home.is_dir()),
        "reportlets_dir": str(cfg.reportlets_dir) if cfg.reportlets_dir else "",
        "reportlets_exists": bool(cfg.reportlets_dir and cfg.reportlets_dir.is_dir()),
        "demo_db": str(cfg.demo_db) if cfg.demo_db else "",
        "demo_db_exists": bool(cfg.demo_db and cfg.demo_db.is_file()),
        "preview_service": preview,
        "preview_auth_configured": bool(cfg.fr_username and cfg.fr_password),
        "datasources": datasources,
        "gates": {
            "builtin_validators": True,
            "external_frm_validator": ext_frm,
            "node_available": shutil.which("node") is not None,
            "playwright_available": importlib.util.find_spec("playwright") is not None,
            "sqlalchemy_available": importlib.util.find_spec("sqlalchemy") is not None,
            "external_readonly_dsn_configured": bool(cfg.readonly_dsn),
        },
    }


@mcp.tool
def fr_list_templates(subdir: str = "", ext: str = "all", limit: int = 100) -> dict[str, Any]:
    """列出 reportlets 目录下可用的 .cpt / .frm / .fvs 模板及 viewlet 相对路径。"""
    return _list_templates_impl(subdir=subdir, ext=ext, limit=limit)


@mcp.tool
def fr_inspect_template(viewlet: str) -> dict[str, Any]:
    """解析 .cpt / .frm XML 为结构化摘要（数据集 SQL、参数、控件、JS 事件与卫生状态）。"""
    cfg = Settings.load()
    target = resolve_viewlet_path(viewlet, cfg, must_exist=True)
    info = inspect_template(target)
    info["viewlet"] = to_viewlet_relpath(target, cfg)
    return info


@mcp.tool
def fr_clone_template(source_viewlet: str, target_viewlet: str) -> dict[str, Any]:
    """从现有母版/模板安全克隆新文件（目标已存在时拒绝覆盖），保持 UTF-8 无 BOM 与 LF。"""
    cfg = Settings.load()
    src = resolve_viewlet_path(source_viewlet, cfg, must_exist=True)
    dst = resolve_viewlet_path(target_viewlet, cfg, must_exist=False)
    res = clone_template(src, dst)
    res["source_viewlet"] = to_viewlet_relpath(src, cfg)
    res["target_viewlet"] = to_viewlet_relpath(dst, cfg)
    return res


@mcp.tool
def fr_patch_dataset_sql(
    viewlet: str,
    dataset_name: str,
    new_sql: str,
    database_name: str | None = None,
    params: list[str] | None = None,
    sql_mode: str = "dataset",
    allow_placeholders: bool = False,
    output_viewlet: str | None = None,
) -> dict[str, Any]:
    """先跑 SQL 静态门禁（FAIL 阻断），再定点替换数据集 SQL 并输出为新版本模板文件。"""
    cfg = Settings.load()
    src = resolve_viewlet_path(viewlet, cfg, must_exist=True)

    gate = run_sql_gate(
        new_sql,
        params=params,
        mode=sql_mode,
        allow_placeholders=allow_placeholders,
        settings=cfg,
    )
    if not gate["passed"]:
        return {
            "ok": False,
            "blocked_by_gate": True,
            "viewlet": to_viewlet_relpath(src, cfg),
            "dataset": dataset_name,
            "gate": gate,
        }

    out_rel = output_viewlet or next_version_viewlet(to_viewlet_relpath(src, cfg), cfg.reportlets_dir)
    dst = resolve_viewlet_path(out_rel, cfg, must_exist=False)
    patch_res = patch_dataset_sql(src, dst, dataset_name, new_sql, database_name=database_name)
    return {
        "ok": True,
        "source_viewlet": to_viewlet_relpath(src, cfg),
        "output_viewlet": to_viewlet_relpath(dst, cfg),
        "reminder": "请在设计器中重新打开 output_viewlet 文件预览，避免旧版标签页保存时覆盖磁盘文件",
        "gate": gate,
        "patch": patch_res,
    }


@mcp.tool
def fr_patch_js_event(
    viewlet: str,
    target_widget: str,
    event_type: str,
    js_code: str,
    allow_domains: list[str] | None = None,
    insert_if_missing: bool = True,
    output_viewlet: str | None = None,
) -> dict[str, Any]:
    """先跑 JS 门禁（node --check + J02-J11，FAIL 阻断），再定点替换或新增控件事件 JS 并输出新版本文件。"""
    cfg = Settings.load()
    src = resolve_viewlet_path(viewlet, cfg, must_exist=True)

    # 若 JS 头部未写事件类型注释，自动补充以便粘贴与 J08 门禁追踪
    head = "\n".join(js_code.splitlines()[:8])
    kind = src.suffix.lower().lstrip(".")
    normalized_js = js_code
    if "事件类型" not in head:
        normalized_js = f"// 事件类型：{event_type} | 位置：{target_widget}（{kind}）\n{js_code}"

    gate = run_js_gate(normalized_js, allow_domains=allow_domains, settings=cfg)
    if not gate["passed"]:
        return {
            "ok": False,
            "blocked_by_gate": True,
            "viewlet": to_viewlet_relpath(src, cfg),
            "widget": target_widget,
            "event_type": event_type,
            "gate": gate,
        }

    out_rel = output_viewlet or next_version_viewlet(to_viewlet_relpath(src, cfg), cfg.reportlets_dir)
    dst = resolve_viewlet_path(out_rel, cfg, must_exist=False)
    patch_res = patch_js_event(
        src,
        dst,
        target_widget,
        event_type,
        normalized_js,
        insert_if_missing=insert_if_missing,
    )
    return {
        "ok": True,
        "source_viewlet": to_viewlet_relpath(src, cfg),
        "output_viewlet": to_viewlet_relpath(dst, cfg),
        "reminder": "请在设计器中重新打开 output_viewlet 文件并结合浏览器 F12 实机复核交互",
        "gate": gate,
        "patch": patch_res,
    }


@mcp.tool
def fr_create_cpt_from_sql(
    output_viewlet: str,
    sql: str,
    columns: list[str],
    database_name: str = "FRDemo",
    dataset_name: str = "ds1",
    title: str = "",
    column_labels: dict[str, str] | None = None,
    params: list[dict[str, str]] | None = None,
    detail_mode: str = "list",
    allow_placeholders: bool = False,
) -> dict[str, Any]:
    """从 SQL 与字段清单新建标准 .cpt 报表（强制先过 SQL 门禁，禁止覆盖已存在文件）。"""
    cfg = Settings.load()
    dst = resolve_viewlet_path(output_viewlet, cfg, must_exist=False)
    if dst.suffix.lower() != ".cpt":
        raise ValueError("output_viewlet 必须以 .cpt 结尾")

    param_names = [str(p["name"]).strip() for p in params if p.get("name")] if params else None
    gate = run_sql_gate(
        sql,
        params=param_names,
        mode="dataset",
        allow_placeholders=allow_placeholders,
        settings=cfg,
    )
    if not gate["passed"]:
        return {
            "ok": False,
            "blocked_by_gate": True,
            "output_viewlet": to_viewlet_relpath(dst, cfg),
            "gate": gate,
        }

    created = create_cpt_from_sql(
        dst,
        sql,
        columns,
        database_name=database_name,
        dataset_name=dataset_name,
        title=title,
        column_labels=column_labels,
        params=params,
        detail_mode=detail_mode,
    )
    return {
        "ok": True,
        "output_viewlet": to_viewlet_relpath(dst, cfg),
        "gate": gate,
        "created": created,
    }


@mcp.tool
def fr_upsert_param(
    viewlet: str,
    param_name: str,
    default_value: str = "",
    dataset_name: str | None = None,
    widget_type: str = "text",
    label: str | None = None,
    output_viewlet: str | None = None,
) -> dict[str, Any]:
    """三处一致同步增改参数（数据集参数、模板参数、参数面板控件），输出新版本模板。"""
    cfg = Settings.load()
    src = resolve_viewlet_path(viewlet, cfg, must_exist=True)
    out_rel = output_viewlet or next_version_viewlet(to_viewlet_relpath(src, cfg), cfg.reportlets_dir)
    dst = resolve_viewlet_path(out_rel, cfg, must_exist=False)
    res = upsert_param(
        src,
        dst,
        param_name,
        default_value=default_value,
        dataset_name=dataset_name,
        widget_type=widget_type,
        label=label,
    )
    return {
        "ok": True,
        "source_viewlet": to_viewlet_relpath(src, cfg),
        "output_viewlet": to_viewlet_relpath(dst, cfg),
        "reminder": "请在设计器中重新打开 output_viewlet 预览验证参数联动",
        "param_sync": res,
    }


@mcp.tool
def fr_validate_template(viewlet: str, verbose: bool = False) -> dict[str, Any]:
    """全量审计模板内所有数据集 SQL、JS 事件、XML 语义（C01-C04）、参数一致性及卫生状态（默认 compact 精简输出省 Token）。"""
    cfg = Settings.load()
    target = resolve_viewlet_path(viewlet, cfg, must_exist=True)
    info = inspect_template(target, reportlets_dir=cfg.reportlets_dir)
    if "error" in info:
        return {"passed": False, "viewlet": to_viewlet_relpath(target, cfg), "inspect": info}

    def _compact_gate(rep: dict[str, Any]) -> dict[str, Any]:
        if verbose:
            return rep
        issues = [c for c in rep.get("checks", []) if c.get("level") in ("FAIL", "WARN")]
        return {
            "passed": rep["passed"],
            "fail_count": rep["fail_count"],
            "warn_count": rep["warn_count"],
            "issues": issues,
        }

    sql_reports: list[dict[str, Any]] = []
    all_sql_ok = True
    for ds in info["datasets"]:
        if not ds["sql"]:
            continue
        rep = run_sql_gate(
            ds["sql"],
            params=ds["declared_params"] or None,
            mode="dataset",
            settings=cfg,
        )
        if not rep["passed"]:
            all_sql_ok = False
        sql_reports.append({"dataset": ds["name"], **_compact_gate(rep)})

    js_reports: list[dict[str, Any]] = []
    all_js_ok = True
    for ev in info["js_events"]:
        js_text = ev["js"]
        if "事件类型" not in "\n".join(js_text.splitlines()[:8]):
            js_text = f"// 事件类型：{ev['event']} | 位置：{ev['widget']}（{info['template_kind']}）\n{js_text}"
        rep = run_js_gate(js_text, settings=cfg)
        if not rep["passed"]:
            all_js_ok = False
        js_reports.append({"widget": ev["widget"], "event": ev["event"], **_compact_gate(rep)})

    frm_report = None
    frm_ok = True
    if target.suffix.lower() == ".frm":
        frm_report = run_frm_gate(target, settings=cfg)
        frm_ok = bool(frm_report.get("passed"))

    xml_sem = info.get("xml_semantics") or {"passed": True, "fail_count": 0, "warn_count": 0, "issues": []}
    passed = bool(info["hygiene"]["healthy"]) and bool(xml_sem["passed"]) and all_sql_ok and all_js_ok and frm_ok

    if passed:
        next_action = "静态审计全部通过，请调用 fr_preview_check(format='csv') 进行实时数据与公式体检"
    elif not xml_sem["passed"]:
        next_action = f"存在 XML 语义错误（{xml_sem['issues'][0]['code']}）：{xml_sem['issues'][0].get('fix_hint', '')}"
    elif not all_sql_ok:
        bad_ds = next((r["dataset"] for r in sql_reports if not r["passed"]), "")
        next_action = f"数据集 {bad_ds} 存在 SQL FAIL，请修复后用 fr_patch_dataset_sql 更新"
    elif not all_js_ok:
        bad_w = next((r["widget"] for r in js_reports if not r["passed"]), "")
        next_action = f"控件 {bad_w} 存在 JS FAIL，请修复后用 fr_patch_js_event 更新"
    else:
        next_action = "存在文件卫生或 FRM 门禁问题，请按 issues 提示修复后复检"

    return {
        "passed": passed,
        "viewlet": to_viewlet_relpath(target, cfg),
        "template_kind": info["template_kind"],
        "hygiene": info["hygiene"],
        "xml_semantics": xml_sem,
        "param_consistency": info["param_consistency"],
        "sql_gates": sql_reports,
        "js_gates": js_reports,
        "frm_gate": frm_report,
        "next_action": next_action,
    }


@mcp.tool
def fr_inspect_grid(
    viewlet: str,
    row_start: int = 1,
    row_end: int = 40,
    col_start: str = "A",
    col_end: str = "Z",
) -> dict[str, Any]:
    """按行列窗口解析 .cpt 网格结构（单元格绑定、公式、分组/列表模式、父子格、冻结与纸张设置），用于增量改表。"""
    cfg = Settings.load()
    target = resolve_viewlet_path(viewlet, cfg, must_exist=True)
    res = inspect_grid(target, row_start=row_start, row_end=row_end, col_start=col_start, col_end=col_end)
    res["viewlet"] = to_viewlet_relpath(target, cfg)
    return res


@mcp.tool
def fr_build_cpt(
    output_viewlet: str,
    spec: dict[str, Any] | str,
) -> dict[str, Any]:
    """根据通用语义 Spec（datasets + header_tree + cells + param_panel + page）从零生成任意复杂 .cpt 报表，彻底屏蔽 XML。"""
    cfg = Settings.load()
    parsed_spec = _coerce_json_arg(spec, dict, "spec")
    dst = resolve_viewlet_path(output_viewlet, cfg, must_exist=False)
    if dst.suffix.lower() != ".cpt":
        raise ValueError("output_viewlet 必须以 .cpt 结尾")
    res = build_cpt_from_spec(dst, parsed_spec, settings=cfg)
    res["output_viewlet"] = to_viewlet_relpath(dst, cfg)
    return res


@mcp.tool
def fr_edit_cpt_grid(
    viewlet: str,
    operations: list[dict[str, Any]] | str,
    output_viewlet: str | None = None,
) -> dict[str, Any]:
    """安全增量改造现有 .cpt（支持 set_cell / insert_column / attach_highlight / attach_hyperlink / set_page_layout），输出新版本。"""
    cfg = Settings.load()
    parsed_ops = _coerce_json_arg(operations, list, "operations")
    src = resolve_viewlet_path(viewlet, cfg, must_exist=True)
    out_rel = output_viewlet or next_version_viewlet(to_viewlet_relpath(src, cfg), cfg.reportlets_dir)
    dst = resolve_viewlet_path(out_rel, cfg, must_exist=False)
    res = edit_cpt_grid(src, dst, parsed_ops, settings=cfg)
    res["source_viewlet"] = to_viewlet_relpath(src, cfg)
    if res.get("ok"):
        res["output_viewlet"] = to_viewlet_relpath(dst, cfg)
    return res


@mcp.tool
def fr_db_probe(
    dialect: str = "sqlite",
    action: str = "tables",
    schema: str | None = None,
    table: str | None = None,
    date_column: str | None = None,
    probe_start: str | None = None,
    probe_end: str | None = None,
) -> dict[str, Any]:
    """只读探查数据库元数据（默认直连内置 FRDemo.db SQLite；外部库无 DSN 时自动降级输出只读 SQL）。"""
    return probe_database(
        dialect=dialect,
        action=action,
        schema=schema,
        table=table,
        date_column=date_column,
        probe_start=probe_start,
        probe_end=probe_end,
    )


@mcp.tool
def fr_db_dry_run(
    sql: str,
    params: dict[str, Any] | None = None,
    limit: int = 20,
    dialect: str = "sqlite",
) -> dict[str, Any]:
    """在只读库试跑 SELECT/WITH SQL（强制限制 <= 50 行），提前暴露语法/字段/空集问题。"""
    return dry_run_sql(sql, params=params, limit=limit, dialect=dialect)


@mcp.tool
def fr_preview_check(
    viewlet: str,
    params: dict[str, Any] | str | None = None,
    format: str = "html",
    timeout_sec: int = 15,
    cookie: str | None = None,
) -> dict[str, Any]:
    """单请求校验个人版 localhost:8075 预览结果，诊断 11300001/出错页/CSV公式异常 并支持自动登录鉴权。"""
    parsed_params = _coerce_json_arg(params, dict, "params")
    return preview_check(
        viewlet,
        params=parsed_params,
        fmt=format,
        timeout_sec=timeout_sec,
        cookie=cookie,
    )


@mcp.tool
def fr_preview_screenshot(
    viewlet: str,
    params: dict[str, Any] | None = None,
    width: int = 1440,
    height: int = 900,
    wait_ms: int = 2500,
) -> dict[str, Any]:
    """可选增强（需 playwright）：无头打开本地预览页截图并收集前端 Console/Network 报错。"""
    return preview_screenshot(viewlet, params=params, width=width, height=height, wait_ms=wait_ms)


@mcp.resource("finereport://env/datasources")
def resource_datasources() -> str:
    """只读返回当前设计器 FineDB 已配置的数据连接名与方言（已脱敏）。"""
    return json.dumps(read_finedb_datasources(), ensure_ascii=False, indent=2)


@mcp.resource("finereport://templates/catalog")
def resource_templates_catalog() -> str:
    """只读返回 reportlets 目录下前 200 张模板清单。"""
    return json.dumps(_list_templates_impl(limit=200), ensure_ascii=False, indent=2)


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
