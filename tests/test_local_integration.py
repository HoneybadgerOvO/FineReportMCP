"""可选：针对本机已安装 FineReport 11.x 与 FRDemo.db 的只读集成测试（CI 环境自动跳过）。"""
from __future__ import annotations

import json
import os
import unittest

from finereport_mcp.config import PROJECT_ROOT, Settings, read_finedb_datasources
from finereport_mcp.server import (
    fr_db_dry_run,
    fr_db_probe,
    fr_env_status,
    fr_inspect_template,
    fr_list_templates,
    fr_validate_template,
)


def _has_local_finereport() -> bool:
    if os.environ.get("FR_MCP_ENV_FILE"):
        return False
    env_path = PROJECT_ROOT / ".env"
    if not env_path.is_file():
        return False
    cfg = Settings.load(env_path)
    return bool(
        cfg.reportlets_dir
        and (cfg.reportlets_dir / "demo" / "analytics" / "financial" / "应收应付账款图表联动.cpt").is_file()
        and cfg.demo_db
        and cfg.demo_db.is_file()
    )


@unittest.skipUnless(_has_local_finereport(), "未检测到本地 .env 中的 FineReport 11.x 安装环境，跳过集成测试")
class LocalFineReport11IntegrationTests(unittest.TestCase):
    def test_real_finedb_and_templates(self) -> None:
        status = fr_env_status()
        self.assertTrue(status["fr_home_exists"])
        self.assertTrue(status["reportlets_exists"])
        self.assertTrue(status["demo_db_exists"])

        ds = read_finedb_datasources(Settings.load())
        self.assertIn("FRDemo", [d["name"] for d in ds])
        self.assertNotIn("password", json.dumps(ds, ensure_ascii=False).lower())

        listed = fr_list_templates(subdir="demo/analytics/financial", ext="cpt", limit=20)
        self.assertGreater(listed["count"], 0)

        info = fr_inspect_template("demo/analytics/financial/应收应付账款图表联动.cpt")
        self.assertEqual(len(info["datasets"]), 4)
        self.assertIn("leixing", info["param_consistency"]["sql_params"])

        info2 = fr_inspect_template("demo/analytics/financial/在线切换统计维度.cpt")
        self.assertTrue(any(e["widget"] == "jian21" and e["event"] == "stopedit" for e in info2["js_events"]))

        val = fr_validate_template("demo/analytics/financial/应收应付账款图表联动.cpt")
        self.assertTrue(val["hygiene"]["healthy"])

    def test_real_frdemo_db_readonly(self) -> None:
        tables = fr_db_probe(dialect="sqlite", action="tables")
        self.assertIn("应收应付", [r["table_name"] for r in tables["rows"]])

        dry = fr_db_dry_run(
            sql="SELECT 客户名称, 金额 FROM 应收应付 WHERE 类型标注 = '${leixing}' ORDER BY 金额 DESC",
            params={"leixing": "1"},
            limit=5,
        )
        self.assertEqual(dry["row_count"], 5)


if __name__ == "__main__":
    unittest.main()
