"""统一门禁入口：默认调用内置校验模块，可选委托外部 finereport-frm-developer 全量门禁。"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from .config import Settings
from .validators import validate_frm_file, validate_js, validate_sql


def run_sql_gate(
    sql: str,
    *,
    params: list[str] | None = None,
    mode: str = "dataset",
    allow_placeholders: bool = False,
    settings: Settings | None = None,
) -> dict[str, Any]:
    _ = settings  # 保留参数签名兼容；SQL 门禁已完全内置，不依赖外部目录
    return validate_sql(
        sql,
        params=params,
        mode=mode,
        allow_placeholders=allow_placeholders,
    )


def run_js_gate(
    js_code: str,
    *,
    allow_domains: list[str] | None = None,
    settings: Settings | None = None,
) -> dict[str, Any]:
    _ = settings
    return validate_js(js_code, allow_domains=allow_domains, use_node=True)


def run_frm_gate(
    frm_path: Path,
    *,
    expect_tables: list[str] | None = None,
    settings: Settings | None = None,
) -> dict[str, Any]:
    cfg = settings or Settings.load()
    # 若显式配置了外部 finereport-frm-developer 技能目录且脚本存在，则作为增强校验委托
    if cfg.frm_skill_dir:
        script = cfg.frm_skill_dir / "scripts" / "validate_frm.py"
        if script.is_file():
            env = dict(os.environ)
            env["PYTHONIOENCODING"] = "utf-8"
            args = [sys.executable, "-B", str(script), str(frm_path), "--json"]
            if expect_tables:
                args += ["--expect-tables", ",".join(expect_tables)]
            if shutil.which("node") is None:
                args.append("--no-node")
            proc = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", env=env)
            try:
                data = json.loads(proc.stdout)
                return {
                    "passed": proc.returncode == 0,
                    "builtin": False,
                    "detail": data,
                }
            except json.JSONDecodeError:
                return {
                    "passed": proc.returncode == 0,
                    "builtin": False,
                    "report": ((proc.stdout or "") + (proc.stderr or "")).strip(),
                }

    return validate_frm_file(frm_path)
