"""通用语义网格报表构建与增量编辑引擎（屏蔽 FineReport 原始 XML 细节）。"""
from __future__ import annotations

import re
import uuid
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape as xml_escape

from .config import Settings
from .gates import run_js_gate, run_sql_gate
from .xml_engine import (
    _extract_sql_params,
    _safe_cdata_payload,
    _write_lf_utf8,
    check_xml_semantics,
    parse_a1,
    to_a1,
)

TZ8 = timezone(timedelta(hours=8))
DEFAULT_ROW_HEIGHT_EMU = 723900
DEFAULT_COL_WIDTH_EMU = 2743200
EMU_PER_CHAR = 290000
EMU_PER_PT = 38100

OP_CODE_MAP = {
    "==": "0",
    "=": "0",
    "!=": "1",
    "<>": "1",
    ">": "2",
    ">=": "3",
    "<": "4",
    "<=": "5",
}

ALIGN_MAP = {"center": 0, "left": 2, "right": 4}
VALIGN_MAP = {"middle": 0, "top": 1, "bottom": 3}

FORMAT_PRESETS = {
    "int": "#,##0",
    "integer": "#,##0",
    "currency": "#,##0.00",
    "decimal": "#,##0.00",
    "percent_1": "0.0%",
    "percent_2": "0.00%",
    "percent_0": "0%",
}


def _cdata(text: str) -> str:
    return f"<![CDATA[{_safe_cdata_payload(text)}]]>"


def _parse_color(color: Any, default: int | None = None) -> int | None:
    if color is None or color == "":
        return default
    if isinstance(color, int):
        return color
    s = str(color).strip()
    if s.startswith("#"):
        hex_part = s[1:]
        if len(hex_part) == 8:
            hex_part = hex_part[2:]
        if len(hex_part) != 6:
            raise ValueError(f"非法颜色值: {color!r}（需要 #RRGGBB）")
        return int(hex_part, 16) - (1 << 24)
    try:
        return int(s)
    except ValueError as exc:
        raise ValueError(f"非法颜色值: {color!r}") from exc


def _resolve_format(fmt: str | None) -> str | None:
    if not fmt:
        return None
    return FORMAT_PRESETS.get(fmt.strip().lower(), fmt.strip())


def _date_str_to_ms(date_str: str) -> str:
    s = date_str.strip()
    m = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", s)
    if not m:
        raise ValueError(f"日期默认值必须为 YYYY-MM-DD 格式: {date_str!r}")
    y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    dt = datetime(y, mo, d, 0, 0, 0, tzinfo=TZ8)
    return str(int(dt.timestamp() * 1000))


def _parse_coord_or_range(spec: dict[str, Any]) -> tuple[int, int, int, int]:
    """从 {'coord': 'A5:C6'} 或 {'c': 0, 'r': 4, 'cs': 1, 'rs': 1} 解析 0-based (c, r, cs, rs)。"""
    coord = spec.get("coord")
    if coord is not None:
        s = str(coord).strip()
        if ":" in s:
            left, right = s.split(":", 1)
            c1, r1 = parse_a1(left)
            c2, r2 = parse_a1(right)
            if c2 < c1 or r2 < r1:
                raise ValueError(f"非法区域范围（右下角不能小于左上角）: {s!r}")
            return c1, r1, c2 - c1 + 1, r2 - r1 + 1
        c1, r1 = parse_a1(s)
        return c1, r1, max(1, int(spec.get("cs", 1))), max(1, int(spec.get("rs", 1)))
    if "c" in spec and "r" in spec:
        c0 = int(spec["c"])
        r0 = int(spec["r"])
        cs = max(1, int(spec.get("cs", 1)))
        rs = max(1, int(spec.get("rs", 1)))
        if c0 < 0 or r0 < 0:
            raise ValueError(f"c/r 不能为负数: c={c0}, r={r0}")
        return c0, r0, cs, rs
    raise ValueError(f"单元格缺少 coord 或 c/r 定位信息: {spec!r}")


def _col_letter_to_idx(col_str: str) -> int:
    c, _ = parse_a1(f"{col_str.strip()}1")
    return c


def _shift_formula_cols(formula: str, at_col: int, delta: int = 1) -> str:
    """将公式中 >= at_col 的单元格引用向右平移 delta 列（如 E5 -> F5），保留跨表/参数与字符串。"""
    col_cell_re = re.compile(r"(?<![A-Za-z0-9_$])(\$?)([A-Z]{1,3})(\$?\d+)\b")

    def _repl(m: re.Match[str]) -> str:
        abs_c, col_letters, row_part = m.group(1), m.group(2), m.group(3)
        try:
            idx, _ = parse_a1(f"{col_letters}1")
        except ValueError:
            return m.group(0)
        if idx >= at_col:
            new_letters = to_a1(idx + delta, 0)[:-1]
            return f"{abs_c}{new_letters}{row_part}"
        return m.group(0)

    # 避免替换双引号字符串字面量内部文本
    parts = re.split(r'("(?:\\.|[^"\\])*")', formula)
    for i in range(0, len(parts), 2):
        parts[i] = col_cell_re.sub(_repl, parts[i])
    return "".join(parts)


def _shift_a1_ref(ref: str, at_col: int, delta: int = 1) -> str:
    c, r = parse_a1(ref)
    if c >= at_col:
        return to_a1(c + delta, r)
    return ref


def _style_xml(style_spec: dict[str, Any] | None) -> tuple[tuple[Any, ...], str]:
    st = style_spec or {}
    align_raw = st.get("align", "center")
    align = ALIGN_MAP.get(str(align_raw).lower(), align_raw) if not isinstance(align_raw, int) else align_raw
    valign_raw = st.get("valign")
    valign = (
        VALIGN_MAP.get(str(valign_raw).lower(), valign_raw)
        if valign_raw is not None and not isinstance(valign_raw, int)
        else valign_raw
    )
    bold = bool(st.get("bold", False))
    underline = bool(st.get("underline", False))
    size = int(st.get("size", 72))
    fg = _parse_color(st.get("fg"))
    bg = _parse_color(st.get("bg"))
    fmt = _resolve_format(st.get("format"))
    border = bool(st.get("border", True))
    border_color = _parse_color(st.get("border_color"), default=-4144960)
    font_name = str(st.get("font", "Microsoft YaHei UI"))

    key = (font_name, align, valign, bold, underline, size, fg, bg, fmt, border, border_color)
    v_attr = f' vertical_alignment="{valign}"' if valign is not None else ""
    lines = [f'<Style horizontal_alignment="{align}"{v_attr} imageLayout="1">']
    if fmt is not None:
        lines.append('<Format class="com.fr.base.CoreDecimalFormat" roundingMode="6">')
        lines.append(_cdata(fmt))
        lines.append("</Format>")
    style_bit = "1" if bold else "0"
    ul_attr = ' underline="1"' if underline else ""
    fg_attr = f' foreground="{fg}"' if fg is not None else ""
    safe_font = xml_escape(font_name, {'"': "&quot;"})
    lines.append(f'<FRFont name="{safe_font}" style="{style_bit}" size="{size}"{fg_attr}{ul_attr}/>')
    if bg is not None:
        lines.append('<Background name="ColorBackground">')
        lines.append(f'<color><FineColor color="{bg}" hor="-1" ver="-1"/></color>')
        lines.append("</Background>")
    else:
        lines.append('<Background name="NullBackground"/>')
    if border:
        lines.append("<Border>")
        for side in ("Top", "Bottom", "Left", "Right"):
            lines.append(
                f'<{side} style="1"><color><FineColor color="{border_color}" hor="-1" ver="-1"/></color></{side}>'
            )
        lines.append("</Border>")
    else:
        lines.append("<Border/>")
    lines.append("</Style>")
    return key, "\n".join(lines)


class StyleRegistry:
    def __init__(self, initial_styles: list[str] | None = None) -> None:
        self._map: dict[tuple[Any, ...], int] = {}
        self.styles: list[str] = list(initial_styles or [])

    def register(self, style_spec: dict[str, Any] | None = None) -> int:
        key, xml = _style_xml(style_spec)
        if key not in self._map:
            idx = len(self.styles)
            self._map[key] = idx
            self.styles.append(xml)
        return self._map[key]


