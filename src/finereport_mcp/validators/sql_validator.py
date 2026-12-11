"""内置 FineReport SQL 静态门禁校验（S01-S12，支持 dataset / writeback / proc）。"""
from __future__ import annotations

import re
from typing import Any

FORMULA_KEYWORDS = {
    "len", "if", "and", "or", "null", "true", "false",
    "in", "not", "substitute", "replace", "trim",
}
PLACEHOLDER_TOKENS = (
    "<TABLE_NAME>", "<TABLE>", "<DB_SCHEMA>", "<DB_NAME>", "<SCHEMA_NAME>",
    "<PROBE_START>", "<PROBE_END>", "<dimension_column>", "<measure_column>",
    "<date_column>", "<column>", "TODO", "CHANGEME",
)


def strip_comments(sql: str) -> str:
    sql = re.sub(r"/\*.*?\*/", " ", sql, flags=re.S)
    return re.sub(r"--[^\n]*", " ", sql)


def strip_strings(sql: str) -> str:
    return re.sub(r"'(?:''|[^'])*'", "''", sql)


def extract_sql_params(no_comment: str) -> tuple[list[str], bool]:
    """提取 ${param} 与 ${if(...)} 表达式中的参数名，返回 (参数列表, 是否含动态拼接)。"""
    found: set[str] = set()
    has_dynamic = False
    for inner in re.findall(r"\$\{([^}]+)\}", no_comment):
        s = inner.strip()
        if re.fullmatch(r"[A-Za-z_]\w*", s):
            found.add(s)
            continue
        if re.match(r"^if\s*\(", s, re.I):
            has_dynamic = True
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
    return sorted(found), has_dynamic


