"""finereport-mcp 一键配置工具隔离单元测试（全部操作在临时目录，不触碰真实配置）。"""
from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from finereport_mcp.setup_cli import main


class SetupCliTests(unittest.TestCase):
    def test_01_non_interactive_env_and_backup_and_merge(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fr_home = root / "FineReport_11.0"
            rep = fr_home / "webapps" / "webroot" / "WEB-INF" / "reportlets"
            rep.mkdir(parents=True)
            env_file = root / ".env"
            env_file.write_text("FR_HOME=old_value\n", encoding="utf-8")

            cfg_path = root / "client" / "mcp_config.json"
            cfg_path.parent.mkdir(parents=True)
            cfg_path.write_text(
                json.dumps(
                    {"mcpServers": {"existing-server": {"command": "node", "args": ["srv.js"]}}},
                    indent=2,
                ),
                encoding="utf-8",
            )

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = main(
                    [
                        "--non-interactive",
                        "--fr-home",
                        str(fr_home),
                        "--env-file",
                        str(env_file),
                        "--python",
                        r"D:\envs\fr-mcp\python.exe",
                        "--config-path",
                        str(cfg_path),
                    ]
                )
            self.assertEqual(rc, 0)

            # 1) 验证 .env 生成且旧版被备份
            env_text = env_file.read_text(encoding="utf-8")
            self.assertIn(f"FR_HOME={fr_home}", env_text)
            baks = list((root / ".fr_mcp_backups").glob(".env.bak-*"))
            self.assertEqual(len(baks), 1)
            self.assertIn("old_value", baks[0].read_text(encoding="utf-8"))

            # 2) 验证 MCP JSON 保留原有 server 并写入 finereport（正确转义 Windows 路径）
            merged = json.loads(cfg_path.read_text(encoding="utf-8"))
            self.assertIn("existing-server", merged["mcpServers"])
            fr_entry = merged["mcpServers"]["finereport"]
            self.assertEqual(fr_entry["command"], r"D:\envs\fr-mcp\python.exe")
            self.assertEqual(fr_entry["args"], ["-B", "-m", "finereport_mcp.server"])
            self.assertEqual(fr_entry["env"]["FR_MCP_ENV_FILE"], str(env_file.resolve()))
            cfg_baks = list(cfg_path.parent.glob("mcp_config.json.bak-*"))
            self.assertEqual(len(cfg_baks), 1)

    def test_02_empty_file_and_corrupted_json_guard(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env_file = root / ".env"
            empty_cfg = root / "empty.json"
            empty_cfg.write_text("", encoding="utf-8")

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc_empty = main(
                    [
                        "--non-interactive",
                        "--env-file",
                        str(env_file),
                        "--python",
                        "python3",
                        "--config-path",
                        str(empty_cfg),
                    ]
                )
            self.assertEqual(rc_empty, 0)
            parsed = json.loads(empty_cfg.read_text(encoding="utf-8"))
            self.assertIn("finereport", parsed["mcpServers"])

            bad_cfg = root / "broken.json"
            bad_cfg.write_text("{ invalid json", encoding="utf-8")
            err_buf = io.StringIO()
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err_buf):
                rc_bad = main(
                    [
                        "--non-interactive",
                        "--env-file",
                        str(env_file),
                        "--python",
                        "python3",
                        "--config-path",
                        str(bad_cfg),
                    ]
                )
            self.assertEqual(rc_bad, 1)
            self.assertEqual(bad_cfg.read_text(encoding="utf-8"), "{ invalid json")

    def test_03_print_client_and_doctor_mode(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env_file = root / ".env"
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = main(
                    [
                        "--non-interactive",
                        "--env-file",
                        str(env_file),
                        "--python",
                        "python3",
                        "--clients",
                        "print",
                    ]
                )
            self.assertEqual(rc, 0)
            out = buf.getvalue()
            self.assertIn('"finereport"', out)
            self.assertIn("环境体检", out)

            doc_buf = io.StringIO()
            with contextlib.redirect_stdout(doc_buf):
                rc_doc = main(["--doctor", "--env-file", str(env_file)])
            self.assertEqual(rc_doc, 0)
            self.assertIn("内置门禁", doc_buf.getvalue())


if __name__ == "__main__":
    unittest.main()
