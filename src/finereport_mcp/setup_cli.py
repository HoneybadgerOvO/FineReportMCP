"""FineReport MCP 一键配置向导与环境体检工具（零第三方依赖）。"""
from __future__ import annotations

import argparse
import getpass
import json
import os
import shutil
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from .config import Settings, _parse_env_file, get_app_root, read_finedb_datasources
from .preview_client import check_service_alive

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")


def _timestamp() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S")


def _backup_file(path: Path, backup_dir: Path | None = None) -> Path | None:
    if not path.is_file() or path.stat().st_size == 0:
        return None
    target_dir = backup_dir or path.parent
    target_dir.mkdir(parents=True, exist_ok=True)
    bak = target_dir / f"{path.name}.bak-{_timestamp()}"
    shutil.copy2(path, bak)
    return bak


def _client_config_path(client: str) -> Path:
    c = client.lower().strip()
    home = Path.home()
    if c == "antigravity":
        return home / ".gemini" / "config" / "mcp_config.json"
    if c == "workbuddy":
        return home / ".workbuddy" / "mcp.json"
    if c == "claude":
        if sys.platform == "win32":
            appdata = Path(os.environ.get("APPDATA", str(home / "AppData" / "Roaming")))
            return appdata / "Claude" / "claude_desktop_config.json"
        if sys.platform == "darwin":
            return home / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json"
        return home / ".config" / "Claude" / "claude_desktop_config.json"
    raise ValueError(f"不支持自动写入的客户端 '{client}'（可选 antigravity/workbuddy/claude/print）")


def _detect_default_fr_home(existing_env: dict[str, str]) -> str:
    if existing_env.get("FR_HOME"):
        return existing_env["FR_HOME"]
    candidates = [
        Path.home() / "FineReport_11.0",
        Path("C:/FineReport_11.0"),
        Path("D:/FineReport_11.0"),
        Path("/opt/FineReport_11.0"),
        Path("/Applications/FineReport_11.0"),
    ]
    for c in candidates:
        if (c / "webapps" / "webroot" / "WEB-INF" / "reportlets").is_dir():
            return str(c)
    return ""


def _build_mcp_entry(
    python_exe: str,
    env_file: Path,
    base_url: str,
    *,
    server_exe: str | None = None,
) -> dict[str, Any]:
    env_block = {
        "PYTHONIOENCODING": "utf-8",
        "FR_MCP_ENV_FILE": str(env_file.resolve()),
        "FR_BASE_URL": base_url,
    }
    if server_exe:
        return {
            "command": server_exe,
            "args": ["--serve"],
            "env": env_block,
        }
    return {
        "command": python_exe,
        "args": ["-B", "-m", "finereport_mcp.server"],
        "env": env_block,
    }


def merge_mcp_config(
    config_path: Path,
    entry: dict[str, Any],
    *,
    server_name: str = "finereport",
) -> tuple[Path, Path | None]:
    """安全合并写入 mcpServers[server_name]，损坏 JSON 时拒绝覆盖。"""
    bak: Path | None = None
    data: dict[str, Any] = {}

    if config_path.exists():
        raw_text = config_path.read_text(encoding="utf-8-sig").strip()
        if raw_text:
            try:
                parsed = json.loads(raw_text)
            except json.JSONDecodeError as exc:
                raise ValueError(
                    f"配置文件 JSON 损坏，已拒绝覆盖以防丢失现有配置 ({config_path}): {exc}"
                ) from exc
            if not isinstance(parsed, dict):
                raise ValueError(f"配置文件顶层必须是 JSON 对象 ({config_path})")
            data = parsed
            bak = _backup_file(config_path)

    servers = data.get("mcpServers")
    if servers is None:
        servers = {}
    elif not isinstance(servers, dict):
        raise ValueError(f"配置文件中 mcpServers 不是对象 ({config_path})")

    servers[server_name] = entry
    data["mcpServers"] = servers

    config_path.parent.mkdir(parents=True, exist_ok=True)
    with config_path.open("w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")

    return config_path, bak


