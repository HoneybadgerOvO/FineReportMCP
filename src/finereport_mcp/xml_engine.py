"""FineReport .cpt / .frm XML 解析、卫生检查与定点安全改写引擎。"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape as xml_escape

FORMULA_KEYWORDS = {
    "len", "if", "and", "or", "null", "true", "false",
    "in", "not", "substitute", "replace", "trim",
}


def parse_a1(coord: str) -> tuple[int, int]:
    """将 Excel 坐标（如 'B5'、'BL12'）转换为 0-based (col, row)。"""
    m = re.fullmatch(r"\s*([A-Za-z]{1,3})(\d+)\s*", coord or "")
    if not m:
        raise ValueError(f"非法单元格坐标: {coord!r}（示例: 'A1'、'BL5'）")
    col_str, row_str = m.group(1).upper(), m.group(2)
    col = 0
    for ch in col_str:
        col = col * 26 + (ord(ch) - 64)
    row = int(row_str) - 1
    if row < 0:
        raise ValueError(f"单元格行号必须 >= 1: {coord!r}")
    return col - 1, row


def to_a1(col: int, row: int) -> str:
    """将 0-based (col, row) 转换为 Excel 坐标（如 (1, 4) -> 'B5'）。"""
    if col < 0 or row < 0:
        raise ValueError(f"行列索引不能为负: col={col}, row={row}")
    letters = ""
    n = col + 1
    while n > 0:
        n, rem = divmod(n - 1, 26)
        letters = chr(65 + rem) + letters
    return f"{letters}{row + 1}"


def check_xml_semantics(
    text: str,
    root: ET.Element,
    reportlets_dir: Path | None = None,
) -> dict[str, Any]:
    """FineReport XML 语义检查（C01-C04）：提前拦阻 StAX 空行崩盘、合并重叠、假父格与超链错误。"""
    issues: list[dict[str, Any]] = []

    # C01: </ReportletName> 后出现空行会触发 FineReport StAX current state must be StartElement
    if re.search(r"</ReportletName>[ \t]*\n[ \t]*\n", text):
        issues.append(
            {
                "code": "C01",
                "level": "FAIL",
                "title": "</ReportletName> 后存在空行",
                "detail": "FineReport 11.x StAX 解析器在 </ReportletName> 后的空行会报 current state must be StartElement",
                "fix_hint": "删除 </ReportletName> 与 </JavaScript> 或 <Attr> 之间的空行",
            }
        )

    # C02: 按每个 <CellElementList> 独立校验网格重叠与父格引用
    for idx, cel in enumerate(root.findall(".//CellElementList")):
        occupied: dict[tuple[int, int], str] = {}
        overlaps: list[str] = []
        parent_refs: list[tuple[str, str]] = []
        for c_el in cel.findall("C"):
            try:
                c0 = int(c_el.attrib.get("c", "-1"))
                r0 = int(c_el.attrib.get("r", "-1"))
                cs = max(1, int(c_el.attrib.get("cs", "1")))
                rs = max(1, int(c_el.attrib.get("rs", "1")))
            except ValueError:
                continue
            if c0 < 0 or r0 < 0:
                continue
            a1 = to_a1(c0, r0)
            for dc in range(cs):
                for dr in range(rs):
                    pos = (c0 + dc, r0 + dr)
                    if pos in occupied:
                        overlaps.append(f"{a1} 与 {occupied[pos]} 在 {to_a1(*pos)} 重叠")
                    else:
                        occupied[pos] = a1
            exp = c_el.find("Expand")
            if exp is not None:
                for attr_name in ("left", "up"):
                    ref = exp.attrib.get(attr_name, "").strip()
                    if ref:
                        parent_refs.append((a1, ref))

        if overlaps:
            issues.append(
                {
                    "code": "C02",
                    "level": "FAIL",
                    "title": "单元格合并重叠或重复坐标",
                    "detail": f"sheet[{idx}] 存在重叠: " + "; ".join(overlaps[:5]),
                    "fix_hint": "移除被合并区间覆盖的冗余 <C> 单元格或调整 cs/rs 跨度",
                }
            )
        bad_parents: list[str] = []
        for cell_a1, ref in parent_refs:
            try:
                rc, rr = parse_a1(ref)
                if (rc, rr) not in occupied:
                    bad_parents.append(f"{cell_a1}->{ref}")
            except ValueError:
                bad_parents.append(f"{cell_a1}->{ref}(格式无效)")
        if bad_parents:
            issues.append(
                {
                    "code": "C02",
                    "level": "FAIL",
                    "title": "父格引用指向不存在的单元格",
                    "detail": f"sheet[{idx}] 悬空父格: " + ", ".join(bad_parents[:6]),
                    "fix_hint": "核对 left/up 父格坐标是否真实存在",
                }
            )

    # C03: ReportletHyperlink 必须双层 <JavaScript> 嵌套，且可选校验子表参数名
    target_param_cache: dict[str, set[str]] = {}
    for njs in root.findall(".//NameJavaScriptGroup/NameJavaScript"):
        link_name = njs.attrib.get("name", "")
        outer_js = njs.find("JavaScript")
        if outer_js is None or outer_js.attrib.get("class") != "com.fr.js.ReportletHyperlink":
            continue
        inner_js = outer_js.find("JavaScript")
        if inner_js is None or inner_js.attrib.get("class") != "com.fr.js.ReportletHyperlink":
            issues.append(
                {
                    "code": "C03",
                    "level": "FAIL",
                    "title": "ReportletHyperlink 缺少双层 <JavaScript> 嵌套",
                    "detail": f"超链 '{link_name}' 内层未嵌套 <JavaScript class=\"com.fr.js.ReportletHyperlink\">",
                    "fix_hint": "使用 fr_build_cpt 或 fr_edit_cpt_grid(attach_hyperlink) 生成标准双层超链结构",
                }
            )
            continue

        rn = inner_js.find("ReportletName")
        target_path = (rn.text or "").strip() if rn is not None else ""
        if reportlets_dir is not None and target_path.lower().endswith(".cpt"):
            rel = target_path.lstrip("/").replace("\\", "/")
            t_file = (reportlets_dir / rel).resolve()
            try:
                t_file.relative_to(reportlets_dir.resolve())
            except ValueError:
                t_file = None
            if t_file is not None and t_file.is_file():
                if rel not in target_param_cache:
                    try:
                        t_info = inspect_template(t_file)
                        pc = t_info.get("param_consistency") or {}
                        target_param_cache[rel] = set(pc.get("sql_params", [])) | set(pc.get("template_params", []))
                    except Exception:
                        target_param_cache[rel] = set()
                known = target_param_cache[rel]
                if known:
                    unknown = [
                        p_attr.attrib.get("name", "").strip()
                        for p_attr in inner_js.findall("./Parameters/Parameter/Attributes")
                        if p_attr.attrib.get("name", "").strip()
                        and not p_attr.attrib.get("name", "").strip().startswith("__")
                        and p_attr.attrib.get("name", "").strip() not in known
                    ]
                    if unknown:
                        issues.append(
                            {
                                "code": "C03",
                                "level": "WARN",
                                "title": "超链传参在目标子表中未声明",
                                "detail": f"超链 '{link_name}' -> {rel} 传入了目标未定义参数: {unknown}",
                                "fix_hint": f"用 fr_inspect_template 核对 {rel} 的参数名（已知: {sorted(known)}）",
                            }
                        )

    # C04: 宽表纸张宽度检测
    for rpt in root.findall("./Report"):
        cw_el = rpt.find("ColumnWidth")
        if cw_el is None or not cw_el.text:
            continue
        widths = []
        for token in cw_el.text.strip().split(","):
            token = token.strip()
            if token:
                try:
                    widths.append(int(token))
                except ValueError:
                    pass
        non_zero = [w for w in widths if w > 0]
        if len(non_zero) > 12:
            total_w = sum(non_zero)
            ps = rpt.find("./ReportAttrSet/ReportSettings/PaperSetting/PaperSize")
            paper_w = int(ps.attrib.get("width", "0")) if ps is not None else 0
            if paper_w == 0 or total_w > paper_w:
                issues.append(
                    {
                        "code": "C04",
                        "level": "WARN",
                        "title": "宽表纸张宽度不足，预览可能横向折行分页",
                        "detail": f"可见列 {len(non_zero)} 列总宽 {total_w} EMU，超过纸张宽度 {paper_w} EMU",
                        "fix_hint": "调用 fr_edit_cpt_grid(set_page_layout, auto_fit_paper=true) 自动扩宽纸张",
                    }
                )

    fail_count = sum(1 for i in issues if i["level"] == "FAIL")
    warn_count = sum(1 for i in issues if i["level"] == "WARN")
    return {
        "passed": fail_count == 0,
        "fail_count": fail_count,
        "warn_count": warn_count,
        "issues": issues,
    }


def check_hygiene(raw: bytes, text: str | None = None) -> dict[str, Any]:
    """检查 BOM、CRLF/裸 CR、']AA' 转义污染及 XML 可解析性。"""
    has_bom = raw.startswith(b"\xef\xbb\xbf")
    crlf = raw.count(b"\r\n")
    bare_cr = raw.count(b"\r") - crlf
    decoded = text if text is not None else raw.decode("utf-8-sig", errors="replace")
    double_escape_count = decoded.count("]AA")

    xml_valid = True
    xml_error = ""
    try:
        ET.fromstring(decoded)
    except ET.ParseError as exc:
        xml_valid = False
        xml_error = str(exc)

    return {
        "has_bom": has_bom,
        "crlf_count": crlf,
        "bare_cr_count": bare_cr,
        "double_escape_count": double_escape_count,
        "xml_valid": xml_valid,
        "xml_error": xml_error,
        "healthy": (not has_bom and crlf == 0 and bare_cr == 0 and double_escape_count == 0 and xml_valid),
    }


def _extract_sql_params(sql: str) -> list[str]:
    found: set[str] = set()
    for inner in re.findall(r"\$\{([^}]+)\}", sql):
        s = inner.strip()
        if re.fullmatch(r"[A-Za-z_]\w*", s):
            found.add(s)
            continue
        expr = re.sub(r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'', " ", s)
        for m in re.finditer(r"\blen\s*\(\s*([A-Za-z_]\w*)\s*\)", expr, re.I):
            ident = m.group(1)
            if ident.lower() not in FORMULA_KEYWORDS:
                found.add(ident)
        for m in re.finditer(r"(?:\+\s*([A-Za-z_]\w*)|([A-Za-z_]\w*)\s*\+)", expr):
            ident = m.group(1) or m.group(2)
            if ident and ident.lower() not in FORMULA_KEYWORDS:
                found.add(ident)
        for m in re.finditer(r"\b([A-Za-z_]\w*)\s*(?:==|!=|<>|=)", expr):
            ident = m.group(1)
            if ident.lower() not in FORMULA_KEYWORDS:
                found.add(ident)
    return sorted(found)


def _child_text(parent: ET.Element, tag: str) -> str:
    el = parent.find(tag)
    if el is None or el.text is None:
        return ""
    return el.text.strip()


def inspect_template(path: Path, reportlets_dir: Path | None = None) -> dict[str, Any]:
    """解析 .cpt / .frm 为结构化摘要 JSON，避免原始 XML 撑爆上下文。"""
    raw = path.read_bytes()
    text = raw.decode("utf-8-sig")
    hygiene = check_hygiene(raw, text)
    if not hygiene["xml_valid"]:
        return {
            "file": path.name,
            "hygiene": hygiene,
            "error": f"XML 解析失败: {hygiene['xml_error']}",
        }

    root = ET.fromstring(text)
    template_kind = path.suffix.lower().lstrip(".")

    # 1. 数据集
    datasets: list[dict[str, Any]] = []
    all_sql_params: set[str] = set()
    for td in root.findall("./TableDataMap/TableData"):
        ds_name = td.attrib.get("name", "")
        ds_class = td.attrib.get("class", "")
        db_name = ""
        conn_el = td.find("Connection")
        if conn_el is not None:
            db_name = _child_text(conn_el, "DatabaseName")
        sql_text = _child_text(td, "Query")
        ds_params: list[str] = []
        for p_attr in td.findall("./Parameters/Parameter/Attributes"):
            pname = p_attr.attrib.get("name", "").strip()
            if pname:
                ds_params.append(pname)
        sql_params = _extract_sql_params(sql_text)
        all_sql_params.update(sql_params)
        datasets.append(
            {
                "name": ds_name,
                "class": ds_class,
                "database_name": db_name,
                "declared_params": ds_params,
                "sql_params": sql_params,
                "sql": sql_text,
            }
        )

    # 2. 模板级参数（兼容根级 <Parameters> 与 11.x <ReportParameterAttr>/<Parameter>）
    template_params: list[str] = []
    for p_attr in root.findall("./Parameters/Parameter/Attributes") + root.findall(
        "./ReportParameterAttr/Parameter/Attributes"
    ):
        pname = p_attr.attrib.get("name", "").strip()
        if pname and pname not in template_params:
            template_params.append(pname)

    # 2b. 引用的服务器数据集（单元格绑定了 dsName 但不在当前模板 <TableDataMap> 内）
    local_ds_names = {d["name"] for d in datasets}
    referenced_server_datasets = sorted(
        {
            attr.attrib.get("dsName", "").strip()
            for attr in root.findall(".//O[@t='DSColumn']/Attributes")
            if attr.attrib.get("dsName", "").strip()
            and attr.attrib.get("dsName", "").strip() not in local_ds_names
        }
    )

    # 3. 控件与 JS 事件
    widgets: list[dict[str, Any]] = []
    js_events: list[dict[str, Any]] = []
    param_widget_names: set[str] = set()

    param_ui_root = root.find(".//ReportParameterAttr/ParameterUI")
    param_ui_ids = {id(el) for el in param_ui_root.iter()} if param_ui_root is not None else set()

    for container in root.iter():
        if container.tag not in ("InnerWidget", "Widget"):
            continue
        # 避免外层 BoundsWidget 重复统计 InnerWidget 的直接子 WidgetName
        wn_el = container.find("WidgetName")
        if wn_el is None:
            continue
        w_name = wn_el.attrib.get("name", "").strip()
        w_class = container.attrib.get("class", "")
        in_param_panel = id(container) in param_ui_ids
        if in_param_panel and w_name:
            param_widget_names.add(w_name)

        listeners: list[dict[str, str]] = []
        for lst in container.findall("Listener"):
            ev = lst.attrib.get("event", "")
            js_el = lst.find("JavaScript")
            content_el = js_el.find("Content") if js_el is not None else lst.find("Content")
            js_text = (content_el.text or "").strip() if content_el is not None else ""
            if ev or js_text:
                listeners.append({"event": ev, "js": js_text})
                js_events.append(
                    {
                        "scope": "parameter_panel" if in_param_panel else "body",
                        "widget": w_name,
                        "widget_class": w_class,
                        "event": ev,
                        "js": js_text,
                    }
                )

        widgets.append(
            {
                "name": w_name,
                "class": w_class,
                "in_parameter_panel": in_param_panel,
                "events": [item["event"] for item in listeners],
            }
        )

    # 模板级 WebAttr/其它位置挂的 Listener（不在 Widget/InnerWidget 直接子级下）
    widget_listener_ids = {
        id(lst)
        for c in root.iter()
        if c.tag in ("InnerWidget", "Widget") and c.find("WidgetName") is not None
        for lst in c.findall("Listener")
    }
    for lst in root.iter("Listener"):
        if id(lst) in widget_listener_ids:
            continue
        ev = lst.attrib.get("event", "")
        content_el = lst.find("./JavaScript/Content")
        if content_el is None:
            content_el = lst.find("Content")
        js_text = (content_el.text or "").strip() if content_el is not None else ""
        if js_text:
            js_events.append(
                {
                    "scope": "template",
                    "widget": "<template>",
                    "widget_class": "",
                    "event": ev,
                    "js": js_text,
                }
            )

    # 4. 图表与扩展报表块提示
    chart_widgets = [
        w["name"]
        for w in widgets
        if "chart" in w["class"].lower() or "echart" in w["class"].lower()
    ]
    chart_cells = sum(
        1
        for el in root.iter("O")
        if "chart" in el.attrib.get("class", "").lower()
    )

    # 5. 参数三处一致性核对
    ds_declared = {p for ds in datasets for p in ds["declared_params"]}
    all_widget_names = {w["name"] for w in widgets if w["name"]}
    missing_widgets_for_sql = sorted(
        p for p in all_sql_params if p not in all_widget_names and not p.startswith("fine_")
    )

    xml_semantics = check_xml_semantics(text, root, reportlets_dir=reportlets_dir)

    return {
        "file": path.name,
        "template_kind": template_kind,
        "root_tag": root.tag,
        "xml_version": root.attrib.get("xmlVersion", ""),
        "release_version": root.attrib.get("releaseVersion", ""),
        "hygiene": hygiene,
        "xml_semantics": xml_semantics,
        "datasets": datasets,
        "referenced_server_datasets": referenced_server_datasets,
        "template_params": template_params,
        "widgets_count": len(widgets),
        "widgets": widgets,
        "js_events": js_events,
        "charts": {
            "chart_widgets": chart_widgets,
            "cell_chart_count": chart_cells,
        },
        "param_consistency": {
            "sql_params": sorted(all_sql_params),
            "dataset_declared_params": sorted(ds_declared),
            "template_params": template_params,
            "parameter_panel_widgets": sorted(param_widget_names),
            "sql_params_missing_widget": missing_widgets_for_sql,
        },
    }


def next_version_viewlet(viewlet: str, reportlets_dir: Path) -> str:
    """为指定 viewlet 生成不冲突的下一版本号路径（例如 a.cpt -> a_v2.cpt -> a_v3.cpt）。"""
    rel = viewlet.strip().replace("\\", "/").lstrip("/")
    p = Path(rel)
    stem = p.stem
    suffix = p.suffix
    parent = p.parent

    m = re.match(r"^(.*)_v(\d+)$", stem)
    if m:
        base_stem = m.group(1)
        ver = int(m.group(2)) + 1
    else:
        base_stem = stem
        ver = 2

    while True:
        cand_name = f"{base_stem}_v{ver}{suffix}"
        cand_rel = (parent / cand_name).as_posix() if str(parent) != "." else cand_name
        if not (reportlets_dir / cand_rel).exists():
            return cand_rel
        ver += 1


def clone_template(src: Path, dst: Path) -> dict[str, Any]:
    """安全克隆模板文件到新路径，拒绝覆盖已存在文件，并保持 LF 与无 BOM。"""
    if not src.is_file():
        raise FileNotFoundError(f"源模板不存在: {src}")
    if dst.exists():
        raise FileExistsError(f"目标文件已存在，严禁覆盖旧版: {dst}")

    raw = src.read_bytes()
    text = raw.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
    hygiene = check_hygiene(text.encode("utf-8"), text)
    if not hygiene["xml_valid"]:
        raise ValueError(f"源模板 XML 无效，中止克隆: {hygiene['xml_error']}")

    dst.parent.mkdir(parents=True, exist_ok=True)
    with dst.open("w", encoding="utf-8", newline="\n") as f:
        f.write(text)

    return {
        "source": src.name,
        "target": dst.name,
        "bytes_written": dst.stat().st_size,
        "hygiene": hygiene,
    }


def _safe_cdata_payload(payload: str) -> str:
    if "]AA" in payload:
        raise ValueError("待写入内容包含异常转义 ']AA'，已中止")
    # 防止裸 ']]>' 破坏 XML CDATA 边界
    return payload.replace("]]>", "]]]]><![CDATA[>")


def _write_lf_utf8(dst: Path, text: str) -> dict[str, Any]:
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    hygiene = check_hygiene(normalized.encode("utf-8"), normalized)
    if not hygiene["xml_valid"]:
        raise ValueError(f"改写后 XML 校验失败，已中止写盘: {hygiene['xml_error']}")
    if not hygiene["healthy"]:
        raise ValueError(f"改写后文件卫生校验失败: {hygiene}")

    dst.parent.mkdir(parents=True, exist_ok=True)
    with dst.open("w", encoding="utf-8", newline="\n") as f:
        f.write(normalized)
    return hygiene


def patch_dataset_sql(
    src: Path,
    dst: Path,
    dataset_name: str,
    new_sql: str,
    database_name: str | None = None,
) -> dict[str, Any]:
    """定点替换模板中指定数据集的 SQL（及可选数据连接名），强制写入新文件。"""
    if src.resolve() == dst.resolve():
        raise ValueError("output_viewlet 不能与源模板相同，严禁覆盖原版文件")
    if dst.exists():
        raise FileExistsError(f"目标文件已存在，严禁覆盖旧版: {dst}")

    text = src.read_bytes().decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
    td_re = re.compile(
        rf'(<TableData\b[^>]*\bname="{re.escape(dataset_name)}"[^>]*>)(.*?)(</TableData>)',
        re.S,
    )
    matches = list(td_re.finditer(text))
    if len(matches) != 1:
        raise ValueError(f"数据集 '{dataset_name}' 唯一性断言失败：匹配到 {len(matches)} 处（要求 1 处）")

    m = matches[0]
    td_body = m.group(2)

    q_re = re.compile(r"(<Query>\s*)(?:<!\[CDATA\[(.*?)\]\]>|(.*?))(\s*</Query>)", re.S)
    q_matches = list(q_re.finditer(td_body))
    if len(q_matches) != 1:
        raise ValueError(f"数据集 '{dataset_name}' 内 <Query> 唯一性断言失败：匹配到 {len(q_matches)} 处")

    qm = q_matches[0]
    old_sql = (qm.group(2) if qm.group(2) is not None else qm.group(3) or "").strip()
    safe_sql = _safe_cdata_payload(new_sql.strip())
    new_td_body = (
        td_body[: qm.start()]
        + f"{qm.group(1)}<![CDATA[{safe_sql}]]>{qm.group(4)}"
        + td_body[qm.end() :]
    )

    old_db = ""
    if database_name:
        db_re = re.compile(r"(<DatabaseName>\s*)(?:<!\[CDATA\[(.*?)\]\]>|(.*?))(\s*</DatabaseName>)", re.S)
        db_matches = list(db_re.finditer(new_td_body))
        if len(db_matches) != 1:
            raise ValueError(
                f"数据集 '{dataset_name}' 内 <DatabaseName> 唯一性断言失败：匹配到 {len(db_matches)} 处"
            )
        dm = db_matches[0]
        old_db = (dm.group(2) if dm.group(2) is not None else dm.group(3) or "").strip()
        safe_db = _safe_cdata_payload(database_name.strip())
        new_td_body = (
            new_td_body[: dm.start()]
            + f"{dm.group(1)}<![CDATA[{safe_db}]]>{dm.group(4)}"
            + new_td_body[dm.end() :]
        )

    new_text = text[: m.start(2)] + new_td_body + text[m.end(2) :]
    hygiene = _write_lf_utf8(dst, new_text)

    return {
        "dataset": dataset_name,
        "old_sql": old_sql,
        "new_sql": new_sql.strip(),
        "old_database_name": old_db or None,
        "new_database_name": database_name,
        "hygiene": hygiene,
    }


def _find_enclosing_widget_span(text: str, widget_name: str) -> tuple[int, int, str]:
    wn_re = re.compile(rf'<WidgetName\s+name="{re.escape(widget_name)}"\s*/>', re.I)
    wn_matches = list(wn_re.finditer(text))
    if len(wn_matches) != 1:
        raise ValueError(f"控件 '{widget_name}' 唯一性断言失败：匹配到 {len(wn_matches)} 处（要求 1 处）")

    pos = wn_matches[0].start()

    # 优先寻找最近的直接包裹标签 InnerWidget，找不到再退回 Widget
    for tag in ("InnerWidget", "Widget"):
        open_re = re.compile(rf"<{tag}\b[^>]*>")
        close_tag = f"</{tag}>"
        opens = [m.start() for m in open_re.finditer(text, 0, pos)]
        for start in reversed(opens):
            end = text.find(close_tag, start)
            if end != -1 and end > pos:
                # 确认此区间内没有更内层同标签先闭合导致错位
                sub = text[start + len(tag) + 1 : end]
                if sub.count(f"<{tag}") == sub.count(close_tag):
                    return start, end + len(close_tag), tag
    raise ValueError(f"未能定位控件 '{widget_name}' 的外层 <InnerWidget>/<Widget> 容器")


def patch_js_event(
    src: Path,
    dst: Path,
    target_widget: str,
    event_type: str,
    js_code: str,
    *,
    insert_if_missing: bool = True,
) -> dict[str, Any]:
    """定点替换（或按需新增）指定控件下对应事件类型的 JS 代码，强制写入新文件。"""
    if src.resolve() == dst.resolve():
        raise ValueError("output_viewlet 不能与源模板相同，严禁覆盖原版文件")
    if dst.exists():
        raise FileExistsError(f"目标文件已存在，严禁覆盖旧版: {dst}")

    text = src.read_bytes().decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
    w_start, w_end, tag_name = _find_enclosing_widget_span(text, target_widget)
    widget_block = text[w_start:w_end]

    lst_re = re.compile(
        rf'(<Listener\b[^>]*\bevent="{re.escape(event_type)}"[^>]*>)(.*?)(</Listener>)',
        re.S | re.I,
    )
    lst_matches = list(lst_re.finditer(widget_block))
    safe_js = _safe_cdata_payload(js_code.strip())

    if len(lst_matches) == 1:
        lm = lst_matches[0]
        lst_body = lm.group(2)
        c_re = re.compile(r"(<Content>\s*)(?:<!\[CDATA\[(.*?)\]\]>|(.*?))(\s*</Content>)", re.S)
        c_matches = list(c_re.finditer(lst_body))
        if len(c_matches) != 1:
            raise ValueError(f"事件 '{event_type}' 内 <Content> 唯一性断言失败：匹配到 {len(c_matches)} 处")

        cm = c_matches[0]
        old_js = (cm.group(2) if cm.group(2) is not None else cm.group(3) or "").strip()
        new_lst_body = (
            lst_body[: cm.start()]
            + f"{cm.group(1)}<![CDATA[{safe_js}]]>{cm.group(4)}"
            + lst_body[cm.end() :]
        )
        new_widget_block = widget_block[: lm.start(2)] + new_lst_body + widget_block[lm.end(2) :]
        action = "updated"
    elif len(lst_matches) == 0 and insert_if_missing:
        wn_m = re.search(rf'<WidgetName\s+name="{re.escape(target_widget)}"\s*/>', widget_block, re.I)
        if not wn_m:
            raise ValueError(f"控件 '{target_widget}' 内未找到 <WidgetName> 插入锚点")
        safe_ev = xml_escape(event_type.strip(), {'"': "&quot;"})
        listener_xml = (
            f'<Listener event="{safe_ev}">\n'
            '<JavaScript class="com.fr.js.JavaScriptImpl">\n'
            "<Parameters/>\n"
            "<Content>\n"
            f"<![CDATA[{safe_js}]]></Content>\n"
            "</JavaScript>\n"
            "</Listener>\n"
        )
        new_widget_block = widget_block[: wn_m.start()] + listener_xml + widget_block[wn_m.start() :]
        old_js = ""
        action = "inserted"
    else:
        raise ValueError(
            f"控件 '{target_widget}' 下事件 '{event_type}' 唯一性断言失败：匹配到 {len(lst_matches)} 处"
        )

    new_text = text[:w_start] + new_widget_block + text[w_end:]
    hygiene = _write_lf_utf8(dst, new_text)

    return {
        "widget": target_widget,
        "container_tag": tag_name,
        "event_type": event_type,
        "action": action,
        "old_js": old_js,
        "new_js": js_code.strip(),
        "hygiene": hygiene,
    }


def _widget_class_for_type(widget_type: str) -> str:
    wt = widget_type.lower().strip()
    if wt == "date":
        return "com.fr.form.ui.DateEditor"
    if wt == "combo":
        return "com.fr.form.ui.ComboBox"
    if wt == "text":
        return "com.fr.form.ui.TextEditor"
    raise ValueError(f"不支持的 widget_type: {widget_type}（可选 text/date/combo）")


def _build_param_widget_pair_xml(
    name: str,
    label: str,
    default_value: str,
    widget_type: str,
    x: int,
    y: int,
) -> str:
    safe_name = xml_escape(name, {'"': "&quot;"})
    safe_lbl_name = xml_escape(f"Label{name}", {'"': "&quot;"})
    safe_lbl_text = _safe_cdata_payload(f"{label}:")
    safe_def = _safe_cdata_payload(default_value)
    w_class = _widget_class_for_type(widget_type)

    extra_attr = ""
    if widget_type.lower().strip() == "date":
        extra_attr = "<DateAttr/>\n"

    return (
        "<Widget class=\"com.fr.form.ui.container.WAbsoluteLayout$BoundsWidget\">\n"
        "<InnerWidget class=\"com.fr.form.ui.Label\">\n"
        f"<WidgetName name=\"{safe_lbl_name}\"/>\n"
        "<WidgetAttr description=\"\">\n"
        "<PrivilegeControl/>\n"
        "</WidgetAttr>\n"
        "<widgetValue>\n"
        "<O>\n"
        f"<![CDATA[{safe_lbl_text}]]></O>\n"
        "</widgetValue>\n"
        "<LabelAttr verticalcenter=\"true\" textalign=\"4\" autoline=\"true\"/>\n"
        "<FRFont name=\"SimSun\" style=\"0\" size=\"72\"/>\n"
        "<border style=\"0\" color=\"-723724\"/>\n"
        "</InnerWidget>\n"
        f"<BoundsAttr x=\"{x}\" y=\"{y}\" width=\"80\" height=\"21\"/>\n"
        "</Widget>\n"
        "<Widget class=\"com.fr.form.ui.container.WAbsoluteLayout$BoundsWidget\">\n"
        f"<InnerWidget class=\"{w_class}\">\n"
        f"<WidgetName name=\"{safe_name}\"/>\n"
        "<WidgetAttr description=\"\">\n"
        "<PrivilegeControl/>\n"
        "</WidgetAttr>\n"
        f"{extra_attr}"
        "<widgetValue>\n"
        "<O>\n"
        f"<![CDATA[{safe_def}]]></O>\n"
        "</widgetValue>\n"
        "</InnerWidget>\n"
        f"<BoundsAttr x=\"{x + 85}\" y=\"{y}\" width=\"120\" height=\"21\"/>\n"
        "</Widget>"
    )


def _build_parameter_xml(name: str, default_value: str) -> str:
    safe_name = xml_escape(name, {'"': "&quot;"})
    safe_def = _safe_cdata_payload(default_value)
    return (
        "<Parameter>\n"
        f"<Attributes name=\"{safe_name}\"/>\n"
        "<O>\n"
        f"<![CDATA[{safe_def}]]></O>\n"
        "</Parameter>"
    )


def create_cpt_from_sql(
    dst: Path,
    sql: str,
    columns: list[str],
    *,
    database_name: str = "FRDemo",
    dataset_name: str = "ds1",
    title: str = "",
    column_labels: dict[str, str] | None = None,
    params: list[dict[str, str]] | None = None,
    detail_mode: str = "list",
) -> dict[str, Any]:
    """根据 SQL 与字段清单从零生成标准 FineReport 11.x 兼容 .cpt 模板。"""
    if dst.exists():
        raise FileExistsError(f"目标文件已存在，严禁覆盖旧版: {dst}")
    if not columns:
        raise ValueError("columns 不能为空，至少提供一个结果列名")
    if detail_mode not in ("list", "group"):
        raise ValueError(f"不支持的 detail_mode: {detail_mode}（可选 list/group）")

    if params is None:
        inferred = [p for p in _extract_sql_params(sql) if not p.startswith("fine_")]
        param_specs = [
            {"name": p, "default": "", "widget_type": "text", "label": p}
            for p in inferred
        ]
    else:
        param_specs = [
            {
                "name": str(item["name"]).strip(),
                "default": str(item.get("default", "")),
                "widget_type": str(item.get("widget_type", "text")).strip() or "text",
                "label": str(item.get("label", item["name"])).strip(),
            }
            for item in params
            if str(item.get("name", "")).strip()
        ]

    safe_ds = xml_escape(dataset_name, {'"': "&quot;"})
    safe_db = _safe_cdata_payload(database_name.strip())
    safe_sql = _safe_cdata_payload(sql.strip())

    if param_specs:
        ds_params_xml = "<Parameters>\n" + "\n".join(
            _build_parameter_xml(p["name"], p["default"]) for p in param_specs
        ) + "\n</Parameters>"
    else:
        ds_params_xml = "<Parameters/>"

    col_count = len(columns)
    col_widths = ",".join(["3657600"] * max(col_count, 4))
    has_title = bool(title.strip())
    header_row = 1 if has_title else 0
    data_row = header_row + 1
    row_heights = ",".join(["1066800", "723900", "723900"] if has_title else ["723900", "723900"])

    cells: list[str] = []
    if has_title:
        safe_title = _safe_cdata_payload(title.strip())
        cells.append(
            f"<C c=\"0\" r=\"0\" cs=\"{col_count}\" s=\"0\">\n"
            "<O>\n"
            f"<![CDATA[{safe_title}]]></O>\n"
            "<PrivilegeControl/>\n"
            "<Expand/>\n"
            "</C>"
        )

    labels_map = column_labels or {}
    grouper_xml = (
        "<RG class=\"com.fr.report.cellElement.core.FunctionGrouper\">\n<Attr divideMode=\"1\"/>\n</RG>"
        if detail_mode == "list"
        else "<RG class=\"com.fr.report.cellElement.core.FunctionGrouper\"/>"
    )

    for idx, col in enumerate(columns):
        lbl = labels_map.get(col, col)
        cells.append(
            f"<C c=\"{idx}\" r=\"{header_row}\" s=\"1\">\n"
            "<O>\n"
            f"<![CDATA[{_safe_cdata_payload(lbl)}]]></O>\n"
            "<PrivilegeControl/>\n"
            "<Expand/>\n"
            "</C>"
        )
        safe_col = xml_escape(col, {'"': "&quot;"})
        cells.append(
            f"<C c=\"{idx}\" r=\"{data_row}\" s=\"2\">\n"
            "<O t=\"DSColumn\">\n"
            f"<Attributes dsName=\"{safe_ds}\" columnName=\"{safe_col}\"/>\n"
            "<Complex/>\n"
            f"{grouper_xml}\n"
            "<Parameters/>\n"
            "</O>\n"
            "<PrivilegeControl/>\n"
            "<Expand dir=\"0\"/>\n"
            "</C>"
        )

    param_attr_xml = ""
    if param_specs:
        widget_blocks: list[str] = []
        for idx, ps in enumerate(param_specs):
            col_slot = idx % 3
            row_slot = idx // 3
            wx = 20 + col_slot * 230
            wy = 20 + row_slot * 36
            widget_blocks.append(
                _build_param_widget_pair_xml(
                    ps["name"], ps["label"], ps["default"], ps["widget_type"], wx, wy
                )
            )
        rows_used = (len(param_specs) - 1) // 3 + 1
        panel_height = max(66, rows_used * 36 + 34)
        search_x = 730
        search_y = 20 + (rows_used - 1) * 36
        widget_blocks.append(
            "<Widget class=\"com.fr.form.ui.container.WAbsoluteLayout$BoundsWidget\">\n"
            "<InnerWidget class=\"com.fr.report.web.button.form.FormSubmitButton\">\n"
            "<WidgetName name=\"Search\"/>\n"
            "<WidgetAttr description=\"\">\n"
            "<PrivilegeControl/>\n"
            "</WidgetAttr>\n"
            "<Text>\n"
            "<![CDATA[查询]]></Text>\n"
            "<Hotkeys>\n"
            "<![CDATA[enter]]></Hotkeys>\n"
            "</InnerWidget>\n"
            f"<BoundsAttr x=\"{search_x}\" y=\"{search_y}\" width=\"80\" height=\"21\"/>\n"
            "</Widget>"
        )
        tpl_params_xml = "\n".join(_build_parameter_xml(p["name"], p["default"]) for p in param_specs)
        param_attr_xml = (
            "\n<ReportParameterAttr>\n"
            "<Attributes showWindow=\"true\" delayPlaying=\"true\" windowPosition=\"1\" align=\"0\" useParamsTemplate=\"false\"/>\n"
            "<PWTitle>\n"
            "<![CDATA[参数]]></PWTitle>\n"
            "<ParameterUI class=\"com.fr.report.parameter.FormParameterUI\">\n"
            f"<DesignAttr width=\"960\" height=\"{panel_height}\"/>\n"
            "<Layout class=\"com.fr.form.ui.container.WAbsoluteLayout\">\n"
            "<WidgetName name=\"para\"/>\n"
            "<WidgetAttr description=\"\">\n"
            "<PrivilegeControl/>\n"
            "</WidgetAttr>\n"
            + "\n".join(widget_blocks)
            + "\n<LCAttr vgap=\"0\" hgap=\"0\"/>\n"
            "</Layout>\n"
            "<DesignAttr/>\n"
            "</ParameterUI>\n"
            + tpl_params_xml
            + "\n</ReportParameterAttr>"
        )

    xml_text = (
        "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n"
        "<WorkBook xmlVersion=\"20170720\" releaseVersion=\"10.0.0\">\n"
        "<TableDataMap>\n"
        f"<TableData name=\"{safe_ds}\" class=\"com.fr.data.impl.DBTableData\">\n"
        f"{ds_params_xml}\n"
        "<Attributes maxMemRowCount=\"-1\"/>\n"
        "<Connection class=\"com.fr.data.impl.NameDatabaseConnection\">\n"
        "<DatabaseName>\n"
        f"<![CDATA[{safe_db}]]></DatabaseName>\n"
        "</Connection>\n"
        "<Query>\n"
        f"<![CDATA[{safe_sql}]]></Query>\n"
        "<PageQuery>\n"
        "<![CDATA[]]></PageQuery>\n"
        "</TableData>\n"
        "</TableDataMap>\n"
        "<Report class=\"com.fr.report.worksheet.WorkSheet\" name=\"sheet1\">\n"
        "<ReportPageAttr>\n<HR/>\n<FR/>\n<HC/>\n<FC/>\n</ReportPageAttr>\n"
        f"<RowHeight defaultValue=\"723900\">\n<![CDATA[{row_heights}]]></RowHeight>\n"
        f"<ColumnWidth defaultValue=\"2743200\">\n<![CDATA[{col_widths}]]></ColumnWidth>\n"
        "<CellElementList>\n"
        + "\n".join(cells)
        + "\n</CellElementList>\n"
        "<ReportAttrSet>\n<ReportSettings headerHeight=\"0\" footerHeight=\"0\">\n<PaperSetting/>\n</ReportSettings>\n</ReportAttrSet>\n"
        "</Report>"
        + param_attr_xml
        + "\n<StyleList>\n"
        "<Style horizontal_alignment=\"0\" imageLayout=\"1\">\n"
        "<FRFont name=\"SimSun\" style=\"1\" size=\"108\"/>\n"
        "<Background name=\"NullBackground\"/>\n"
        "<Border/>\n"
        "</Style>\n"
        "<Style horizontal_alignment=\"0\" imageLayout=\"1\">\n"
        "<FRFont name=\"SimSun\" style=\"1\" size=\"72\"/>\n"
        "<Background name=\"ColorBackground\" color=\"-1577999\"/>\n"
        "<Border>\n"
        "<Top style=\"1\" color=\"-6697729\"/><Bottom style=\"1\" color=\"-6697729\"/>\n"
        "<Left style=\"1\" color=\"-6697729\"/><Right style=\"1\" color=\"-6697729\"/>\n"
        "</Border>\n"
        "</Style>\n"
        "<Style horizontal_alignment=\"0\" imageLayout=\"1\">\n"
        "<FRFont name=\"SimSun\" style=\"0\" size=\"72\"/>\n"
        "<Background name=\"NullBackground\"/>\n"
        "<Border>\n"
        "<Top style=\"1\" color=\"-6697729\"/><Bottom style=\"1\" color=\"-6697729\"/>\n"
        "<Left style=\"1\" color=\"-6697729\"/><Right style=\"1\" color=\"-6697729\"/>\n"
        "</Border>\n"
        "</Style>\n"
        "</StyleList>\n"
        "</WorkBook>\n"
    )

    hygiene = _write_lf_utf8(dst, xml_text)
    inspected = inspect_template(dst)
    return {
        "dataset": dataset_name,
        "database_name": database_name,
        "columns": columns,
        "params": [p["name"] for p in param_specs],
        "detail_mode": detail_mode,
        "bytes_written": dst.stat().st_size,
        "hygiene": hygiene,
        "param_consistency": inspected.get("param_consistency"),
    }


def _upsert_param_in_parameters_block(block: str, param_name: str, default_value: str) -> tuple[str, str]:
    """在 <Parameters>...</Parameters> 或 <Parameters/> 块内新增或更新指定参数。"""
    p_xml = _build_parameter_xml(param_name, default_value)
    if block.strip() == "<Parameters/>":
        return f"<Parameters>\n{p_xml}\n</Parameters>", "inserted"

    p_re = re.compile(
        rf'(<Parameter>\s*<Attributes\s+name="{re.escape(param_name)}"\s*/>)(.*?)(</Parameter>)',
        re.S,
    )
    matches = list(p_re.finditer(block))
    if len(matches) == 1:
        m = matches[0]
        safe_def = _safe_cdata_payload(default_value)
        new_body = f"\n<O>\n<![CDATA[{safe_def}]]></O>\n"
        return block[: m.start(2)] + new_body + block[m.end(2) :], "updated"
    if len(matches) > 1:
        raise ValueError(f"参数 '{param_name}' 存在 {len(matches)} 个重复定义")

    close_idx = block.rfind("</Parameters>")
    if close_idx == -1:
        raise ValueError("未找到闭合标签 </Parameters>")
    return block[:close_idx] + p_xml + "\n" + block[close_idx:], "inserted"


def upsert_param(
    src: Path,
    dst: Path,
    param_name: str,
    *,
    default_value: str = "",
    dataset_name: str | None = None,
    widget_type: str = "text",
    label: str | None = None,
) -> dict[str, Any]:
    """三处一致同步增改参数：数据集参数、模板参数与参数面板控件，强制输出新文件。"""
    if src.resolve() == dst.resolve():
        raise ValueError("output_viewlet 不能与源模板相同，严禁覆盖原版文件")
    if dst.exists():
        raise FileExistsError(f"目标文件已存在，严禁覆盖旧版: {dst}")
    if not re.fullmatch(r"[A-Za-z_]\w*", param_name.strip()):
        raise ValueError(f"非法参数名 '{param_name}'（仅支持字母/数字/下划线且不以数字开头）")
    _widget_class_for_type(widget_type)

    text = src.read_bytes().decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
    lbl = label or param_name

    # 1. 同步数据集 <Parameters>
    td_re = re.compile(r'(<TableData\b[^>]*\bname="([^"]+)"[^>]*>)(.*?)(</TableData>)', re.S)
    updated_datasets: list[dict[str, str]] = []
    td_matches = list(td_re.finditer(text))
    if dataset_name:
        target_tds = [m for m in td_matches if m.group(2) == dataset_name]
        if len(target_tds) != 1:
            raise ValueError(f"数据集 '{dataset_name}' 唯一性断言失败：匹配到 {len(target_tds)} 处")
    else:
        target_tds = [
            m
            for m in td_matches
            if param_name in _extract_sql_params(m.group(3))
        ]
        if not target_tds and len(td_matches) == 1:
            target_tds = td_matches

    for m in reversed(target_tds):
        ds_nm = m.group(2)
        td_body = m.group(3)
        ps_re = re.compile(r"(<Parameters/>|<Parameters>.*?</Parameters>)", re.S)
        ps_m = ps_re.search(td_body)
        if not ps_m:
            raise ValueError(f"数据集 '{ds_nm}' 内缺少 <Parameters> 节点")
        new_ps, action = _upsert_param_in_parameters_block(ps_m.group(1), param_name, default_value)
        new_td_body = td_body[: ps_m.start(1)] + new_ps + td_body[ps_m.end(1) :]
        text = text[: m.start(3)] + new_td_body + text[m.end(3) :]
        updated_datasets.append({"dataset": ds_nm, "action": action})
    updated_datasets.reverse()

    # 2. 同步模板 <ReportParameterAttr> 与 <ParameterUI> 控件
    rpa_re = re.compile(r"(<ReportParameterAttr>)(.*?)(</ReportParameterAttr>)", re.S)
    rpa_matches = list(rpa_re.finditer(text))
    tpl_param_action = ""
    widget_action = ""

    if len(rpa_matches) == 0:
        widget_xml = _build_param_widget_pair_xml(param_name, lbl, default_value, widget_type, 20, 20)
        new_rpa = (
            "\n<ReportParameterAttr>\n"
            "<Attributes showWindow=\"true\" delayPlaying=\"true\" windowPosition=\"1\" align=\"0\" useParamsTemplate=\"false\"/>\n"
            "<PWTitle>\n<![CDATA[参数]]></PWTitle>\n"
            "<ParameterUI class=\"com.fr.report.parameter.FormParameterUI\">\n"
            "<DesignAttr width=\"960\" height=\"66\"/>\n"
            "<Layout class=\"com.fr.form.ui.container.WAbsoluteLayout\">\n"
            "<WidgetName name=\"para\"/>\n"
            "<WidgetAttr description=\"\">\n<PrivilegeControl/>\n</WidgetAttr>\n"
            f"{widget_xml}\n"
            "<Widget class=\"com.fr.form.ui.container.WAbsoluteLayout$BoundsWidget\">\n"
            "<InnerWidget class=\"com.fr.report.web.button.form.FormSubmitButton\">\n"
            "<WidgetName name=\"Search\"/>\n"
            "<WidgetAttr description=\"\">\n<PrivilegeControl/>\n</WidgetAttr>\n"
            "<Text>\n<![CDATA[查询]]></Text>\n<Hotkeys>\n<![CDATA[enter]]></Hotkeys>\n"
            "</InnerWidget>\n"
            "<BoundsAttr x=\"730\" y=\"20\" width=\"80\" height=\"21\"/>\n"
            "</Widget>\n"
            "<LCAttr vgap=\"0\" hgap=\"0\"/>\n"
            "</Layout>\n"
            "<DesignAttr/>\n"
            "</ParameterUI>\n"
            + _build_parameter_xml(param_name, default_value)
            + "\n</ReportParameterAttr>"
        )
        insert_anchor = text.rfind("</Report>")
        if insert_anchor != -1:
            pos = insert_anchor + len("</Report>")
        else:
            pos = text.rfind("</WorkBook>")
            if pos == -1:
                pos = text.rfind("</Form>")
        if pos == -1:
            raise ValueError("未找到 </Report>、</WorkBook> 或 </Form> 锚点，无法注入 <ReportParameterAttr>")
        text = text[:pos] + new_rpa + text[pos:]
        tpl_param_action = "inserted_block"
        widget_action = "inserted"
    elif len(rpa_matches) == 1:
        rm = rpa_matches[0]
        rpa_body = rm.group(2)

        # 2a) 同步 <ParameterUI> 控件
        pui_re = re.compile(r"(<ParameterUI\b[^>]*>)(.*?)(</ParameterUI>)", re.S)
        pui_m = pui_re.search(rpa_body)
        if pui_m:
            pui_body = pui_m.group(2)
            wn_re = re.compile(rf'<WidgetName\s+name="{re.escape(param_name)}"\s*/>', re.I)
            if wn_re.search(pui_body):
                w_start, w_end, _ = _find_enclosing_widget_span(pui_body, param_name)
                w_block = pui_body[w_start:w_end]
                wv_re = re.compile(
                    r"(<widgetValue>\s*<O(?:\s+[^>]*)?>\s*)(?:<!\[CDATA\[(.*?)\]\]>|(.*?))(\s*</O>\s*</widgetValue>)",
                    re.S,
                )
                wv_m = wv_re.search(w_block)
                if wv_m:
                    safe_def = _safe_cdata_payload(default_value)
                    new_w = (
                        w_block[: wv_m.start()]
                        + f"{wv_m.group(1)}<![CDATA[{safe_def}]]>{wv_m.group(4)}"
                        + w_block[wv_m.end() :]
                    )
                    pui_body = pui_body[:w_start] + new_w + pui_body[w_end:]
                    widget_action = "updated"
                else:
                    widget_action = "existing_kept"
            else:
                ys = [int(y) for y in re.findall(r'<BoundsAttr\b[^>]*\by="(\d+)"', pui_body)]
                next_y = (max(ys) + 36) if ys else 20
                new_pair = _build_param_widget_pair_xml(
                    param_name, lbl, default_value, widget_type, 20, next_y
                )
                anchor = pui_body.find("<LCAttr")
                if anchor == -1:
                    anchor = pui_body.rfind("</Layout>")
                if anchor == -1:
                    raise ValueError("<ParameterUI> 内缺少 </Layout> 锚点，无法插入控件")
                pui_body = pui_body[:anchor] + new_pair + "\n" + pui_body[anchor:]
                widget_action = "inserted"

            rpa_body = rpa_body[: pui_m.start(2)] + pui_body + rpa_body[pui_m.end(2) :]

        # 2b) 同步 <ReportParameterAttr> 下的 <Parameter>（仅在 </ParameterUI> 之后检索，避开控件数据字典参数）
        pui_after_m = pui_re.search(rpa_body)
        tail_offset = pui_after_m.end(3) if pui_after_m else 0
        rpa_tail = rpa_body[tail_offset:]
        tp_re = re.compile(
            rf'(<Parameter>\s*<Attributes\s+name="{re.escape(param_name)}"\s*/>)(.*?)(</Parameter>)',
            re.S,
        )
        tp_matches = list(tp_re.finditer(rpa_tail))
        if len(tp_matches) == 1:
            tm = tp_matches[0]
            safe_def = _safe_cdata_payload(default_value)
            rpa_tail = rpa_tail[: tm.start(2)] + f"\n<O>\n<![CDATA[{safe_def}]]></O>\n" + rpa_tail[tm.end(2) :]
            rpa_body = rpa_body[:tail_offset] + rpa_tail
            tpl_param_action = "updated"
        elif len(tp_matches) == 0:
            rpa_body = rpa_body.rstrip() + "\n" + _build_parameter_xml(param_name, default_value) + "\n"
            tpl_param_action = "inserted"
        else:
            raise ValueError(f"模板参数 '{param_name}' 在 <ReportParameterAttr> 内出现 {len(tp_matches)} 次")

        text = text[: rm.start(2)] + rpa_body + text[rm.end(2) :]
    else:
        raise ValueError(f"模板中存在 {len(rpa_matches)} 个 <ReportParameterAttr> 块")

    hygiene = _write_lf_utf8(dst, text)
    inspected = inspect_template(dst)
    return {
        "param_name": param_name,
        "default_value": default_value,
        "widget_type": widget_type,
        "updated_datasets": updated_datasets,
        "template_param_action": tpl_param_action,
        "widget_action": widget_action,
        "hygiene": hygiene,
        "param_consistency": inspected.get("param_consistency"),
    }