def validate_sql(
    raw: str,
    *,
    params: list[str] | None = None,
    mode: str = "dataset",
    allow_placeholders: bool = False,
    label: str = "candidate.sql",
) -> dict[str, Any]:
    if mode not in ("dataset", "writeback", "proc"):
        raise ValueError(f"不支持的 sql_mode: {mode}（可选 dataset/writeback/proc）")

    checks: list[dict[str, str]] = []

    def add(code: str, level: str, title: str, detail: str) -> None:
        checks.append({"code": code, "level": level, "title": title, "detail": detail})

    no_comment = strip_comments(raw)
    code = strip_strings(no_comment)
    low = code.lower()

    # S01 SELECT *
    if mode == "proc":
        add("S01", "PASS", "显式字段列表", "存储过程调用模式跳过数据集 SQL 项")
    elif re.search(r"\bselect\s+\*", low):
        add("S01", "FAIL", "禁止 SELECT *", "改为显式字段列表，避免字段变更与全列返回")
    else:
        add("S01", "PASS", "显式字段列表", "未发现 SELECT *")

    # S02 过滤条件
    if mode == "proc":
        add("S02", "PASS", "过滤检查", "存储过程调用模式跳过数据集 SQL 项")
    elif re.search(r"\bwhere\b", low):
        add("S02", "PASS", "存在 WHERE 过滤", "已带过滤条件")
    elif mode == "writeback" and re.match(r"^\s*insert\b", low) and not re.search(r"\b(update|delete|merge)\b", low):
        add("S02", "PASS", "存在 WHERE 过滤", "INSERT 无需 WHERE")
    elif "-- allow-full-scan" in raw.lower():
        add("S02", "WARN", "显式豁免全表扫描", "含 -- allow-full-scan 豁免注释，需确认性能可接受")
    elif mode == "writeback":
        add("S02", "FAIL", "缺少 WHERE 过滤", "UPDATE/DELETE/MERGE 填报 SQL 必带主键 WHERE 条件，防止误改全表")
    else:
        add("S02", "FAIL", "缺少 WHERE 过滤", "数据集 SQL 必带时间/组织过滤，防止拖库")

    # S03 参数清单一致性
    found, has_dynamic = extract_sql_params(no_comment)
    if params is None:
        add("S03", "WARN", "未提供参数清单", f"发现参数 {found or '无'}；声明 params 后可核对三处一致")
    else:
        missing = [p for p in params if p not in found]
        extra = [p for p in found if p not in params]
        if missing or extra:
            add(
                "S03",
                "WARN",
                "参数清单不一致",
                f"声明未使用={missing}；SQL 未声明={extra}；核对模板参数/数据集参数/控件名",
            )
        else:
            add("S03", "PASS", "参数清单一致", f"参数={found or '无'}")

    # S04 ORDER BY 输出别名
    if mode == "proc":
        add("S04", "PASS", "ORDER BY 未见别名风险", "存储过程调用模式跳过数据集 SQL 项")
    else:
        aliases = set(re.findall(r"\bas\s+([a-z_]\w*)", low))
        order_tail = " ".join(re.findall(r"\border\s+by\s+([^;)]+)", low))
        risky = sorted(a for a in aliases if re.search(r"(?<!\.)\b" + re.escape(a) + r"\b", order_tail))
        if risky:
            add(
                "S04",
                "WARN",
                "ORDER BY 疑似使用输出别名",
                f"别名 {risky} 出现在 ORDER BY；引擎会包外层子查询，改用源表原始列名",
            )
        else:
            add("S04", "PASS", "ORDER BY 未见别名风险", "—")

    # S05 CASE 语法
    if mode == "proc":
        add("S05", "PASS", "CASE 语法正确", "存储过程调用模式跳过数据集 SQL 项")
    elif re.search(r"\bcase\s+(?!when\b)[a-z_]\w*\s*(>=|<=|<>|!=|=|>|<)", low):
        add("S05", "FAIL", "CASE 语法错误", "必须写 CASE WHEN 条件 THEN ... END")
    else:
        add("S05", "PASS", "CASE 语法正确", "—")

    # S06 聚合函数内嵌子查询
    if mode == "proc":
        add("S06", "PASS", "聚合内未见子查询", "存储过程调用模式跳过数据集 SQL 项")
    elif re.search(r"\b(max|min|sum|avg|count)\s*\(\s*\(?\s*select\b", low):
        add("S06", "FAIL", "聚合函数内嵌子查询", "改用 ROW_NUMBER() OVER (...) + 条件聚合")
    else:
        add("S06", "PASS", "聚合内未见子查询", "—")

    # S07 分母保护
    if mode == "proc":
        add("S07", "PASS", "分母保护", "存储过程调用模式跳过数据集 SQL 项")
    else:
        has_zero_guard = "nullif" in low or re.search(
            r"\bcase\s+when\b[^;]*?(?:=\s*0|>\s*0|<>\s*0|!=\s*0)", low
        )
        if "/" in code and not has_zero_guard:
            add("S07", "WARN", "除法未见 NULLIF", "完成率等分母需 NULLIF(target, 0) 或 CASE WHEN 防除零")
        else:
            add("S07", "PASS", "分母保护", "—")

    # S08 脱敏
    leaks = []
    if re.search(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", raw):
        leaks.append("疑似真实 IP")
    if re.search(r"\b(password|passwd|pwd|secret|api[_-]?key)\s*[=:]\s*['\"]?(?!<)[^'\"\s]", raw, re.I):
        leaks.append("疑似凭据赋值")
    if re.search(r"[A-Za-z]:\\|/home/|/Users/", raw):
        leaks.append("本机绝对路径")
    if leaks:
        add("S08", "FAIL", "脱敏检查失败", "、".join(leaks) + "；改用 <DB_HOST>/<ADMIN_PWD> 等占位符")
    else:
        add("S08", "PASS", "未发现敏感信息", "—")

    # S09 占位符残留
    ph = [t for t in PLACEHOLDER_TOKENS if t in raw]
    if ph:
        lvl = "WARN" if allow_placeholders else "FAIL"
        add("S09", lvl, "表/字段占位符未替换", f"残留 {ph}；替换为探查得到的真实名称")
    else:
        add("S09", "PASS", "无残留占位符", "—")

    # S10 参数注入风险
    if has_dynamic:
        add(
            "S10",
            "WARN",
            "${if(...)} 动态 SQL 拼接风险",
            "限制控件值域（下拉/日期），核对单引号闭合，避免拼接自由文本防 SQL 注入",
        )
    elif "${" in no_comment and "?" not in code:
        add("S10", "WARN", "${} 为字符串替换", "自由文本参数优先用 ? 预编译绑定；限制控件值域")
    else:
        add("S10", "PASS", "参数绑定方式", "—")

    # S11 行数上限
    if mode == "writeback":
        add("S11", "PASS", "行数限制", "填报提交模式豁免行数上限")
    elif mode == "proc":
        add("S11", "PASS", "行数限制", "存储过程调用模式跳过数据集 SQL 项")
    elif not re.search(r"\blimit\b|\btop\s*(?:\(|\d+)|\bfetch\s+first\b|\boffset\b|\brownum\b", low):
        add("S11", "WARN", "未见行数上限/分页", "预估返回行数；超阈值改分页、聚合或行式引擎")
    else:
        add("S11", "PASS", "存在行数限制", "—")

    # S12 多语句
    body = re.sub(r";\s*$", "", code.strip())
    is_single_oracle_block = (
        mode == "proc"
        and re.match(r"^\s*begin\b[\s\S]*;\s*end\s*$", body, re.I) is not None
        and body.count(";") == 1
    )
    if is_single_oracle_block:
        add("S12", "PASS", "单条语句", "Oracle 存储过程块单次调用")
    elif ";" in body and re.search(r";\s*\S", body):
        add("S12", "FAIL", "疑似多语句拼接", "只保留单条语句，防止注入与执行异常")
    else:
        add("S12", "PASS", "单条语句", "—")

    fail_c = sum(1 for c in checks if c["level"] == "FAIL")
    warn_c = sum(1 for c in checks if c["level"] == "WARN")
    pass_c = len(checks) - fail_c - warn_c

    lines = [
        "# SQL 静态门禁报告",
        "",
        f"- 文件：`{label}`",
        f"- 模式：{mode}",
        f"- 参数清单：{', '.join(params) if params is not None else '未提供'}",
        f"- 结论：{'不可交付（存在 FAIL）' if fail_c else '可交付'}",
        f"- 统计：FAIL {fail_c} / WARN {warn_c} / PASS {pass_c}",
        "",
        "| 编号 | 级别 | 项目 | 说明 |",
        "|---|---|---|---|",
    ]
    for c in checks:
        safe_detail = c["detail"].replace("|", "\\|")
        lines.append(f"| {c['code']} | {c['level']} | {c['title']} | {safe_detail} |")
    lines += ["", "> WARN 不阻断交付，但必须写入交付说明；FAIL 必须修复后重跑。"]

    return {
        "passed": fail_c == 0,
        "fail_count": fail_c,
        "warn_count": warn_c,
        "pass_count": pass_c,
        "detected_params": found,
        "checks": checks,
        "report": "\n".join(lines),
    }