def write_env_file(
    env_path: Path,
    *,
    fr_home: str,
    reportlets_dir: str,
    demo_db: str,
    base_url: str,
    username: str,
    password: str,
    readonly_dsn: str,
    frm_skill_dir: str,
    backup_root: Path | None = None,
) -> Path | None:
    """写出 .env 文件；若非空则自动备份至 .fr_mcp_backups。"""
    bak_dir = (backup_root or env_path.parent) / ".fr_mcp_backups"
    bak = _backup_file(env_path, backup_dir=bak_dir)

    lines = [
        f"FR_HOME={fr_home}",
        f"FR_REPORTLETS_DIR={reportlets_dir}",
        f"FR_DEMO_DB={demo_db}",
        f"FR_BASE_URL={base_url}",
    ]
    if username:
        lines.append(f"FR_USERNAME={username}")
    if password:
        lines.append(f"FR_PASSWORD={password}")
    if readonly_dsn:
        lines.append(f"FR_READONLY_DSN={readonly_dsn}")
    if frm_skill_dir:
        lines.append(f"FR_FRM_SKILL_DIR={frm_skill_dir}")

    env_path.parent.mkdir(parents=True, exist_ok=True)
    with env_path.open("w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines) + "\n")
    return bak


def apply_setup_config(
    *,
    env_path: Path,
    fr_home: str,
    reportlets_dir: str,
    demo_db: str,
    base_url: str,
    username: str,
    password: str,
    readonly_dsn: str,
    frm_skill_dir: str,
    clients: list[str],
    python_exe: str = "",
    server_exe: str = "",
    config_path: Path | None = None,
) -> dict[str, Any]:
    """写入 .env 并安全合并写入目标 MCP 客户端配置，返回结构化结果。"""
    resolved_server_exe = server_exe.strip()
    resolved_python_exe = python_exe.strip()
    if not resolved_server_exe and getattr(sys, "frozen", False) and not resolved_python_exe:
        resolved_server_exe = str(Path(sys.executable).resolve())
    if not resolved_python_exe and not resolved_server_exe:
        resolved_python_exe = sys.executable

    cleaned_base_url = base_url.strip().rstrip("/") or "http://localhost:8075/webroot/decision"

    env_bak = write_env_file(
        env_path,
        fr_home=fr_home.strip(),
        reportlets_dir=reportlets_dir.strip(),
        demo_db=demo_db.strip(),
        base_url=cleaned_base_url,
        username=username.strip(),
        password=password,
        readonly_dsn=readonly_dsn.strip(),
        frm_skill_dir=frm_skill_dir.strip(),
    )

    entry = _build_mcp_entry(
        resolved_python_exe,
        env_path,
        cleaned_base_url,
        server_exe=resolved_server_exe or None,
    )
    snippet_json = json.dumps({"mcpServers": {"finereport": entry}}, ensure_ascii=False, indent=2)

    merged: list[dict[str, str]] = []
    errors: list[str] = []

    if config_path is not None:
        try:
            cfg_p, bak = merge_mcp_config(config_path, entry)
            merged.append({"client": "custom", "path": str(cfg_p), "backup": str(bak) if bak else ""})
        except ValueError as exc:
            errors.append(str(exc))
    else:
        for raw_client in clients:
            client = raw_client.strip().lower()
            if not client or client == "print":
                continue
            try:
                target = _client_config_path(client)
                cfg_p, bak = merge_mcp_config(target, entry)
                merged.append({"client": client, "path": str(cfg_p), "backup": str(bak) if bak else ""})
            except ValueError as exc:
                errors.append(str(exc))

    return {
        "env_path": str(env_path),
        "env_backup": str(env_bak) if env_bak else "",
        "entry": entry,
        "snippet_json": snippet_json,
        "merged": merged,
        "errors": errors,
    }


def run_doctor(env_file: Path | None = None) -> dict[str, Any]:
    """执行只读环境体检，绝不回显密码或 DSN 凭据。"""
    cfg = Settings.load(env_file)
    datasources = read_finedb_datasources(cfg)
    preview = check_service_alive(cfg)
    import importlib.util

    return {
        "env_file": str((env_file or (get_app_root() / ".env")).resolve()),
        "fr_home": str(cfg.fr_home) if cfg.fr_home else "",
        "fr_home_exists": bool(cfg.fr_home and cfg.fr_home.is_dir()),
        "reportlets_dir": str(cfg.reportlets_dir) if cfg.reportlets_dir else "",
        "reportlets_exists": bool(cfg.reportlets_dir and cfg.reportlets_dir.is_dir()),
        "demo_db": str(cfg.demo_db) if cfg.demo_db else "",
        "demo_db_exists": bool(cfg.demo_db and cfg.demo_db.is_file()),
        "preview_service": preview,
        "preview_auth_configured": bool(cfg.fr_username and cfg.fr_password),
        "external_readonly_dsn_configured": bool(cfg.readonly_dsn),
        "builtin_validators": True,
        "node_available": shutil.which("node") is not None,
        "sqlalchemy_available": importlib.util.find_spec("sqlalchemy") is not None,
        "playwright_available": importlib.util.find_spec("playwright") is not None,
        "datasources": [{"name": d["name"], "dialect": d["dialect"]} for d in datasources],
    }


def format_doctor_report(report: dict[str, Any]) -> str:
    pv = report["preview_service"]
    pv_state = f"在线 (HTTP {pv.get('status')})" if pv.get("online") else "离线（请先启动设计器）"
    lines = [
        "=== FineReport MCP 环境体检 ===",
        f"- 配置文件: {report['env_file']}",
        f"- FR_HOME : {report['fr_home'] or '(未设置)'} -> {'OK' if report['fr_home_exists'] else '未找到'}",
        f"- 模板目录: {report['reportlets_dir'] or '(未设置)'} -> {'OK' if report['reportlets_exists'] else '未找到'}",
        f"- 演示库  : {report['demo_db'] or '(未设置)'} -> {'OK' if report['demo_db_exists'] else '未找到'}",
        f"- 预览服务: {pv.get('url')} -> {pv_state}",
        f"- 预览鉴权: {'已配置账号' if report['preview_auth_configured'] else '未配置（无鉴权直连模式）'}",
        f"- 内置门禁: 已就绪 | node={'可用' if report['node_available'] else '未安装（JS语法校验将降级）'}",
        (
            f"- 可选增强: sqlalchemy={'可用' if report['sqlalchemy_available'] else '未安装'}"
            f" | playwright={'可用' if report['playwright_available'] else '未安装'}"
            f" | 外部只读DSN={'已配置' if report['external_readonly_dsn_configured'] else '未配置'}"
        ),
    ]
    if report["datasources"]:
        ds_str = ", ".join(f"{d['name']}({d['dialect']})" for d in report["datasources"])
        lines.append(f"- 发现连接: {ds_str}")
    return "\n".join(lines)


def _print_doctor(report: dict[str, Any]) -> None:
    print("\n" + format_doctor_report(report))


def _prompt(label: str, default: str = "") -> str:
    suffix = f" [{default}]" if default else ""
    val = input(f"{label}{suffix}: ").strip()
    return val if val else default


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="finereport-mcp-setup",
        description="FineReport MCP 一键配置向导与环境体检工具",
    )
    parser.add_argument("--fr-home", default="", help="FineReport 安装根目录（如 C:\\FineReport_11.0）")
    parser.add_argument("--reportlets-dir", default="", help="可选：自定义 reportlets 目录")
    parser.add_argument("--demo-db", default="", help="可选：自定义 FRDemo.db 路径")
    parser.add_argument("--base-url", default="", help="决策平台预览基地址（默认 http://localhost:8075/webroot/decision）")
    parser.add_argument("--username", default="", help="可选：决策平台登录账号")
    parser.add_argument("--password", default="", help="可选：决策平台登录密码")
    parser.add_argument("--readonly-dsn", default="", help="可选：外部数据库只读 SQLAlchemy 连接串")
    parser.add_argument("--frm-skill-dir", default="", help="可选：finereport-frm-developer 目录路径")
    parser.add_argument("--env-file", default="", help="输出的 .env 路径（默认应用根目录 .env）")
    parser.add_argument("--python", dest="python_exe", default="", help="写入 MCP 配置的 Python 解释器路径")
    parser.add_argument("--server-exe", dest="server_exe", default="", help="可选：写入 MCP 配置的独立 EXE 路径（自动使用 --serve）")
    parser.add_argument(
        "--clients",
        default="",
        help="要挂载的客户端列表，逗号分隔：antigravity,workbuddy,claude,print（仅打印JSON）",
    )
    parser.add_argument("--config-path", default="", help="可选：覆盖写入单个指定 MCP 配置文件路径")
    parser.add_argument("--non-interactive", action="store_true", help="非交互模式（不弹出 input 询问）")
    parser.add_argument("--doctor", action="store_true", help="仅执行环境体检，不修改任何文件")
    args = parser.parse_args(argv)

    env_path = Path(args.env_file).expanduser() if args.env_file else (get_app_root() / ".env")
    if args.doctor:
        rep = run_doctor(env_path if env_path.is_file() else None)
        _print_doctor(rep)
        return 0

    existing = _parse_env_file(env_path)
    default_fr_home = args.fr_home or _detect_default_fr_home(existing)
    default_base_url = args.base_url or existing.get("FR_BASE_URL", "http://localhost:8075/webroot/decision")
    default_python = args.python_exe or ("" if (args.server_exe or getattr(sys, "frozen", False)) else sys.executable)

    if args.non_interactive:
        fr_home = default_fr_home
        reportlets_dir = args.reportlets_dir or existing.get("FR_REPORTLETS_DIR", "")
        demo_db = args.demo_db or existing.get("FR_DEMO_DB", "")
        if fr_home and not reportlets_dir:
            reportlets_dir = str(Path(fr_home) / "webapps" / "webroot" / "WEB-INF" / "reportlets")
        if fr_home and not demo_db:
            demo_db = str(Path(fr_home) / "webapps" / "webroot" / "help" / "FRDemo.db")
        base_url = default_base_url.rstrip("/")
        username = args.username or existing.get("FR_USERNAME", "")
        password = args.password or existing.get("FR_PASSWORD", "")
        readonly_dsn = args.readonly_dsn or existing.get("FR_READONLY_DSN", "")
        frm_skill_dir = args.frm_skill_dir or existing.get("FR_FRM_SKILL_DIR", "")
        clients = [c.strip().lower() for c in args.clients.split(",") if c.strip()] or ["print"]
    else:
        print("=== FineReport MCP 一键配置向导 ===")
        print("直接回车将采用方括号中的默认值；若已存在配置会自动备份后再更新。\n")
        fr_home = _prompt("1. FineReport 安装目录 (FR_HOME)", default_fr_home)
        def_rep = existing.get("FR_REPORTLETS_DIR") or (
            str(Path(fr_home) / "webapps" / "webroot" / "WEB-INF" / "reportlets") if fr_home else ""
        )
        def_db = existing.get("FR_DEMO_DB") or (
            str(Path(fr_home) / "webapps" / "webroot" / "help" / "FRDemo.db") if fr_home else ""
        )
        reportlets_dir = _prompt("2. 模板目录 (FR_REPORTLETS_DIR)", def_rep)
        demo_db = _prompt("3. 演示库路径 (FR_DEMO_DB)", def_db)
        base_url = _prompt("4. 预览服务地址 (FR_BASE_URL)", default_base_url).rstrip("/")
        username = _prompt("5. 决策平台登录账号（无登录校验可直接回车）", existing.get("FR_USERNAME", ""))
        if username:
            pwd_hint = "（留空保持已有密码）" if existing.get("FR_PASSWORD") else ""
            raw_pwd = getpass.getpass(f"6. 决策平台登录密码{pwd_hint}: ")
            password = raw_pwd if raw_pwd else existing.get("FR_PASSWORD", "")
        else:
            password = ""
        readonly_dsn = _prompt(
            "7. 外部业务库只读连接串 FR_READONLY_DSN（可选，留空跳过）",
            existing.get("FR_READONLY_DSN", ""),
        )
        frm_skill_dir = existing.get("FR_FRM_SKILL_DIR", "")
        clients_raw = _prompt(
            "8. 要挂载的客户端（逗号分隔：antigravity,workbuddy,claude,print）",
            args.clients or "antigravity,workbuddy",
        )
        clients = [c.strip().lower() for c in clients_raw.split(",") if c.strip()] or ["print"]

    result = apply_setup_config(
        env_path=env_path,
        fr_home=fr_home,
        reportlets_dir=reportlets_dir,
        demo_db=demo_db,
        base_url=base_url,
        username=username,
        password=password,
        readonly_dsn=readonly_dsn,
        frm_skill_dir=frm_skill_dir,
        clients=clients,
        python_exe=default_python,
        server_exe=args.server_exe,
        config_path=Path(args.config_path).expanduser() if args.config_path else None,
    )

    print(f"\n[OK] 已写入配置: {result['env_path']}")
    if result["env_backup"]:
        print(f"     已备份原配置至: {result['env_backup']}")

    if result["errors"]:
        for err in result["errors"]:
            print(f"[ERROR] {err}", file=sys.stderr)
        return 1

    if not args.config_path and "print" in clients:
        print("\n--- 可复制的通用 MCP JSON（适用于小e / 其他客户端）---")
        print(result["snippet_json"])

    for item in result["merged"]:
        label = "指定 MCP 配置" if item["client"] == "custom" else item["client"]
        print(f"[OK] 已挂载到 {label}: {item['path']}")
        if item["backup"]:
            print(f"     已备份原文件至: {item['backup']}")

    rep = run_doctor(env_path)
    _print_doctor(rep)
    print("\n配置完成！请刷新或重启目标客户端的 MCP 服务即可开始使用。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
