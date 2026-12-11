"""内置 FineReport 前端 JS 事件门禁校验（J01-J11）。"""
from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

PLACEHOLDER_URL = re.compile(r"https?://<[^>]+>[^\s\"']*")
JS_TOKEN_RE = re.compile(
    r'("(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|`(?:\\.|[^`\\])*`|/\*.*?\*/|//[^\n]*)',
    re.S,
)


def strip_comments(text: str) -> str:
    def _repl(m: re.Match[str]) -> str:
        tok = m.group(0)
        return " " if tok.startswith(("/*", "//")) else tok

    return JS_TOKEN_RE.sub(_repl, text)


def strip_strings(text: str) -> str:
    def _repl(m: re.Match[str]) -> str:
        tok = m.group(0)
        return '""' if tok[0] in ('"', "'", "`") else tok

    return JS_TOKEN_RE.sub(_repl, text)


def validate_js(
    raw: str,
    *,
    allow_domains: list[str] | None = None,
    use_node: bool = True,
    label: str = "candidate.js",
) -> dict[str, Any]:
    checks: list[dict[str, str]] = []

    def add(code: str, level: str, title: str, detail: str) -> None:
        checks.append({"code": code, "level": level, "title": title, "detail": detail})

    code = strip_comments(raw)
    code_no_str = strip_strings(code)
    head = "\n".join(raw.splitlines()[:8])

    # J01 语法（可选 node --check）
    node_bin = shutil.which("node") if use_node else None
    node_available = node_bin is not None
    if not use_node or not node_available:
        add("J01", "WARN", "JS 语法未验证", "未检测到 node 或已跳过；交付说明需标注「JS 语法项未验证」")
    else:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_js = Path(tmp) / "candidate.js"
            with tmp_js.open("w", encoding="utf-8", newline="\n") as f:
                f.write(raw)
            proc = subprocess.run([node_bin, "--check", str(tmp_js)], capture_output=True, text=True)
        if proc.returncode == 0:
            add("J01", "PASS", "node --check 通过", "语法正确")
        else:
            err = (proc.stderr or proc.stdout).strip().splitlines()[:3]
            add("J01", "FAIL", "JS 语法错误", " / ".join(err) or "node --check 返回非零")

    # J02 脱敏
    leaks = []
    if re.search(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", raw):
        leaks.append("疑似真实 IP")
    if re.search(r"\b(password|passwd|pwd|secret|api[_-]?key)\s*[:=]\s*['\"]?(?!<)[^'\"\s]", raw, re.I):
        leaks.append("疑似凭据赋值")
    if re.search(r"[A-Za-z]:\\|/home/|/Users/", raw):
        leaks.append("本机绝对路径")
    if leaks:
        add("J02", "FAIL", "脱敏检查失败", "、".join(leaks) + "；改用 <FR_SERVER>/<ADMIN_PWD> 占位符")
    else:
        add("J02", "PASS", "未发现敏感信息", "—")

    # J03 跨域直连第三方域名
    clean = PLACEHOLDER_URL.sub("", raw)
    hosts = [
        h
        for h in re.findall(r"https?://([^\s\"'/]+)", clean)
        if h and not h.startswith("<") and h.split(":")[0].lower() not in ("localhost", "127.0.0.1")
    ]
    allowed_set = {d.lower() for d in (allow_domains or [])}
    bad = [
        h
        for h in hosts
        if h.lower() not in allowed_set and h.split(":")[0].lower() not in allowed_set
    ]
    if bad:
        add(
            "J03",
            "FAIL",
            "前端直连第三方域名",
            f"发现 {sorted(set(bad))}；用 nginx 反代成同域或配跨域白名单",
        )
    else:
        add("J03", "PASS", "未见跨域直连", "占位符 URL、localhost 与同域相对路径允许")

    # J04 危险构造
    danger = [k for k in ("eval(", "document.write", "new Function") if k in code]
    if danger:
        add("J04", "FAIL", "存在危险构造", f"发现 {danger}，移除后再交付")
    else:
        add("J04", "PASS", "无危险构造", "—")

    # J05 widgetname 精确大小写选择器风险
    if re.search(r"querySelector(?:All)?\s*\([^)]*\[\s*widgetname\s*[~|^$*]?=", code, re.I):
        add(
            "J05",
            "WARN",
            "widgetname 精确大小写选择器风险",
            "决策报表 DOM 中 widgetname 可能渲染为大写；改用 querySelectorAll('[widgetname]') 配合 toLowerCase() 并备兜底容器",
        )
    else:
        add("J05", "PASS", "未见 widgetname 大小写硬匹配", "—")

    # J06 / J07 需实机复核的接口标注
    reviewed = ("需实机复核" in raw) or ("F12" in raw)
    if "changeParameter" in raw and not reviewed:
        add(
            "J06",
            "WARN",
            "联动接口未标注复核",
            "changeParameter 命名空间需实机 F12 核实；调用成功 ≠ 图表真的刷新",
        )
    else:
        add("J06", "PASS", "联动接口标注", "—")

    if re.search(r"getChart\s*\(\s*\{", raw) and not reviewed:
        add("J07", "WARN", "图表对象重载未标注复核", "getChart({...}) 形态需实机验证")
    else:
        add("J07", "PASS", "图表接口标注", "—")

    # J08 事件类型标注
    if "事件类型" not in head:
        add("J08", "WARN", "缺少事件类型标注", "文件头前 8 行需写「事件类型 + 位置」，便于粘贴到设计器")
    else:
        add("J08", "PASS", "事件类型已标注", "—")

    # J09 调试代码
    if re.search(r"\bconsole\.log\b", code):
        add("J09", "WARN", "遗留调试输出", "移除 console.log 或改为统一诊断开关")
    else:
        add("J09", "PASS", "无调试输出", "—")

    # J10 公式栏语法混入 JS
    if re.search(r"=\s*(SUM|SQL|IF|VALUE|FORMAT)\s*\(", code_no_str):
        add("J10", "WARN", "疑似帆软公式混入 JS", "公式栏用 SUM/IF/SQL，JS 事件里用 FR.*，两套语法不可混用")
    else:
        add("J10", "PASS", "未见公式混入", "—")

    # J11 frm 决策报表误用 contentPane
    is_frm_only = bool(re.search(r"(?:frm|决策报表)", head, re.I)) and not re.search(r"\bcpt\b", head, re.I)
    if is_frm_only and re.search(r"\bcontentPane\.", code):
        add(
            "J11",
            "WARN",
            "frm 决策报表疑似误用 contentPane",
            "contentPane 仅适用于 cpt 普通报表；frm 应改用 _g()、this.options.form 或按钮「提交入库」事件",
        )
    else:
        add("J11", "PASS", "容器对象与模板类型匹配", "—")

    fail_c = sum(1 for c in checks if c["level"] == "FAIL")
    warn_c = sum(1 for c in checks if c["level"] == "WARN")
    pass_c = len(checks) - fail_c - warn_c

    lines = [
        "# JS 事件门禁报告",
        "",
        f"- 文件：`{label}`",
        f"- 结论：{'不可交付（存在 FAIL）' if fail_c else '可交付'}",
        f"- 统计：FAIL {fail_c} / WARN {warn_c} / PASS {pass_c}",
        "",
        "| 编号 | 级别 | 项目 | 说明 |",
        "|---|---|---|---|",
    ]
    for c in checks:
        safe_detail = c["detail"].replace("|", "\\|")
        lines.append(f"| {c['code']} | {c['level']} | {c['title']} | {safe_detail} |")
    lines += ["", "> WARN 不阻断交付；JS 语法未验证时必须写入交付说明。"]

    return {
        "passed": fail_c == 0,
        "node_available": node_available,
        "fail_count": fail_c,
        "warn_count": warn_c,
        "pass_count": pass_c,
        "checks": checks,
        "report": "\n".join(lines),
    }