def _build_highlights_xml(highlights: list[dict[str, Any]] | None) -> str:
    if not highlights:
        return ""
    items: list[str] = []
    for idx, hl in enumerate(highlights, 1):
        op_raw = str(hl.get("op", "<")).strip()
        op_code = OP_CODE_MAP.get(op_raw, op_raw if op_raw in OP_CODE_MAP.values() else None)
        if op_code is None:
            raise ValueError(f"不支持的高亮比较符: {op_raw!r}（可选 <, <=, >, >=, ==, !=）")
        val = hl.get("value", 0)
        if isinstance(val, bool):
            val_tag = f'<O t="B">\n{_cdata(str(val).lower())}</O>'
        elif isinstance(val, int):
            val_tag = f'<O t="I">\n{_cdata(str(val))}</O>'
        elif isinstance(val, float):
            val_tag = f'<O t="D">\n{_cdata(str(val))}</O>'
        else:
            val_tag = f"<O>\n{_cdata(str(val))}</O>"
        name = str(hl.get("name") or f"条件属性{idx}")
        actions: list[str] = []
        fg = _parse_color(hl.get("fg"))
        bg = _parse_color(hl.get("bg"))
        if fg is not None:
            actions.append(
                '<HighlightAction class="com.fr.report.cell.cellattr.highlight.ForegroundHighlightAction">\n'
                f'<Foreground color="{fg}"/>\n'
                "</HighlightAction>"
            )
        if bg is not None:
            actions.append(
                '<HighlightAction class="com.fr.report.cell.cellattr.highlight.BackgroundHighlightAction">\n'
                '<Scope val="1"/>\n'
                f'<Background name="ColorBackground" color="{bg}"/>\n'
                "</HighlightAction>"
            )
        if not actions:
            fg = _parse_color("#DC2626")
            actions.append(
                '<HighlightAction class="com.fr.report.cell.cellattr.highlight.ForegroundHighlightAction">\n'
                f'<Foreground color="{fg}"/>\n'
                "</HighlightAction>"
            )
        items.append(
            "<Highlight class=\"com.fr.report.cell.cellattr.highlight.DefaultHighlight\">\n"
            f"<Name>\n{_cdata(name)}</Name>\n"
            "<Condition class=\"com.fr.data.condition.ObjectCondition\">\n"
            f"<Compare op=\"{op_code}\">\n{val_tag}\n</Compare>\n"
            "</Condition>\n"
            + "\n".join(actions)
            + "\n</Highlight>"
        )
    return "<HighlightList>\n" + "\n".join(items) + "\n</HighlightList>"


def _build_hyperlinks_xml(hyperlinks: list[dict[str, Any]] | None) -> str:
    if not hyperlinks:
        return ""
    entries: list[str] = []
    for item in hyperlinks:
        name = xml_escape(str(item.get("name", "钻取详情")), {'"': "&quot;"})
        reportlet = str(item.get("reportlet", "")).strip()
        if not reportlet:
            raise ValueError(f"超链 '{name}' 缺少目标 reportlet 路径")
        if not reportlet.startswith("/"):
            reportlet = "/" + reportlet
        target = str(item.get("target", "_blank")).strip() or "_blank"
        show_pi = "true" if item.get("show_pi", True) else "false"
        is_dialog = target == "_dialog"
        w = int(item.get("width", 1280 if is_dialog else 900))
        h = int(item.get("height", 760 if is_dialog else 600))
        params_dict = item.get("params") or {}
        if params_dict:
            p_xml_list: list[str] = []
            for pk, pv in params_dict.items():
                pk_safe = xml_escape(str(pk).strip(), {'"': "&quot;"})
                pv_str = str(pv)
                if pv_str.startswith("="):
                    val_block = (
                        '<O t="XMLable" class="com.fr.base.Formula">\n'
                        f"<Attributes>\n{_cdata(pv_str)}</Attributes>\n</O>"
                    )
                else:
                    val_block = f"<O>\n{_cdata(pv_str)}</O>"
                p_xml_list.append(f'<Parameter>\n<Attributes name="{pk_safe}"/>\n{val_block}\n</Parameter>')
            params_xml = "<Parameters>\n" + "\n".join(p_xml_list) + "\n</Parameters>"
        else:
            params_xml = "<Parameters/>"

        dialog_block = ""
        if is_dialog:
            d_title = str(item.get("dialog_title", item.get("name", "")))
            dialog_block = (
                "\n<Attr>\n"
                '<DialogAttr class="com.fr.js.ReportletHyperlinkDialogAttr">\n'
                f"<O>\n{_cdata(d_title)}</O>\n"
                '<Location center="true"/>\n'
                "</DialogAttr>\n"
                "</Attr>"
            )

        # 严格禁止 </ReportletName> 后出现空行，否则 FineReport 11.x StAX 解析器报错
        entries.append(
            f'<NameJavaScript name="{name}">\n'
            '<JavaScript class="com.fr.js.ReportletHyperlink">\n'
            '<JavaScript class="com.fr.js.ReportletHyperlink">\n'
            f"{params_xml}\n"
            f"<TargetFrame>\n{_cdata(target)}</TargetFrame>\n"
            f'<Features width="{w}" height="{h}"/>\n'
            f'<ReportletName showPI="{show_pi}">\n{_cdata(reportlet)}</ReportletName>{dialog_block}\n'
            "</JavaScript>\n"
            "</JavaScript>\n"
            "</NameJavaScript>"
        )
    return "<NameJavaScriptGroup>\n" + "\n".join(entries) + "\n</NameJavaScriptGroup>"


def _build_cell_widget_xml(widget_spec: dict[str, Any] | str | None) -> str:
    if not widget_spec:
        return ""
    if isinstance(widget_spec, str):
        wt = widget_spec.lower().strip()
        spec: dict[str, Any] = {"type": wt}
    else:
        spec = widget_spec
        wt = str(spec.get("type", "text")).lower().strip()
    cls_map = {
        "text": "com.fr.form.ui.TextEditor",
        "number": "com.fr.form.ui.NumberEditor",
        "date": "com.fr.form.ui.DateEditor",
        "combo": "com.fr.form.ui.ComboBox",
    }
    w_cls = cls_map.get(wt)
    if not w_cls:
        raise ValueError(f"不支持的单元格填报控件类型: {wt!r}（可选 text/number/date/combo）")
    extra = "<DateAttr/>\n" if wt == "date" else ""
    return (
        f'<Widget class="{w_cls}">\n'
        "<WidgetAttr description=\"\">\n<PrivilegeControl/>\n</WidgetAttr>\n"
        f"{extra}<widgetValue/>\n"
        "</Widget>"
    )


def _build_cell_xml(spec: dict[str, Any], reg: StyleRegistry) -> str:
    c, r, cs, rs = _parse_coord_or_range(spec)
    style_idx = int(spec["style_idx"]) if "style_idx" in spec else reg.register(spec.get("style"))

    attrs = [f'c="{c}"', f'r="{r}"']
    if cs > 1:
        attrs.append(f'cs="{cs}"')
    if rs > 1:
        attrs.append(f'rs="{rs}"')
    attrs.append(f's="{style_idx}"')

    parts = [f'<C {" ".join(attrs)}>']

    formula = spec.get("formula")
    ds_col = spec.get("ds_col")
    text = spec.get("text")

    if formula is not None:
        f_str = str(formula).strip()
        if not f_str.startswith("="):
            f_str = "=" + f_str
        parts.append('<O t="XMLable" class="com.fr.base.Formula">')
        parts.append(f"<Attributes>\n{_cdata(f_str)}</Attributes>")
        parts.append("</O>")
    elif ds_col is not None:
        if isinstance(ds_col, str):
            if "." not in ds_col:
                raise ValueError(f"ds_col 字符串格式须为 'ds_name.col_name': {ds_col!r}")
            ds_name, col_name = ds_col.split(".", 1)
        elif isinstance(ds_col, dict):
            ds_name = str(ds_col.get("ds", ds_col.get("dataset", ""))).strip()
            col_name = str(ds_col.get("col", ds_col.get("column", ""))).strip()
        else:
            raise ValueError(f"非法 ds_col 格式: {ds_col!r}")
        if not ds_name or not col_name:
            raise ValueError(f"ds_col 缺少数据集名或列名: {ds_col!r}")
        mode = str(spec.get("mode", "list")).lower().strip()
        safe_ds = xml_escape(ds_name, {'"': "&quot;"})
        safe_col = xml_escape(col_name, {'"': "&quot;"})
        parts.append('<O t="DSColumn">')
        parts.append(f'<Attributes dsName="{safe_ds}" columnName="{safe_col}"/>')
        parts.append("<Complex/>")
        if mode == "group":
            parts.append('<RG class="com.fr.report.cell.cellattr.core.group.FunctionGrouper"/>')
        elif mode == "summary":
            parts.append('<RG class="com.fr.report.cell.cellattr.core.group.SummaryGrouper">\n<FN>\n<![CDATA[com.fr.data.util.function.SumFunction]]></FN>\n</RG>')
        else:
            parts.append('<RG class="com.fr.report.cell.cellattr.core.group.FunctionGrouper">\n<Attr divideMode="1"/>\n</RG>')
        parts.append("<Parameters/>")
        parts.append("</O>")
    elif text is not None:
        parts.append(f"<O>\n{_cdata(str(text))}</O>")

    parts.append("<PrivilegeControl/>")
    hl_xml = _build_highlights_xml(spec.get("highlights"))
    if hl_xml:
        parts.append(hl_xml)
    link_xml = _build_hyperlinks_xml(spec.get("hyperlinks"))
    if link_xml:
        parts.append(link_xml)
    widget_xml = _build_cell_widget_xml(spec.get("widget"))
    if widget_xml:
        parts.append(widget_xml)

    exp_raw = str(spec.get("expand", "none")).lower().strip()
    exp_attrs: list[str] = []
    if exp_raw in ("vertical", "v", "0"):
        exp_attrs.append('dir="0"')
    elif exp_raw in ("horizontal", "h", "1"):
        exp_attrs.append('dir="1"')

    lp = spec.get("left_parent")
    if lp is not None:
        lp_s = str(lp).strip()
        if lp_s.lower() == "none":
            exp_attrs.append('leftParentDefault="false"')
        elif lp_s.lower() != "default" and lp_s:
            parse_a1(lp_s)
            exp_attrs.append('leftParentDefault="false"')
            exp_attrs.append(f'left="{lp_s.upper()}"')

    tp = spec.get("top_parent")
    if tp is not None:
        tp_s = str(tp).strip()
        if tp_s.lower() == "none":
            exp_attrs.append('upParentDefault="false"')
        elif tp_s.lower() != "default" and tp_s:
            parse_a1(tp_s)
            exp_attrs.append('upParentDefault="false"')
            exp_attrs.append(f'up="{tp_s.upper()}"')

    parts.append(f'<Expand {" ".join(exp_attrs)}/>' if exp_attrs else "<Expand/>")
    parts.append("</C>")
    return "\n".join(parts)


