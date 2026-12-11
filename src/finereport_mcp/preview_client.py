"""FineReport 11.x 内置预览服务检测、token 自动鉴权、11300001 诊断与截图辅助。"""
from __future__ import annotations

import importlib.util
import json
import re
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from .config import Settings, resolve_viewlet_path, to_viewlet_relpath

_TOKEN_CACHE: dict[tuple[str, str], tuple[str, float]] = {}


def clear_token_cache() -> None:
    _TOKEN_CACHE.clear()


def _post_json(url: str, body: dict[str, Any], timeout: int) -> dict[str, Any]:
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", "User-Agent": "finereport-mcp/0.2"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _login_token(cfg: Settings, timeout: int = 10) -> str:
    """获取决策平台 accessToken：优先 POST /login（11.0 常用），404 时回退 /token/login。"""
    key = (cfg.base_url, cfg.fr_username)
    cached = _TOKEN_CACHE.get(key)
    if cached and time.time() < cached[1]:
        return cached[0]

    body: dict[str, Any]
    try:
        body = _post_json(
            f"{cfg.base_url}/login",
            {
                "username": cfg.fr_username,
                "password": cfg.fr_password,
                "validity": -1,
                "encrypted": False,
            },
            timeout,
        )
    except urllib.error.HTTPError as exc:
        if exc.code != 404:
            raise
        body = _post_json(
            f"{cfg.base_url}/token/login",
            {
                "username": cfg.fr_username,
                "password": cfg.fr_password,
                "decrypt": True,
                "validity": -1,
            },
            timeout,
        )

    data = body.get("data") or {}
    token = data.get("accessToken") or data.get("access_token") or ""
    if not token:
        raise RuntimeError(f"登录接口未返回 accessToken: {body.get('message', 'unknown')}")

    raw_exp = data.get("expires_in")
    ttl = max(60, int(raw_exp) - 60) if isinstance(raw_exp, (int, float)) and raw_exp > 0 else 3600
    _TOKEN_CACHE[key] = (token, time.time() + ttl)
    return token


def _diagnose_11300001(body: str) -> dict[str, str] | None:
    if "11300001" not in body:
        return None
    if "附近有语法错误" in body:
        hint = "疑似 CASE 语法错误：必须写 CASE WHEN 条件 THEN ... END"
    elif "不能对包含聚合或子查询的表达式执行聚合函数" in body:
        hint = "聚合函数参数内嵌了子查询：改用 ROW_NUMBER() OVER (...) + 条件聚合"
    elif "列名" in body and "无效" in body:
        hint = "ORDER BY 疑似引用了 SELECT 输出别名：改用源表原始列名"
    else:
        hint = "数据集配置或参数不匹配：核对 ${param} 名称、SQL 语法与数据连接"
    snippet_m = re.search(r"11300001[^\n<]{0,200}", body)
    return {
        "error_code": "11300001",
        "snippet": snippet_m.group(0).strip() if snippet_m else "检测到 11300001 错误",
        "diagnosis": hint,
    }


