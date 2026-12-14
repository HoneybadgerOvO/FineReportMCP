"""GUI 配置器与统一入口测试（全量隔离于 TemporaryDirectory，不触碰真实用户配置）。"""
from __future__ import annotations

import contextlib
import io
import json
import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from unittest import mock

from finereport_mcp import app_entry
from finereport_mcp.config import PROJECT_ROOT, default_env_path, get_app_root
from finereport_mcp.setup_cli import _build_mcp_entry, apply_setup_config
from finereport_mcp.setup_gui import SetupGuiApp


class SetupGuiTests(unittest.TestCase):
    def test_01_build_mcp_entry_exe_vs_python(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env_file = Path(tmp) / ".env"
            exe_entry = _build_mcp_entry(
                "",
                env_file,
                "http://localhost:8075/webroot/decision",
                server_exe=r"D:\tools\FineReport-MCP.exe",
            )
            self.assertEqual(exe_entry["command"], r"D:\tools\FineReport-MCP.exe")
            self.assertEqual(exe_entry["args"], ["--serve"])
            self.assertEqual(exe_entry["env"]["FR_MCP_ENV_FILE"], str(env_file.resolve()))

            py_entry = _build_mcp_entry(
                r"D:\envs\fr-mcp\python.exe",
                env_file,
                "http://localhost:8075/webroot/decision",
            )
            self.assertEqual(py_entry["command"], r"D:\envs\fr-mcp\python.exe")
            self.assertEqual(py_entry["args"], ["-B", "-m", "finereport_mcp.server"])

    def test_02_apply_setup_config_server_exe_and_client_merge(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env_file = root / ".env"
            fake_home = root / "home"
            ag_cfg = fake_home / ".gemini" / "config" / "mcp_config.json"
            ag_cfg.parent.mkdir(parents=True)
            ag_cfg.write_text('{"mcpServers": {"other": {"command": "x"}}}', encoding="utf-8")

            with mock.patch("pathlib.Path.home", return_value=fake_home):
                result = apply_setup_config(
                    env_path=env_file,
                    fr_home=str(root / "FR_11"),
                    reportlets_dir=str(root / "FR_11" / "webapps" / "webroot" / "WEB-INF" / "reportlets"),
                    demo_db=str(root / "FR_11" / "webapps" / "webroot" / "help" / "FRDemo.db"),
                    base_url="http://localhost:8075/webroot/decision/",
                    username="alice",
                    password="secret",
                    readonly_dsn="",
                    frm_skill_dir="",
                    clients=["antigravity", "workbuddy"],
                    server_exe=str(root / "FineReport-MCP.exe"),
                )

            self.assertEqual(result["errors"], [])
            self.assertEqual(len(result["merged"]), 2)
            self.assertIn("FR_PASSWORD=secret", env_file.read_text(encoding="utf-8"))

            ag_data = json.loads(ag_cfg.read_text(encoding="utf-8"))
            self.assertIn("other", ag_data["mcpServers"])
            self.assertEqual(ag_data["mcpServers"]["finereport"]["args"], ["--serve"])

            wb_cfg = fake_home / ".workbuddy" / "mcp.json"
            self.assertTrue(wb_cfg.is_file())
            wb_data = json.loads(wb_cfg.read_text(encoding="utf-8"))
            self.assertEqual(
                wb_data["mcpServers"]["finereport"]["command"],
                str(root / "FineReport-MCP.exe"),
            )

    def test_03_app_entry_doctor_dispatch_and_frozen_root(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env_file = root / ".env"
            env_file.write_text("FR_BASE_URL=http://localhost:8075/webroot/decision\n", encoding="utf-8")

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = app_entry.main(["--doctor", "--env-file", str(env_file)])
            self.assertEqual(rc, 0)
            self.assertIn("FineReport MCP 环境体检", buf.getvalue())

            fake_exe = root / "dist" / "FineReport-MCP.exe"
            with mock.patch("sys.frozen", True, create=True), mock.patch(
                "sys.executable", str(fake_exe)
            ), mock.patch.dict("os.environ", {"FR_MCP_ENV_FILE": ""}, clear=False):
                self.assertEqual(get_app_root(), fake_exe.resolve().parent)
                self.assertEqual(default_env_path(), fake_exe.resolve().parent / ".env")

        self.assertEqual(get_app_root(), PROJECT_ROOT)

    def test_04_gui_app_smoke_and_snippet(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env_file = root / ".env"
            fr_home = root / "FineReport_11.0"
            (fr_home / "webapps" / "webroot" / "WEB-INF" / "reportlets").mkdir(parents=True)
            env_file.write_text(f"FR_HOME={fr_home}\n", encoding="utf-8")

            try:
                tk_root = tk.Tk()
                tk_root.withdraw()
            except tk.TclError as exc:
                self.skipTest(f"当前环境无图形显示服务，跳过 Tk 实例冒烟测试: {exc}")
                return

            try:
                app = SetupGuiApp(
                    tk_root,
                    env_path=env_file,
                    server_exe=str(root / "FineReport-MCP.exe"),
                )
                snippet = json.loads(app.build_current_snippet())
                entry = snippet["mcpServers"]["finereport"]
                self.assertEqual(entry["command"], str(root / "FineReport-MCP.exe"))
                self.assertEqual(entry["args"], ["--serve"])
                self.assertEqual(entry["env"]["FR_MCP_ENV_FILE"], str(env_file.resolve()))
                self.assertIn("模板目录 (OK)", app.var_path_status.get())
            finally:
                tk_root.destroy()


if __name__ == "__main__":
    unittest.main()