def _node_depth(node: Any) -> int:
    if isinstance(node, dict) and node.get("children"):
        return 1 + max(_node_depth(ch) for ch in node["children"])
    return 1


def _node_leaf_count(node: Any) -> int:
    if isinstance(node, dict) and node.get("children"):
        return sum(_node_leaf_count(ch) for ch in node["children"])
    return 1


def _expand_header_tree(
    header_tree: dict[str, Any],
    col_widths_map: dict[int, float],
) -> list[dict[str, Any]]:
    start_row = max(1, int(header_tree.get("start_row", 1))) - 1
    start_col = _col_letter_to_idx(str(header_tree.get("start_col", "A")))
    nodes = header_tree.get("nodes") or []
    if not nodes:
        return []
    max_depth = max(_node_depth(n) for n in nodes)
    base_style = dict(header_tree.get("default_style") or {})
    base_style.setdefault("bold", True)
    base_style.setdefault("align", "center")
    base_style.setdefault("bg", "#DEDEDE")
    base_style.setdefault("border", True)

    out_cells: list[dict[str, Any]] = []

    def _walk(node_list: list[Any], cur_col: int, depth_offset: int, parent_bg: Any) -> int:
        c = cur_col
        for item in node_list:
            if isinstance(item, str):
                node_obj: dict[str, Any] = {"title": item}
            elif isinstance(item, dict):
                node_obj = item
            else:
                raise ValueError(f"header_tree 节点必须为字符串或字典: {item!r}")

            title = str(node_obj.get("title", ""))
            children = node_obj.get("children") or []
            cs = _node_leaf_count(node_obj)
            bg = node_obj.get("bg", parent_bg)
            st = dict(base_style)
            if bg is not None:
                st["bg"] = bg
            if "fg" in node_obj:
                st["fg"] = node_obj["fg"]
            if "style" in node_obj and isinstance(node_obj["style"], dict):
                st.update(node_obj["style"])

            if children:
                out_cells.append(
                    {"c": c, "r": start_row + depth_offset, "cs": cs, "rs": 1, "text": title, "style": st}
                )
                _walk(children, c, depth_offset + 1, bg)
            else:
                rs = max_depth - depth_offset
                out_cells.append(
                    {"c": c, "r": start_row + depth_offset, "cs": 1, "rs": rs, "text": title, "style": st}
                )
                if "width" in node_obj and c not in col_widths_map:
                    col_widths_map[c] = float(node_obj["width"])
            c += cs
        return c

    _walk(nodes, start_col, 0, base_style.get("bg"))
    return out_cells


