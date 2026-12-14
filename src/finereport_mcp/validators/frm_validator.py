"""内置 FineReport .frm 文件基础门禁校验（BOM / CRLF / ]AA / XML / 内嵌 SQL 与 JS）。"""
from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from .js_validator import validate_js
from .sql_validator import validate_sql


def validate_frm_file(frm_path: Path) -> dict[str, Any]:
    raw = frm_path.read_bytes()
    has_bom = raw.startswith(b"\xef\xbb\xbf")
    crlf_count = raw.count(b"\r\n")
    bare_cr_count = raw.count(b"\r") - crlf_count
    text = raw.decode("utf-8-sig", errors="replace")
    double_escape_count = text.count("]AA")

    checks: list[dict[str, str]] = [
        {
            "code": "F01",
            "level": "FAIL" if has_bom else "PASS",
            "title": "BOM 检查",
            "detail": "存在 UTF-8 BOM，可能导致设计器加载异常" if has_bom else "无 BOM",
        },
        {
            "code": "F02",
            "level": "FAIL" if (crlf_count + bare_cr_count) > 0 else "PASS",
            "title": "换行符检查",
            "detail": f"检测到 {crlf_count} 处 CRLF / {bare_cr_count} 处裸 CR；frm 必须纯 LF"
            if (crlf_count + bare_cr_count) > 0
            else "纯 LF 换行",
        },
        {
            "code": "F03",
            "level": "FAIL" if double_escape_count > 0 else "PASS",
            "title": "CDATA 重复转义检查",
            "detail": f"检测到 {double_escape_count} 处 ']AA'" if double_escape_count > 0 else "未发现 ']AA'",
        },
    ]

    xml_valid = True
    root: ET.Element | None = None
    try:
        root = ET.fromstring(text)
        checks.append({"code": "F04", "level": "PASS", "title": "XML 解析", "detail": f"根标签 <{root.tag}>"})
    except ET.ParseError as exc:
        xml_valid = False
        checks.append({"code": "F04", "level": "FAIL", "title": "XML 解析", "detail": str(exc)})

    sql_results: list[dict[str, Any]] = []
    js_results: list[dict[str, Any]] = []
    if root is not None:
        for td in root.findall("./TableDataMap/TableData"):
            ds_name = td.attrib.get("name", "")
            q_el = td.find("Query")
            sql_text = (q_el.text or "").strip() if q_el is not None else ""
            if not sql_text:
                continue
            ds_params = [
                p.attrib.get("name", "").strip()
                for p in td.findall("./Parameters/Parameter/Attributes")
                if p.attrib.get("name", "").strip()
            ]
            rep = validate_sql(sql_text, params=ds_params or None, label=f"{frm_path.name}:{ds_name}")
            sql_results.append({"dataset": ds_name, **rep})

        for lst in root.iter("Listener"):
            ev = lst.attrib.get("event", "")
            c_el = lst.find("./JavaScript/Content")
            if c_el is None:
                c_el = lst.find("Content")
            js_text = (c_el.text or "").strip() if c_el is not None else ""
            if not js_text:
                continue
            head_js = f"// 事件类型：{ev} | 位置：frm 决策报表\n{js_text}"
            rep = validate_js(head_js, label=f"{frm_path.name}:{ev}")
            js_results.append({"event": ev, **rep})

    base_fail = sum(1 for c in checks if c["level"] == "FAIL")
    sql_fail = sum(r["fail_count"] for r in sql_results)
    js_fail = sum(r["fail_count"] for r in js_results)
    total_fail = base_fail + sql_fail + js_fail
    total_warn = sum(r["warn_count"] for r in sql_results) + sum(r["warn_count"] for r in js_results)

    return {
        "passed": total_fail == 0 and xml_valid,
        "builtin": True,
        "fail_count": total_fail,
        "warn_count": total_warn,
        "checks": checks,
        "sql_gates": sql_results,
        "js_gates": js_results,
    }