def check_service_alive(settings: Settings | None = None, timeout: float = 2.0) -> dict[str, Any]:
    cfg = settings or Settings.load()
    url = f"{cfg.base_url}/login"
    req = urllib.request.Request(url, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return {"online": True, "url": cfg.base_url, "status": resp.status}
    except urllib.error.HTTPError as exc:
        return {"online": True, "url": cfg.base_url, "status": exc.code}
    except Exception as exc:
        return {
            "online": False,
            "url": cfg.base_url,
            "error": str(exc),
            "hint": "请先启动 FineReport 11.x 设计器或检查 FR_BASE_URL 配置",
        }


def _fetch_report(
    base_url: str,
    query_params: dict[str, str],
    *,
    cookie: str | None,
    auth_token: str | None,
    timeout_sec: int,
) -> tuple[int, str, bytes]:
    url = f"{base_url}/view/report?{urllib.parse.urlencode(query_params)}"
    headers = {"User-Agent": "finereport-mcp/0.2"}
    if cookie:
        headers["Cookie"] = cookie
    elif auth_token:
        headers["Cookie"] = f"fine_auth_token={auth_token}"
        headers["Authorization"] = f"Bearer {auth_token}"
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            return resp.status, resp.geturl(), resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.geturl(), exc.read()


def _redact_url_token(url: str) -> str:
    return re.sub(r"((?:access_token|fine_auth_token)=)[^&]+", r"\1<REDACTED>", url)


def _is_login_redirect(final_url: str, text: str) -> bool:
    return ("/login" in final_url.lower()) or (
        "decision/login" in text.lower() and "<title>" in text.lower()
    )


def preview_check(
    viewlet: str,
    *,
    params: dict[str, Any] | None = None,
    fmt: str = "html",
    timeout_sec: int = 15,
    cookie: str | None = None,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """校验决策平台预览/导出结果；支持 cookie、自动 /login 鉴权重试与 11300001 诊断。"""
    cfg = settings or Settings.load()
    target = resolve_viewlet_path(viewlet, cfg, must_exist=True)
    rel = to_viewlet_relpath(target, cfg)

    q: dict[str, str] = {"viewlet": rel}
    if fmt and fmt != "html":
        q["format"] = fmt
    for k, v in (params or {}).items():
        q[str(k)] = str(v)

    use_auto_token = (not cookie) and bool(cfg.fr_username and cfg.fr_password)
    auth_mode = "cookie" if cookie else ("login_token" if use_auto_token else "none")

    try:
        token = _login_token(cfg) if use_auto_token else None
        status, final_url, raw = _fetch_report(
            cfg.base_url, q, cookie=cookie, auth_token=token, timeout_sec=timeout_sec
        )
        text = raw.decode("utf-8", errors="replace")
        redirected_login = _is_login_redirect(final_url, text)
        if use_auto_token and (status in (401, 403) or redirected_login):
            _TOKEN_CACHE.pop((cfg.base_url, cfg.fr_username), None)
            token = _login_token(cfg)
            status, final_url, raw = _fetch_report(
                cfg.base_url, q, cookie=cookie, auth_token=token, timeout_sec=timeout_sec
            )
            text = raw.decode("utf-8", errors="replace")
            redirected_login = _is_login_redirect(final_url, text)
    except Exception as exc:
        return {
            "ok": False,
            "viewlet": rel,
            "auth_mode": auth_mode,
            "error": str(exc),
            "hint": "预览请求或鉴权失败，请确认服务在线及 FR_USERNAME/FR_PASSWORD（如启用）正确",
        }

    diag = _diagnose_11300001(text)
    ok = (200 <= status < 300) and not redirected_login and diag is None

    result: dict[str, Any] = {
        "ok": ok,
        "viewlet": rel,
        "format": fmt,
        "auth_mode": auth_mode,
        "url": _redact_url_token(f"{cfg.base_url}/view/report?{urllib.parse.urlencode(q)}"),
        "status": status,
        "final_url": _redact_url_token(final_url),
        "redirected_to_login": redirected_login,
        "diagnosis_11300001": diag,
    }

    if fmt == "json" and not redirected_login and diag is None:
        try:
            payload = json.loads(text)
            result["json_type"] = type(payload).__name__
            if isinstance(payload, list):
                result["row_count"] = len(payload)
                result["sample"] = payload[:5]
            elif isinstance(payload, dict):
                result["keys"] = list(payload.keys())[:20]
        except json.JSONDecodeError:
            if text.lstrip().startswith("<"):
                result["note"] = "当前版本 format=json 返回 HTML 预览页壳，建议直接用 format=html 校验"
            else:
                result["json_parse_error"] = True
            result["body_preview"] = text[:300]
    else:
        result["body_preview"] = text[:300]

    return result


def preview_screenshot(
    viewlet: str,
    *,
    params: dict[str, Any] | None = None,
    width: int = 1440,
    height: int = 900,
    wait_ms: int = 2500,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """可选增强：用 Playwright 无头截图预览页并收集前端控制台报错。"""
    cfg = settings or Settings.load()
    target = resolve_viewlet_path(viewlet, cfg, must_exist=True)
    rel = to_viewlet_relpath(target, cfg)

    if importlib.util.find_spec("playwright") is None:
        return {
            "supported": False,
            "viewlet": rel,
            "message": "当前环境未安装 playwright；如需截图验收，请安装 playwright 并执行 playwright install chromium",
        }

    q = {"viewlet": rel}
    for k, v in (params or {}).items():
        q[str(k)] = str(v)
    if cfg.fr_username and cfg.fr_password:
        try:
            q["fine_auth_token"] = _login_token(cfg)
        except Exception as exc:
            return {"supported": True, "ok": False, "viewlet": rel, "error": f"登录鉴权失败: {exc}"}

    url = f"{cfg.base_url}/view/report?{urllib.parse.urlencode(q)}"
    from playwright.sync_api import sync_playwright

    out_dir = Path(tempfile.gettempdir()) / "finereport_mcp_screenshots"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_file = out_dir / (Path(rel).stem + "_preview.png")

    console_errors: list[str] = []
    failed_requests: list[str] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            page = browser.new_page(viewport={"width": width, "height": height})
            page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
            page.on("requestfailed", lambda r: failed_requests.append(f"{r.method} {r.url}"))
            page.goto(url, wait_until="networkidle", timeout=30000)
            page.wait_for_timeout(wait_ms)
            page.screenshot(path=str(out_file), full_page=True)
        finally:
            browser.close()

    return {
        "supported": True,
        "viewlet": rel,
        "url": _redact_url_token(url),
        "screenshot_path": str(out_file),
        "console_errors": console_errors[:20],
        "failed_requests": failed_requests[:20],
    }