def _build_param_panel_xml(
    param_panel: dict[str, Any] | None,
    inferred_param_defaults: dict[str, str],
    settings: Settings,
) -> tuple[str, str]:
    """构建自动对齐的参数面板与模板级 <Parameter> 列表；返回 (ReportParameterAttr_xml, error_msg)。"""
    if not param_panel and not inferred_param_defaults:
        return "", ""

    panel = param_panel or {}
    rows = panel.get("rows")
    if rows is None:
        # 从推断参数自动生成 3 列一行的默认文本控件
        flat_widgets = [
            {"name": k, "label": k, "type": "text", "default": v}
            for k, v in inferred_param_defaults.items()
        ]
        rows = [flat_widgets[i : i + 3] for i in range(0, len(flat_widgets), 3)]

    if not rows:
        return "", ""

    submit_label = str(panel.get("submit_label", "查询"))
    delay_playing = "true" if panel.get("delay_playing", False) else "false"
    row_h = 26
    v_gap = 10
    top_pad = 12
    left_pad = 16
    lbl_w = 92
    col_gap = 20

    # 为每一列计算最大控件宽度以保证多行竖向严格对齐
    max_cols = max((len(r) for r in rows), default=0)
    col_widget_widths: list[int] = [150] * max_cols
    for row in rows:
        for ci, w in enumerate(row):
            wt = str(w.get("type", "text")).lower().strip()
            default_w = 180 if wt in ("combo_checkbox", "combo") else 148
            col_widget_widths[ci] = max(col_widget_widths[ci], int(w.get("width", default_w)))

    col_x_starts: list[int] = []
    cur_x = left_pad
    for ci in range(max_cols):
        col_x_starts.append(cur_x)
        cur_x += lbl_w + 4 + col_widget_widths[ci] + col_gap

    panel_height = max(60, top_pad * 2 + len(rows) * row_h + max(0, len(rows) - 1) * v_gap)
    submit_x = cur_x + 4
    submit_y = max(12, (panel_height - 30) // 2)
    design_width = max(960, submit_x + 110)

    bounds_widgets: list[str] = []
    mobile_widgets: list[str] = []
    tag_map: list[str] = []
    tpl_params: list[str] = []
    seen_param_names: set[str] = set()

    for ri, row in enumerate(rows):
        y = top_pad + ri * (row_h + v_gap)
        for ci, w in enumerate(row):
            name = str(w.get("name", "")).strip()
            if not name:
                raise ValueError(f"param_panel 第 {ri + 1} 行第 {ci + 1} 个控件缺少 name")
            wt = str(w.get("type", "text")).lower().strip()
            label = str(w.get("label", name)).strip()
            lbl_text = label if label.endswith((":", "：")) else f"{label}:"
            default_val = str(w.get("default", inferred_param_defaults.get(name, "")))
            wx = col_x_starts[ci]
            ww = col_widget_widths[ci]

            # Label
            safe_lname = xml_escape(f"L_{name}", {'"': "&quot;"})
            safe_wname = xml_escape(name, {'"': "&quot;"})
            safe_ltitle = xml_escape(lbl_text, {'"': "&quot;"})
            bounds_widgets.append(
                "<Widget class=\"com.fr.form.ui.container.WAbsoluteLayout$BoundsWidget\">\n"
                "<InnerWidget class=\"com.fr.form.ui.Label\">\n"
                f'<WidgetName name="{safe_lname}"/>\n'
                "<WidgetAttr description=\"\">\n<PrivilegeControl/>\n</WidgetAttr>\n"
                f"<widgetValue>\n<O>\n{_cdata(lbl_text)}</O>\n</widgetValue>\n"
                '<LabelAttr verticalcenter="true" textalign="4" autoline="true"/>\n'
                '<FRFont name="Microsoft YaHei UI" style="0" size="72"/>\n'
                '<border style="0"><color><FineColor color="-723724" hor="-1" ver="-1"/></color></border>\n'
                "</InnerWidget>\n"
                f'<BoundsAttr x="{wx}" y="{y}" width="{lbl_w}" height="{row_h}"/>\n'
                "</Widget>"
            )

            # JS listeners
            listeners_xml: list[str] = []
            js_snippets: list[str] = []
            clear_targets = w.get("clear_on_change") or []
            if isinstance(clear_targets, str):
                clear_targets = [clear_targets]
            if clear_targets:
                clear_lines = "\n".join(
                    f'var w_{idx} = _g().getParameterContainer().getWidgetByName("{t}");\nif (w_{idx}) {{ w_{idx}.setValue(""); }}'
                    for idx, t in enumerate(clear_targets)
                )
                js_snippets.append(f"// 事件类型：stopedit | 位置：{name}（cpt）\n{clear_lines}")

            validate_after = w.get("validate_after")
            if validate_after:
                js_snippets.append(
                    f"// 事件类型：stopedit | 位置：{name}（cpt）\n"
                    f'var s = _g().getParameterContainer().getWidgetByName("{validate_after}");\n'
                    "var e = this.getValue();\n"
                    "if (s && s.getValue() && e && e < s.getValue()) {\n"
                    '  FR.Msg.toast("结束日期不能早于起始日期");\n'
                    "  this.reset();\n"
                    "}"
                )

            if js_snippets:
                combined_js = "\n".join(js_snippets)
                gate = run_js_gate(combined_js, settings=settings)
                if not gate["passed"]:
                    raise ValueError(f"参数控件 {name} 自动生成 JS 门禁失败: {gate}")
                listeners_xml.append(
                    '<Listener event="stopedit">\n'
                    '<JavaScript class="com.fr.js.JavaScriptImpl">\n'
                    "<Parameters/>\n"
                    f"<Content>\n{_cdata(combined_js)}</Content>\n"
                    "</JavaScript>\n"
                    "</Listener>"
                )

            # Dictionary (for combo / combo_checkbox)
            dict_xml = ""
            if wt in ("combo", "combo_checkbox"):
                ds_dict = str(w.get("dataset", "")).strip()
                key_col = xml_escape(str(w.get("key_col", w.get("key", ""))).strip(), {'"': "&quot;"})
                val_col = xml_escape(str(w.get("value_col", w.get("value", key_col))).strip(), {'"': "&quot;"})
                if ds_dict and key_col:
                    dict_xml = (
                        '<Dictionary class="com.fr.data.impl.TableDataDictionary">\n'
                        f'<FormulaDictAttr kiName="{key_col}" viName="{val_col}"/>\n'
                        "<TableDataDictAttr>\n"
                        '<TableData class="com.fr.data.impl.NameTableData">\n'
                        f"<Name>\n{_cdata(ds_dict)}</Name>\n"
                        "</TableData>\n"
                        "</TableDataDictAttr>\n"
                        "</Dictionary>"
                    )

            if wt == "date":
                w_cls = "com.fr.form.ui.DateEditor"
                ms = _date_str_to_ms(default_val) if default_val else ""
                val_xml = f'<widgetValue>\n<O t="Date">\n{_cdata(ms)}</O>\n</widgetValue>' if ms else f"<widgetValue>\n<O>\n{_cdata('')}</O>\n</widgetValue>"
                tpl_o = f'<O t="Date">\n{_cdata(ms)}</O>' if ms else f"<O>\n{_cdata('')}</O>"
                extra = "<DateAttr/>"
            elif wt == "combo_checkbox":
                w_cls = "com.fr.form.ui.ComboCheckBox"
                val_xml = f"<widgetValue>\n<O>\n{_cdata(default_val)}</O>\n</widgetValue>"
                tpl_o = f"<O>\n{_cdata(default_val)}</O>"
                extra = '<RAAttr isArray="false"/>'
            elif wt == "combo":
                w_cls = "com.fr.form.ui.ComboBox"
                val_xml = f"<widgetValue>\n<O>\n{_cdata(default_val)}</O>\n</widgetValue>"
                tpl_o = f"<O>\n{_cdata(default_val)}</O>"
                extra = ""
            elif wt == "text":
                w_cls = "com.fr.form.ui.TextEditor"
                val_xml = f"<widgetValue>\n<O>\n{_cdata(default_val)}</O>\n</widgetValue>"
                tpl_o = f"<O>\n{_cdata(default_val)}</O>"
                extra = ""
            else:
                raise ValueError(f"不支持的参数控件类型: {wt!r}（可选 text/date/combo/combo_checkbox）")

            inner_parts = [f'<InnerWidget class="{w_cls}">']
            inner_parts.extend(listeners_xml)
            inner_parts.append(f'<WidgetName name="{safe_wname}"/>')
            inner_parts.append(f'<LabelName name="{safe_ltitle}"/>')
            inner_parts.append('<WidgetAttr description="">\n<PrivilegeControl/>\n</WidgetAttr>')
            if wt == "date":
                inner_parts.append(extra)
                if dict_xml:
                    inner_parts.append(dict_xml)
                inner_parts.append(val_xml)
            else:
                if dict_xml:
                    inner_parts.append(dict_xml)
                inner_parts.append(val_xml)
                if extra:
                    inner_parts.append(extra)
            inner_parts.append("</InnerWidget>")

            bounds_widgets.append(
                "<Widget class=\"com.fr.form.ui.container.WAbsoluteLayout$BoundsWidget\">\n"
                + "\n".join(inner_parts)
                + f'\n<BoundsAttr x="{wx + lbl_w + 4}" y="{y}" width="{ww}" height="{row_h}"/>\n'
                "</Widget>"
            )
            mobile_widgets.append(f'<Widget widgetName="{safe_wname}"/>')
            tag_map.append(f'<NameTag name="{safe_wname}" tag="{safe_ltitle}"/>')
            if name not in seen_param_names:
                seen_param_names.add(name)
                tpl_params.append(f'<Parameter>\n<Attributes name="{safe_wname}"/>\n{tpl_o}\n</Parameter>')

    # 补齐数据集里声明了但未出现在 param_panel 的默认参数
    for k, v in inferred_param_defaults.items():
        if k not in seen_param_names:
            sk = xml_escape(k, {'"': "&quot;"})
            tpl_params.append(f'<Parameter>\n<Attributes name="{sk}"/>\n<O>\n{_cdata(v)}</O>\n</Parameter>')

    submit_widget = (
        '<Widget class="com.fr.form.ui.container.WAbsoluteLayout$BoundsWidget">\n'
        '<InnerWidget class="com.fr.form.parameter.FormSubmitButton">\n'
        '<WidgetName name="formSubmit0"/>\n'
        '<WidgetAttr description="">\n<PrivilegeControl/>\n</WidgetAttr>\n'
        f"<Text>\n{_cdata(submit_label)}</Text>\n"
        f"<Hotkeys>\n{_cdata('enter')}</Hotkeys>\n"
        "</InnerWidget>\n"
        f'<BoundsAttr x="{submit_x}" y="{submit_y}" width="92" height="30"/>\n'
        "</Widget>"
    )
    mobile_widgets.append('<Widget widgetName="formSubmit0"/>')

    rpa_xml = (
        "\n<ReportParameterAttr>\n"
        f'<Attributes showWindow="true" delayPlaying="{delay_playing}" windowPosition="1" align="0" useParamsTemplate="true" currentIndex="0"/>\n'
        f"<PWTitle>\n{_cdata('参数')}</PWTitle>\n"
        '<ParameterUI class="com.fr.form.main.parameter.FormParameterUI">\n'
        "<Parameters/>\n"
        '<Layout class="com.fr.form.ui.container.WParameterLayout">\n'
        '<WidgetName name="para"/>\n'
        '<WidgetAttr description="">\n<PrivilegeControl/>\n</WidgetAttr>\n'
        '<Margin top="0" left="0" bottom="0" right="0"/>\n'
        '<Border><border style="0" borderRadius="0" type="0" borderStyle="0"><color><FineColor color="-723724" hor="-1" ver="-1"/></color></border></Border>\n'
        '<Background name="ColorBackground"><color><FineColor color="-526086" hor="-1" ver="-1"/></color></Background>\n'
        '<LCAttr vgap="0" hgap="0" compInterval="0"/>\n'
        + "\n".join(bounds_widgets)
        + "\n"
        + submit_widget
        + "\n<ShowBookmarks showBookmarks=\"false\"/>\n"
        "<Sorted sorted=\"false\"/>\n"
        "<MobileWidgetList>\n"
        + "\n".join(mobile_widgets)
        + "\n</MobileWidgetList>\n"
        "<FrozenWidgets/>\n"
        "<Display display=\"true\"/>\n"
        "<DelayDisplayContent delay=\"false\"/>\n"
        "<UseParamsTemplate use=\"true\"/>\n"
        "<Position position=\"0\"/>\n"
        f'<Design_Width design_width="{design_width}"/>\n'
        "<WidgetNameTagMap>\n"
        + "\n".join(tag_map)
        + "\n</WidgetNameTagMap>\n"
        "</Layout>\n"
        f'<DesignAttr width="{design_width}" height="{panel_height}"/>\n'
        "</ParameterUI>\n"
        + "\n".join(tpl_params)
        + "\n</ReportParameterAttr>"
    )
    return rpa_xml, ""


def _parse_range_pair(span_str: str, is_col: bool = False) -> tuple[int, int]:
    s = span_str.strip()
    if ":" in s:
        a, b = s.split(":", 1)
    else:
        a, b = s, s
    if is_col:
        return _col_letter_to_idx(a), _col_letter_to_idx(b)
    return max(0, int(a) - 1), max(0, int(b) - 1)


def build_cpt_from_spec(
    dst: Path,
    spec: dict[str, Any],
    *,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """根据通用语义 Spec（datasets + header_tree + cells + param_panel + page）生成 FineReport 11.x .cpt。"""
    if dst.exists():
        raise FileExistsError(f"目标文件已存在，严禁覆盖旧版: {dst}")

    cfg = settings or Settings.load()
    datasets_spec = spec.get("datasets") or []
    if not datasets_spec:
        raise ValueError("spec.datasets 不能为空，至少定义一个数据集")

    # 1. SQL 门禁预检 + 构建 <TableDataMap>
    td_blocks: list[str] = []
    inferred_param_defaults: dict[str, str] = {}
    for ds in datasets_spec:
        ds_name = str(ds.get("name", "")).strip()
        sql = str(ds.get("sql", "")).strip()
        db_name = str(ds.get("database_name", "FRDemo")).strip()
        if not ds_name or not sql:
            raise ValueError(f"数据集缺少 name 或 sql: {ds!r}")

        raw_params = ds.get("params")
        if raw_params is None:
            param_names = [p for p in _extract_sql_params(sql) if not p.startswith("fine_")]
            param_objs = [{"name": p, "default": ""} for p in param_names]
        else:
            param_objs = [
                {"name": str(p["name"]).strip(), "default": str(p.get("default", ""))}
                for p in raw_params
                if str(p.get("name", "")).strip()
            ]
            param_names = [p["name"] for p in param_objs]

        gate = run_sql_gate(
            sql,
            params=param_names or None,
            mode="dataset",
            allow_placeholders=bool(ds.get("allow_placeholders", False)),
            settings=cfg,
        )
        if not gate["passed"]:
            return {
                "ok": False,
                "blocked_by_gate": True,
                "dataset": ds_name,
                "gate": {
                    "passed": False,
                    "fail_count": gate["fail_count"],
                    "issues": [c for c in gate["checks"] if c["level"] in ("FAIL", "WARN")],
                },
                "next_action": f"修复数据集 {ds_name} 的 SQL FAIL 项后重新调用 fr_build_cpt",
            }

        for p in param_objs:
            inferred_param_defaults.setdefault(p["name"], p["default"])

        if param_objs:
            p_xml = "<Parameters>\n" + "\n".join(
                f'<Parameter>\n<Attributes name="{xml_escape(p["name"], {"\"": "&quot;"})}"/>\n<O>\n{_cdata(p["default"])}</O>\n</Parameter>'
                for p in param_objs
            ) + "\n</Parameters>"
        else:
            p_xml = "<Parameters/>"

        safe_ds = xml_escape(ds_name, {'"': "&quot;"})
        td_blocks.append(
            f'<TableData name="{safe_ds}" class="com.fr.data.impl.DBTableData">\n'
            '<Desensitizations desensitizeOpen="false"/>\n'
            f"{p_xml}\n"
            '<Attributes maxMemRowCount="-1"/>\n'
            '<Connection class="com.fr.data.impl.NameDatabaseConnection">\n'
            f"<DatabaseName>\n{_cdata(db_name)}</DatabaseName>\n"
            "</Connection>\n"
            f"<Query>\n{_cdata(sql)}</Query>\n"
            f"<PageQuery>\n{_cdata('')}</PageQuery>\n"
            "</TableData>"
        )

    # 2. 收集列宽 & 展开 header_tree + cells
    col_widths_map: dict[int, float] = {}
    cw_spec = spec.get("col_widths")
    if isinstance(cw_spec, dict):
        for k, v in cw_spec.items():
            col_widths_map[_col_letter_to_idx(str(k))] = float(v)
    elif isinstance(cw_spec, list):
        for idx, v in enumerate(cw_spec):
            col_widths_map[idx] = float(v)

    all_cell_specs: list[dict[str, Any]] = []
    header_tree = spec.get("header_tree")
    if header_tree:
        all_cell_specs.extend(_expand_header_tree(header_tree, col_widths_map))
    for c_spec in spec.get("cells") or []:
        all_cell_specs.append(c_spec)

    if not all_cell_specs:
        raise ValueError("spec 至少需提供 header_tree 或 cells")

    reg = StyleRegistry()
    cell_xmls = [_build_cell_xml(cs_item, reg) for cs_item in all_cell_specs]

    # 计算总行列范围
    max_col = max([0] + list(col_widths_map.keys()))
    max_row = 0
    for cs_item in all_cell_specs:
        c0, r0, cs, rs = _parse_coord_or_range(cs_item)
        max_col = max(max_col, c0 + cs - 1)
        max_row = max(max_row, r0 + rs - 1)

    col_w_list = [
        (0 if col_widths_map.get(i) == 0 else (int(round(col_widths_map[i] * EMU_PER_CHAR)) if i in col_widths_map else DEFAULT_COL_WIDTH_EMU))
        for i in range(max_col + 1)
    ]
    col_widths_str = ",".join(str(w) for w in col_w_list)

    rh_spec = spec.get("row_heights") or {}
    row_h_map: dict[int, int] = {}
    if isinstance(rh_spec, dict):
        for k, v in rh_spec.items():
            row_h_map[max(0, int(k) - 1)] = int(round(float(v) * EMU_PER_PT))
    elif isinstance(rh_spec, list):
        for idx, v in enumerate(rh_spec):
            row_h_map[idx] = int(round(float(v) * EMU_PER_PT))
    row_heights_str = ",".join(str(row_h_map.get(r, DEFAULT_ROW_HEIGHT_EMU)) for r in range(max_row + 1))

    # 3. 页面布局（冻结、重复表头、自适应纸张）
    page = spec.get("page") or {}
    freeze = str(page.get("freeze", "")).strip()
    repeat_rows = str(page.get("repeat_rows", "")).strip()
    repeat_cols = str(page.get("repeat_cols", "")).strip()

    hr_xml = "<HR/>"
    hc_xml = "<HC/>"
    upfcr_row = "false"
    upfcr_col = "false"

    if freeze:
        fc, fr = parse_a1(freeze)
        freeze = to_a1(fc, fr)
        if fr > 0 and not repeat_rows:
            hr_xml = f'<HR F="0" T="{fr - 1}"/>'
        if fc > 0 and not repeat_cols:
            hc_xml = f'<HC F="0" T="{fc - 1}"/>'
        upfcr_row = "true" if fr > 0 else "false"
        upfcr_col = "true" if fc > 0 else "false"

    if repeat_rows:
        r1, r2 = _parse_range_pair(repeat_rows, is_col=False)
        hr_xml = f'<HR F="{r1}" T="{r2}"/>'
    if repeat_cols:
        c1, c2 = _parse_range_pair(repeat_cols, is_col=True)
        hc_xml = f'<HC F="{c1}" T="{c2}"/>'

    freeze_tag = f'<FrozenColumnRow columnrow="{freeze}"/>\n' if freeze else ""
    total_col_emu = sum(w for w in col_w_list if w > 0)
    auto_fit = page.get("auto_fit_paper", True)
    paper_w = int(page.get("paper_width_emu", 0))
    if auto_fit or paper_w == 0:
        paper_w = max(paper_w, max(28560000, total_col_emu + 2000000))
    paper_h = int(page.get("paper_height_emu", 42768000))

    # 4. 参数面板
    param_attr_xml, _ = _build_param_panel_xml(spec.get("param_panel"), inferred_param_defaults, cfg)

    tpl_id = str(uuid.uuid4())
    fork_id = str(uuid.uuid4())
    sheet_name = xml_escape(str(spec.get("sheet_name", "sheet1")), {'"': "&quot;"})

    xml_text = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<WorkBook xmlVersion="20211223" releaseVersion="11.5.0">\n'
        "<TableDataMap>\n"
        + "\n".join(td_blocks)
        + "\n</TableDataMap>\n"
        "<ElementCaseMobileAttr>\n"
        '<ElementCaseMobileAttrProvider horizontal="1" vertical="1" zoom="true" refresh="false" isUseHTML="false" isMobileCanvasSize="false" appearRefresh="false" allowFullScreen="false" allowDoubleClickOrZoom="true" functionalWhenUnactivated="false"/>\n'
        "</ElementCaseMobileAttr>\n"
        f'<Report class="com.fr.report.worksheet.WorkSheet" name="{sheet_name}">\n'
        "<ReportPageAttr>\n"
        f"{hr_xml}\n<FR/>\n{hc_xml}\n<FC/>\n"
        f'<UPFCR COLUMN="{upfcr_col}" ROW="{upfcr_row}"/>\n'
        "</ReportPageAttr>\n"
        "<ColumnPrivilegeControl/>\n<RowPrivilegeControl/>\n"
        f"<RowHeight defaultValue=\"{DEFAULT_ROW_HEIGHT_EMU}\">\n{_cdata(row_heights_str)}</RowHeight>\n"
        f"<ColumnWidth defaultValue=\"{DEFAULT_COL_WIDTH_EMU}\">\n{_cdata(col_widths_str)}</ColumnWidth>\n"
        "<CellElementList>\n"
        + "\n".join(cell_xmls)
        + "\n</CellElementList>\n"
        "<ReportAttrSet>\n"
        '<ReportSettings headerHeight="0" footerHeight="0">\n'
        f"{freeze_tag}"
        "<PaperSetting>\n"
        f'<PaperSize width="{paper_w}" height="{paper_h}"/>\n'
        '<Margin top="360000" left="360000" bottom="360000" right="360000"/>\n'
        "</PaperSetting>\n"
        '<Background name="ColorBackground"><color><FineColor color="-1" hor="-1" ver="-1"/></color></Background>\n'
        "</ReportSettings>\n"
        '<Header reportPageType="0"><Background name="NullBackground"/><LeftList/><CenterList/><RightList/></Header>\n'
        '<Footer reportPageType="0"><Background name="NullBackground"/><LeftList/><CenterList/><RightList/></Footer>\n'
        "</ReportAttrSet>\n"
        "<PrivilegeControl/>\n"
        "</Report>"
        + param_attr_xml
        + "\n<StyleList>\n"
        + "\n".join(reg.styles)
        + "\n</StyleList>\n"
        "<DesensitizationList/>\n"
        '<DesignerVersion DesignerVersion="LAA"/>\n'
        '<PreviewType PreviewType="0"/>\n'
        '<TemplateThemeAttrMark class="com.fr.base.iofile.attr.TemplateThemeAttrMark">\n'
        '<TemplateThemeAttrMark name="经典浅灰" dark="false"/>\n'
        "</TemplateThemeAttrMark>\n"
        f'<ForkIdAttrMark class="com.fr.base.iofile.attr.ForkIdAttrMark"><ForkIdAttrMark forkId="{fork_id}"/></ForkIdAttrMark>\n'
        f'<TemplateIdAttMark class="com.fr.base.iofile.attr.TemplateIdAttrMark"><TemplateIdAttMark TemplateId="{tpl_id}"/></TemplateIdAttMark>\n'
        "</WorkBook>\n"
    )

    root_parsed = ET.fromstring(xml_text)
    semantics = check_xml_semantics(xml_text, root_parsed, reportlets_dir=cfg.reportlets_dir)
    if not semantics["passed"]:
        return {
            "ok": False,
            "blocked_by_semantics": True,
            "semantics": semantics,
            "next_action": "请根据 semantics.issues 修复坐标重叠或无效父格后重试",
        }

    hygiene = _write_lf_utf8(dst, xml_text)
    return {
        "ok": True,
        "bytes_written": dst.stat().st_size,
        "datasets": [d["name"] for d in datasets_spec],
        "cell_count": len(cell_xmls),
        "style_count": len(reg.styles),
        "grid_bounds": {"rows": max_row + 1, "cols": max_col + 1},
        "hygiene": hygiene,
        "semantics": semantics,
        "next_action": "建议运行 fr_preview_check(format='csv') 校验实时计算与零异常单元格",
    }


def _extract_style_summary(st_el: ET.Element) -> dict[str, Any]:
    info: dict[str, Any] = {}
    fmt_el = st_el.find("Format")
    if fmt_el is not None and fmt_el.text:
        info["format"] = fmt_el.text.strip()
    font_el = st_el.find("FRFont")
    if font_el is not None and font_el.attrib.get("style") == "1":
        info["bold"] = True
    return info


def inspect_grid(
    path: Path,
    *,
    row_start: int = 1,
    row_end: int = 40,
    col_start: str = "A",
    col_end: str = "Z",
) -> dict[str, Any]:
    """将现有 .cpt 的网格、公式、字段绑定、父子格与页面设置解析为紧凑 JSON。"""
    text = path.read_bytes().decode("utf-8-sig")
    root = ET.fromstring(text)

    c_start = _col_letter_to_idx(col_start)
    c_end = _col_letter_to_idx(col_end)
    r_start = max(0, row_start - 1)
    r_end = max(r_start, row_end - 1)

    style_map: dict[str, dict[str, Any]] = {}
    for idx, st_el in enumerate(root.findall("./StyleList/Style")):
        style_map[str(idx)] = _extract_style_summary(st_el)

    rpt = root.find("./Report")
    if rpt is None:
        return {"file": path.name, "error": "模板不是普通 .cpt 网格报表（未找到 <Report> 节点）"}

    cw_el = rpt.find("ColumnWidth")
    widths = [int(x.strip()) for x in (cw_el.text or "").split(",") if x.strip()] if cw_el is not None else []
    rh_el = rpt.find("RowHeight")
    heights = [int(x.strip()) for x in (rh_el.text or "").split(",") if x.strip()] if rh_el is not None else []

    ps_el = rpt.find("./ReportAttrSet/ReportSettings/PaperSetting/PaperSize")
    fcr_el = rpt.find("./ReportAttrSet/ReportSettings/FrozenColumnRow")
    hr_el = rpt.find("./ReportPageAttr/HR")
    hc_el = rpt.find("./ReportPageAttr/HC")

    cel = rpt.find("CellElementList")
    max_c, max_r = 0, 0
    cells_out: list[dict[str, Any]] = []
    if cel is not None:
        for c_el in cel.findall("C"):
            c0 = int(c_el.attrib.get("c", "0"))
            r0 = int(c_el.attrib.get("r", "0"))
            cs = int(c_el.attrib.get("cs", "1"))
            rs = int(c_el.attrib.get("rs", "1"))
            max_c = max(max_c, c0 + cs - 1)
            max_r = max(max_r, r0 + rs - 1)
            if not (c_start <= c0 <= c_end and r_start <= r0 <= r_end):
                continue

            coord = to_a1(c0, r0)
            entry: dict[str, Any] = {"coord": coord}
            if cs > 1 or rs > 1:
                entry["span"] = f"{cs}x{rs}"

            o_el = c_el.find("O")
            if o_el is None:
                entry["kind"] = "empty"
            elif o_el.attrib.get("class") == "com.fr.base.Formula":
                attr_el = o_el.find("Attributes")
                entry["kind"] = "formula"
                entry["value"] = (attr_el.text or "").strip() if attr_el is not None else ""
            elif o_el.attrib.get("t") == "DSColumn":
                attr_el = o_el.find("Attributes")
                ds_nm = attr_el.attrib.get("dsName", "") if attr_el is not None else ""
                col_nm = attr_el.attrib.get("columnName", "") if attr_el is not None else ""
                rg_el = o_el.find("RG")
                rg_cls = rg_el.attrib.get("class", "") if rg_el is not None else ""
                if "SummaryGrouper" in rg_cls:
                    mode = "summary"
                elif rg_el is not None and rg_el.find("Attr") is not None and rg_el.find("Attr").attrib.get("divideMode") == "1":
                    mode = "list"
                else:
                    mode = "group"
                entry["kind"] = "ds_col"
                entry["value"] = f"{ds_nm}.{col_nm}"
                entry["mode"] = mode
            else:
                entry["kind"] = "text"
                entry["value"] = (o_el.text or "").strip()

            exp_el = c_el.find("Expand")
            if exp_el is not None:
                d = exp_el.attrib.get("dir", "")
                if d == "0":
                    entry["expand"] = "vertical"
                elif d == "1":
                    entry["expand"] = "horizontal"
                if exp_el.attrib.get("left"):
                    entry["left_parent"] = exp_el.attrib["left"]
                elif exp_el.attrib.get("leftParentDefault") == "false":
                    entry["left_parent"] = "none"
                if exp_el.attrib.get("up"):
                    entry["top_parent"] = exp_el.attrib["up"]
                elif exp_el.attrib.get("upParentDefault") == "false":
                    entry["top_parent"] = "none"

            s_id = c_el.attrib.get("s")
            if s_id and s_id in style_map and style_map[s_id]:
                entry["style"] = style_map[s_id]

            if c_el.find("HighlightList") is not None:
                entry["has_highlight"] = True
            links = [n.attrib.get("name", "") for n in c_el.findall("./NameJavaScriptGroup/NameJavaScript")]
            if links:
                entry["hyperlinks"] = links

            cells_out.append(entry)

    return {
        "file": path.name,
        "bounds": {"total_rows": max_r + 1, "total_cols": max_c + 1, "window": f"{col_start.upper()}{row_start}:{col_end.upper()}{row_end}"},
        "layout": {
            "freeze": fcr_el.attrib.get("columnrow", "") if fcr_el is not None else "",
            "repeat_rows": f"{int(hr_el.attrib['F']) + 1}:{int(hr_el.attrib['T']) + 1}" if hr_el is not None and "F" in hr_el.attrib else "",
            "repeat_cols": f"{to_a1(int(hc_el.attrib['F']), 0)[:-1]}:{to_a1(int(hc_el.attrib['T']), 0)[:-1]}" if hc_el is not None and "F" in hc_el.attrib else "",
            "paper_width_emu": int(ps_el.attrib.get("width", "0")) if ps_el is not None else 0,
            "total_col_width_emu": sum(w for w in widths if w > 0),
            "row_height_count": len(heights),
        },
        "cells": cells_out,
    }


def _find_cell_span(cel_body: str, c: int, r: int) -> tuple[int, int] | None:
    pat = re.compile(rf'<C\b[^>]*\bc="{c}"[^>]*\br="{r}"[^>]*>.*?</C>', re.S)
    m = pat.search(cel_body)
    if not m:
        return None
    return m.start(), m.end()


def edit_cpt_grid(
    src: Path,
    dst: Path,
    operations: list[dict[str, Any]],
    *,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """对现有 .cpt 模板执行增量网格操作（set_cell / insert_column / attach_highlight / attach_hyperlink / set_page_layout），强制写入新文件。"""
    if src.resolve() == dst.resolve():
        raise ValueError("output_viewlet 不能与源模板相同，严禁覆盖原版文件")
    if dst.exists():
        raise FileExistsError(f"目标文件已存在，严禁覆盖旧版: {dst}")
    if not operations:
        raise ValueError("operations 不能为空")

    cfg = settings or Settings.load()
    text = src.read_bytes().decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")

    # 读取现有 StyleList 以便追加新样式时保持已有下标不变
    sl_re = re.compile(r"(<StyleList>)(.*?)(</StyleList>)", re.S)
    sl_m = sl_re.search(text)
    if not sl_m:
        raise ValueError("模板缺少 <StyleList> 节点")
    existing_styles = re.findall(r"<Style\b.*?</Style>", sl_m.group(2), re.S)
    reg = StyleRegistry(existing_styles)

    applied: list[str] = []

    for op in operations:
        kind = str(op.get("op", "")).strip().lower()
        cel_re = re.compile(r"(<CellElementList>)(.*?)(</CellElementList>)", re.S)
        cel_m = cel_re.search(text)
        if not cel_m:
            raise ValueError("模板缺少 <CellElementList> 节点")
        cel_body = cel_m.group(2)

        if kind == "set_cell":
            c0, r0, _, _ = _parse_coord_or_range(op)
            new_c_xml = _build_cell_xml(op, reg)
            span = _find_cell_span(cel_body, c0, r0)
            if span is not None:
                new_cel_body = cel_body[: span[0]] + new_c_xml + cel_body[span[1] :]
            else:
                new_cel_body = cel_body.rstrip() + "\n" + new_c_xml + "\n"
            text = text[: cel_m.start(2)] + new_cel_body + text[cel_m.end(2) :]
            applied.append(f"set_cell:{to_a1(c0, r0)}")

        elif kind == "attach_highlight":
            coords = op.get("coords") or ([op["coord"]] if "coord" in op else [])
            if not coords:
                raise ValueError("attach_highlight 需要 coord 或 coords")
            hl_xml = _build_highlights_xml(op.get("highlights") or [op])
            for coord in coords:
                c0, r0 = parse_a1(str(coord))
                span = _find_cell_span(cel_body, c0, r0)
                if span is None:
                    raise ValueError(f"attach_highlight 目标单元格不存在: {coord}")
                cell_xml = cel_body[span[0] : span[1]]
                if "<HighlightList>" in cell_xml:
                    inner_hl = "\n".join(re.findall(r"<Highlight\b.*?</Highlight>", hl_xml, re.S))
                    cell_xml = cell_xml.replace("</HighlightList>", inner_hl + "\n</HighlightList>", 1)
                else:
                    exp_pos = cell_xml.find("<Expand")
                    if exp_pos == -1:
                        raise ValueError(f"单元格 {coord} 缺少 <Expand> 锚点")
                    cell_xml = cell_xml[:exp_pos] + hl_xml + "\n" + cell_xml[exp_pos:]
                cel_body = cel_body[: span[0]] + cell_xml + cel_body[span[1] :]
            text = text[: cel_m.start(2)] + cel_body + text[cel_m.end(2) :]
            applied.append(f"attach_highlight:{','.join(str(x) for x in coords)}")

        elif kind == "attach_hyperlink":
            coords = op.get("coords") or ([op["coord"]] if "coord" in op else [])
            if not coords:
                raise ValueError("attach_hyperlink 需要 coord 或 coords")
            links = op.get("hyperlinks") or ([op] if "reportlet" in op else [])
            link_xml = _build_hyperlinks_xml(links)
            replace_existing = bool(op.get("replace", True))
            for coord in coords:
                c0, r0 = parse_a1(str(coord))
                span = _find_cell_span(cel_body, c0, r0)
                if span is None:
                    raise ValueError(f"attach_hyperlink 目标单元格不存在: {coord}")
                cell_xml = cel_body[span[0] : span[1]]
                if "<NameJavaScriptGroup>" in cell_xml:
                    if replace_existing:
                        cell_xml = re.sub(r"<NameJavaScriptGroup>.*?</NameJavaScriptGroup>", link_xml, cell_xml, count=1, flags=re.S)
                    else:
                        inner = "\n".join(re.findall(r"<NameJavaScript\b.*?</NameJavaScript>", link_xml, re.S))
                        cell_xml = cell_xml.replace("</NameJavaScriptGroup>", inner + "\n</NameJavaScriptGroup>", 1)
                else:
                    anchor_idx = cell_xml.find("<Widget")
                    if anchor_idx == -1:
                        anchor_idx = cell_xml.find("<Expand")
                    if anchor_idx == -1:
                        raise ValueError(f"单元格 {coord} 缺少插入锚点")
                    cell_xml = cell_xml[:anchor_idx] + link_xml + "\n" + cell_xml[anchor_idx:]
                cel_body = cel_body[: span[0]] + cell_xml + cel_body[span[1] :]
            text = text[: cel_m.start(2)] + cel_body + text[cel_m.end(2) :]
            applied.append(f"attach_hyperlink:{','.join(str(x) for x in coords)}")

        elif kind == "insert_column":
            # 确定目标列索引
            root_cur = ET.fromstring(text)
            all_cells = root_cur.findall("./Report/CellElementList/C")
            max_occ = max(
                (int(c.attrib.get("c", "0")) + max(1, int(c.attrib.get("cs", "1"))) - 1 for c in all_cells),
                default=-1,
            )
            at_raw = str(op.get("at_col", "end")).strip()
            if at_raw.lower() == "end":
                target_col = max_occ + 1
            else:
                target_col = _col_letter_to_idx(at_raw)

            # 若在中间插入，将 >= target_col 的单元格、合并跨度与公式右移 1 列
            if target_col <= max_occ:
                c_tag_re = re.compile(r"<C\b([^>]*)>(.*?)</C>", re.S)

                def _shift_c_tag(m: re.Match[str]) -> str:
                    attr_str, inner = m.group(1), m.group(2)
                    c_m = re.search(r'\bc="(\d+)"', attr_str)
                    cs_m = re.search(r'\bcs="(\d+)"', attr_str)
                    c_val = int(c_m.group(1)) if c_m else 0
                    cs_val = int(cs_m.group(1)) if cs_m else 1
                    if c_val >= target_col:
                        attr_str = re.sub(r'\bc="\d+"', f'c="{c_val + 1}"', attr_str, count=1)
                    elif c_val + cs_val - 1 >= target_col:
                        if cs_m:
                            attr_str = re.sub(r'\bcs="\d+"', f'cs="{cs_val + 1}"', attr_str, count=1)
                    # 平移公式与 Expand left/up
                    inner = re.sub(
                        r'(<O\b[^>]*class="com\.fr\.base\.Formula"[^>]*>\s*<Attributes>\s*<!\[CDATA\[)(.*?)(\]\]>\s*</Attributes>\s*</O>)',
                        lambda fm: fm.group(1) + _shift_formula_cols(fm.group(2), target_col, 1) + fm.group(3),
                        inner,
                        flags=re.S,
                    )
                    inner = re.sub(
                        r'(\b(?:left|up)=")([A-Za-z]{1,3}\d+)(")',
                        lambda pm: pm.group(1) + _shift_a1_ref(pm.group(2), target_col, 1) + pm.group(3),
                        inner,
                    )
                    return f"<C{attr_str}>{inner}</C>"

                cel_body = c_tag_re.sub(_shift_c_tag, cel_body)

            # 写入可选的 header / detail / total 单元格
            new_cells_xml: list[str] = []
            for section in ("header", "detail", "total"):
                sec_spec = op.get(section)
                if not sec_spec:
                    continue
                item = dict(sec_spec)
                if "coord" not in item and "c" not in item:
                    if "row" not in item:
                        raise ValueError(f"insert_column.{section} 需要 row（1-based）或 coord")
                    item["c"] = target_col
                    item["r"] = int(item["row"]) - 1
                new_cells_xml.append(_build_cell_xml(item, reg))

            if new_cells_xml:
                cel_body = cel_body.rstrip() + "\n" + "\n".join(new_cells_xml) + "\n"
            text = text[: cel_m.start(2)] + cel_body + text[cel_m.end(2) :]

            # 更新 ColumnWidth 与自适应纸张宽度
            cw_re = re.compile(r"(<ColumnWidth\b[^>]*>\s*)(?:<!\[CDATA\[(.*?)\]\]>|(.*?))(\s*</ColumnWidth>)", re.S)
            cw_m = cw_re.search(text)
            col_w_chars = float(op.get("width", 11.0))
            col_w_emu = 0 if col_w_chars == 0 else int(round(col_w_chars * EMU_PER_CHAR))
            if cw_m:
                raw_cw = (cw_m.group(2) if cw_m.group(2) is not None else cw_m.group(3) or "").strip()
                w_list = [int(x.strip()) for x in raw_cw.split(",") if x.strip()]
                while len(w_list) < max(target_col, max_occ + 1):
                    w_list.append(DEFAULT_COL_WIDTH_EMU)
                if target_col <= max_occ:
                    w_list.insert(target_col, col_w_emu)
                else:
                    while len(w_list) <= target_col:
                        w_list.append(DEFAULT_COL_WIDTH_EMU)
                    w_list[target_col] = col_w_emu
                new_cw_str = ",".join(str(x) for x in w_list)
                text = text[: cw_m.start()] + f"{cw_m.group(1)}{_cdata(new_cw_str)}{cw_m.group(4)}" + text[cw_m.end() :]
                text = _auto_fit_paper_width(text, sum(x for x in w_list if x > 0))
            applied.append(f"insert_column:{to_a1(target_col, 0)[:-1]}")

        elif kind == "set_page_layout":
            text = _apply_page_layout(text, op)
            applied.append("set_page_layout")
        else:
            raise ValueError(f"不支持的 edit_cpt_grid 操作类型: {kind!r}")

    # 回写更新后的 <StyleList>
    sl_m2 = sl_re.search(text)
    if sl_m2:
        new_sl = "\n" + "\n".join(reg.styles) + "\n"
        text = text[: sl_m2.start(2)] + new_sl + text[sl_m2.end(2) :]

    root_final = ET.fromstring(text)
    semantics = check_xml_semantics(text, root_final, reportlets_dir=cfg.reportlets_dir)
    if not semantics["passed"]:
        return {
            "ok": False,
            "blocked_by_semantics": True,
            "semantics": semantics,
            "next_action": "请检查编辑操作是否造成坐标重叠或无效父格",
        }

    hygiene = _write_lf_utf8(dst, text)
    return {
        "ok": True,
        "applied_ops": applied,
        "bytes_written": dst.stat().st_size,
        "hygiene": hygiene,
        "semantics": semantics,
        "next_action": "建议用 fr_validate_template 和 fr_preview_check(format='csv') 验收新版本模板",
    }


def _auto_fit_paper_width(text: str, total_col_emu: int) -> str:
    need_w = max(28560000, total_col_emu + 2000000)
    ps_re = re.compile(r'<PaperSize\b([^>]*)/?>')
    ps_m = ps_re.search(text)
    if ps_m:
        attrs = ps_m.group(1)
        w_m = re.search(r'\bwidth="(\d+)"', attrs)
        cur_w = int(w_m.group(1)) if w_m else 0
        if need_w > cur_w:
            if w_m:
                new_attrs = re.sub(r'\bwidth="\d+"', f'width="{need_w}"', attrs, count=1)
            else:
                new_attrs = f' width="{need_w}"' + attrs
            return text[: ps_m.start()] + f"<PaperSize{new_attrs}/>" + text[ps_m.end() :]
        return text
    return text.replace("<PaperSetting/>", f'<PaperSetting>\n<PaperSize width="{need_w}" height="42768000"/>\n</PaperSetting>', 1)


def _apply_page_layout(text: str, op: dict[str, Any]) -> str:
    freeze = str(op.get("freeze", "")).strip()
    repeat_rows = str(op.get("repeat_rows", "")).strip()
    repeat_cols = str(op.get("repeat_cols", "")).strip()
    auto_fit = bool(op.get("auto_fit_paper", True))

    if freeze:
        fc, fr = parse_a1(freeze)
        freeze_a1 = to_a1(fc, fr)
        if "<FrozenColumnRow" in text:
            text = re.sub(r'<FrozenColumnRow\b[^>]*/>', f'<FrozenColumnRow columnrow="{freeze_a1}"/>', text, count=1)
        else:
            text = text.replace("<PaperSetting", f'<FrozenColumnRow columnrow="{freeze_a1}"/>\n<PaperSetting', 1)

        rpa_m = re.search(r"<ReportPageAttr>(.*?)</ReportPageAttr>", text, re.S)
        if rpa_m:
            rpa_body = rpa_m.group(1)
            if fr > 0 and not repeat_rows:
                rpa_body = re.sub(r"<HR\b[^>]*/>", f'<HR F="0" T="{fr - 1}"/>', rpa_body)
            if fc > 0 and not repeat_cols:
                rpa_body = re.sub(r"<HC\b[^>]*/>", f'<HC F="0" T="{fc - 1}"/>', rpa_body)
            upfcr_tag = f'<UPFCR COLUMN="{"true" if fc > 0 else "false"}" ROW="{"true" if fr > 0 else "false"}"/>'
            if "<UPFCR" in rpa_body:
                rpa_body = re.sub(r"<UPFCR\b[^>]*/>", upfcr_tag, rpa_body)
            else:
                rpa_body = rpa_body.rstrip() + "\n" + upfcr_tag + "\n"
            text = text[: rpa_m.start(1)] + rpa_body + text[rpa_m.end(1) :]

    if repeat_rows:
        r1, r2 = _parse_range_pair(repeat_rows, is_col=False)
        text = re.sub(r"<HR\b[^>]*/>", f'<HR F="{r1}" T="{r2}"/>', text, count=1)
    if repeat_cols:
        c1, c2 = _parse_range_pair(repeat_cols, is_col=True)
        text = re.sub(r"<HC\b[^>]*/>", f'<HC F="{c1}" T="{c2}"/>', text, count=1)

    if auto_fit:
        cw_m = re.search(r"<ColumnWidth\b[^>]*>\s*(?:<!\[CDATA\[(.*?)\]\]>|(.*?))\s*</ColumnWidth>", text, re.S)
        if cw_m:
            raw_cw = (cw_m.group(1) if cw_m.group(1) is not None else cw_m.group(2) or "").strip()
            total_w = sum(int(x.strip()) for x in raw_cw.split(",") if x.strip() and int(x.strip()) > 0)
            text = _auto_fit_paper_width(text, total_w)

    return text
