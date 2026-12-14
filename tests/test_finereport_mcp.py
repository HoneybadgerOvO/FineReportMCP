"""finereport-mcp 独立自包含单元测试（零本机 FineReport / 外部 Skill 依赖，可直接跑在 CI）。"""
from __future__ import annotations

import asyncio
import contextlib
import json
import os
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from finereport_mcp.config import Settings, resolve_viewlet_path
from finereport_mcp.db_probe import dry_run_sql, probe_database
from finereport_mcp.preview_client import clear_token_cache, preview_check
from finereport_mcp.server import (
    fr_clone_template,
    fr_create_cpt_from_sql,
    fr_db_dry_run,
    fr_db_probe,
    fr_env_status,
    fr_inspect_template,
    fr_list_templates,
    fr_patch_dataset_sql,
    fr_patch_js_event,
    fr_upsert_param,
    fr_validate_template,
    mcp,
)
from finereport_mcp.validators import validate_frm_file, validate_js, validate_sql
from finereport_mcp.xml_engine import check_hygiene, inspect_template

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"


class _SandboxEnvMixin:
    def _setup_sandbox(self) -> tuple[tempfile.TemporaryDirectory[str], Path, Path, Path]:
        tmp = tempfile.TemporaryDirectory()
        root = Path(tmp.name)
        reportlets = root / "reportlets"
        reportlets.mkdir(parents=True)
        db_path = root / "demo.db"
        with contextlib.closing(sqlite3.connect(db_path)) as conn:
            conn.execute(
                "CREATE TABLE sales (id INTEGER PRIMARY KEY, region TEXT, sale_date TEXT, amount REAL)"
            )
            conn.executemany(
                "INSERT INTO sales (region, sale_date, amount) VALUES (?, ?, ?)",
                [
                    ("华东", "2026-09-01", 120.5),
                    ("华东", "2026-09-02", 80.0),
                    ("华北", "2026-09-01", 95.0),
                ],
            )
            conn.commit()

        env_file = root / ".env"
        with env_file.open("w", encoding="utf-8", newline="\n") as f:
            f.write(
                f"FR_HOME=\n"
                f"FR_REPORTLETS_DIR={reportlets}\n"
                f"FR_DEMO_DB={db_path}\n"
                f"FR_BASE_URL=http://localhost:8075/webroot/decision\n"
            )
        shutil.copy2(FIXTURES_DIR / "sample.cpt", reportlets / "sample.cpt")
        shutil.copy2(FIXTURES_DIR / "sample.frm", reportlets / "sample.frm")
        return tmp, root, reportlets, env_file


class FineReportMcpUnitTests(unittest.TestCase, _SandboxEnvMixin):
    def setUp(self) -> None:
        self.tmp, self.root, self.reportlets, self.env_file = self._setup_sandbox()
        self._old_env = os.environ.get("FR_MCP_ENV_FILE")
        os.environ["FR_MCP_ENV_FILE"] = str(self.env_file)
        clear_token_cache()

    def tearDown(self) -> None:
        if self._old_env is None:
            os.environ.pop("FR_MCP_ENV_FILE", None)
        else:
            os.environ["FR_MCP_ENV_FILE"] = self._old_env
        self.tmp.cleanup()

    def test_01_builtin_validators(self) -> None:
        # SQL: 动态 ${if(...)}、writeback、proc、TOP/CTE ORDER BY
        dyn = validate_sql(
            "SELECT region, SUM(amount) AS amt FROM sales "
            "WHERE sale_date >= '${date_begin}' "
            "${if(len(region) == 0, \"\", \"AND region = '\" + region + \"'\")} "
            "GROUP BY region LIMIT 50",
            params=["date_begin", "region"],
        )
        self.assertTrue(dyn["passed"])
        self.assertIn("region", dyn["detected_params"])
        self.assertTrue(any(c["code"] == "S10" and c["level"] == "WARN" for c in dyn["checks"]))

        wb_ok = validate_sql("INSERT INTO t (id, amt) VALUES (${id}, ${amt});", mode="writeback", params=["id", "amt"])
        self.assertTrue(wb_ok["passed"])
        wb_bad = validate_sql("UPDATE t SET amt = ${amt};", mode="writeback", params=["amt"])
        self.assertFalse(wb_bad["passed"])

        proc_ok = validate_sql("BEGIN rpt_pkg.run('${d}', :cur); END;", mode="proc", params=["d"])
        self.assertTrue(proc_ok["passed"])

        cte_ok = validate_sql(
            "WITH d AS (SELECT DISTINCT region AS region FROM dim_region) "
            "SELECT TOP 100 d.region FROM d WHERE d.region <> '' ORDER BY d.region"
        )
        self.assertTrue(cte_ok["passed"])
        self.assertTrue(any(c["code"] == "S04" and c["level"] == "PASS" for c in cte_ok["checks"]))

        # JS: J03/J05/J09/J10/J11
        js_res = validate_js(
            "// 事件类型：点击 | 位置：frm 决策报表\n"
            "var u = 'http://localhost:8075/webroot/decision';\n"
            "var v = FR.remoteEvaluate('=SUM(A1)');\n"
            "var el = document.querySelector('[widgetname=\"chart0\"]');\n"
            "contentPane.verifyAndWriteReport(); // console.log(1)\n",
            use_node=False,
        )
        by_code = {c["code"]: c["level"] for c in js_res["checks"]}
        self.assertEqual(by_code["J03"], "PASS")
        self.assertEqual(by_code["J05"], "WARN")
        self.assertEqual(by_code["J09"], "PASS")
        self.assertEqual(by_code["J10"], "PASS")
        self.assertEqual(by_code["J11"], "WARN")

        # FRM: 合法 sample.frm 与 CRLF 污染拦截
        frm_ok = validate_frm_file(self.reportlets / "sample.frm")
        self.assertTrue(frm_ok["passed"])
        bad_frm = self.reportlets / "bad.frm"
        bad_frm.write_bytes(b"<?xml version=\"1.0\"?>\r\n<Form/>\r\n")
        frm_bad = validate_frm_file(bad_frm)
        self.assertFalse(frm_bad["passed"])

    def test_02_env_list_inspect_and_path_guard(self) -> None:
        status = fr_env_status()
        self.assertTrue(status["reportlets_exists"])
        self.assertTrue(status["demo_db_exists"])
        self.assertTrue(status["gates"]["builtin_validators"])

        listed = fr_list_templates()
        self.assertEqual(listed["count"], 2)
        info_cpt = fr_inspect_template("sample.cpt")
        self.assertEqual(info_cpt["template_kind"], "cpt")
        self.assertEqual(info_cpt["param_consistency"]["sql_params"], ["region"])

        cfg = Settings.load()
        with self.assertRaises(ValueError):
            resolve_viewlet_path("../../Windows/win.ini", cfg)
        with self.assertRaises(ValueError):
            resolve_viewlet_path("C:/Windows/win.ini", cfg)

    def test_03_clone_patch_and_validate_templates(self) -> None:
        cloned = fr_clone_template("sample.cpt", "sub/sample_copy.cpt")
        self.assertEqual(cloned["target_viewlet"], "sub/sample_copy.cpt")
        with self.assertRaises(FileExistsError):
            fr_clone_template("sample.cpt", "sub/sample_copy.cpt")

        blocked_sql = fr_patch_dataset_sql("sample.cpt", "ds1", "SELECT * FROM sales")
        self.assertFalse(blocked_sql["ok"])
        self.assertTrue(blocked_sql["blocked_by_gate"])

        patched_sql = fr_patch_dataset_sql(
            "sample.cpt",
            "ds1",
            "SELECT region, SUM(amount) AS amt FROM sales WHERE region = '${region}' GROUP BY region LIMIT 50",
            params=["region"],
        )
        self.assertTrue(patched_sql["ok"])
        self.assertEqual(patched_sql["output_viewlet"], "sample_v2.cpt")
        self.assertTrue(check_hygiene((self.reportlets / "sample_v2.cpt").read_bytes())["healthy"])

        blocked_js = fr_patch_js_event("sample.cpt", "region", "stopedit", "eval('1');")
        self.assertFalse(blocked_js["ok"])

        patched_js = fr_patch_js_event(
            "sample.cpt",
            "region",
            "stopedit",
            'if (!this.getValue()) { FR.Msg.toast("请选择地区"); }',
        )
        self.assertTrue(patched_js["ok"])
        self.assertEqual(patched_js["output_viewlet"], "sample_v3.cpt")

        val_cpt = fr_validate_template("sample_v3.cpt")
        self.assertTrue(val_cpt["passed"])
        val_frm = fr_validate_template("sample.frm")
        self.assertTrue(val_frm["passed"])

        # 无既有 <Listener> 时自动插入新事件
        inserted_js = fr_patch_js_event(
            "sample_v3.cpt",
            "region",
            "afterinit",
            'if (!this.getValue()) { this.setValue("华东"); }',
        )
        self.assertTrue(inserted_js["ok"])
        self.assertEqual(inserted_js["patch"]["action"], "inserted")
        self.assertTrue(fr_validate_template("sample_v4.cpt")["passed"])

    def test_04_create_cpt_from_sql_and_upsert_param(self) -> None:
        # 1) 拦截 SELECT *
        bad = fr_create_cpt_from_sql(
            output_viewlet="gen_bad.cpt",
            sql="SELECT * FROM sales",
            columns=["region", "amount"],
        )
        self.assertFalse(bad["ok"])
        self.assertFalse((self.reportlets / "gen_bad.cpt").exists())

        # 2) 从零生成带参数与表头的 .cpt
        created = fr_create_cpt_from_sql(
            output_viewlet="sales_summary.cpt",
            sql=(
                "SELECT region, SUM(amount) AS total_amt FROM sales "
                "WHERE sale_date >= '${date_begin}' "
                "AND ('${region}' = '' OR region = '${region}') "
                "GROUP BY region ORDER BY region LIMIT 100"
            ),
            columns=["region", "total_amt"],
            column_labels={"region": "地区", "total_amt": "销售总额"},
            title="销售汇总表",
            params=[
                {"name": "date_begin", "default": "2026-09-01", "widget_type": "date", "label": "开始日期"},
                {"name": "region", "default": "华东", "widget_type": "combo", "label": "地区"},
            ],
        )
        self.assertTrue(created["ok"])
        gen_path = self.reportlets / "sales_summary.cpt"
        self.assertTrue(gen_path.is_file())
        self.assertTrue(check_hygiene(gen_path.read_bytes())["healthy"])
        val_gen = fr_validate_template("sales_summary.cpt")
        self.assertTrue(val_gen["passed"])
        self.assertEqual(val_gen["param_consistency"]["sql_params_missing_widget"], [])

        # 3) upsert_param：更新已有参数默认值 + 新增参数
        upd = fr_upsert_param(
            "sales_summary.cpt",
            "region",
            default_value="华北",
            widget_type="combo",
        )
        self.assertTrue(upd["ok"])
        self.assertEqual(upd["output_viewlet"], "sales_summary_v2.cpt")
        self.assertEqual(upd["param_sync"]["template_param_action"], "updated")
        self.assertEqual(upd["param_sync"]["widget_action"], "updated")

        ins = fr_upsert_param(
            "sales_summary_v2.cpt",
            "org_code",
            default_value="ALL",
            dataset_name="ds1",
            widget_type="text",
            label="组织",
        )
        self.assertTrue(ins["ok"])
        self.assertEqual(ins["output_viewlet"], "sales_summary_v3.cpt")
        self.assertEqual(ins["param_sync"]["template_param_action"], "inserted")
        self.assertEqual(ins["param_sync"]["widget_action"], "inserted")
        v3_info = inspect_template(self.reportlets / "sales_summary_v3.cpt")
        self.assertIn("org_code", v3_info["param_consistency"]["parameter_panel_widgets"])
        self.assertIn("org_code", v3_info["param_consistency"]["dataset_declared_params"])

    def test_05_db_probe_and_dry_run(self) -> None:
        tables = fr_db_probe(dialect="sqlite", action="tables")
        self.assertEqual(tables["rows"][0]["table_name"], "sales")
        self.assertEqual(tables["rows"][0]["exact_rows"], 3)

        prof = fr_db_probe(
            dialect="sqlite",
            action="profile",
            table="sales",
            date_column="sale_date",
            probe_start="2026-09-01",
            probe_end="2026-09-02",
        )
        self.assertEqual(prof["date_range"]["cnt"], 2)

        dry = fr_db_dry_run(
            sql="SELECT region, amount FROM sales WHERE region = '${region}' ORDER BY amount DESC",
            params={"region": "华东"},
            limit=10,
        )
        self.assertEqual(dry["row_count"], 2)

        with self.assertRaises(ValueError):
            dry_run_sql("DROP TABLE sales", settings=Settings.load())
        with self.assertRaises(ValueError):
            dry_run_sql("DELETE FROM sales WHERE id = 1", settings=Settings.load())

        pg = probe_database(dialect="postgresql", action="tables", schema="public", settings=Settings.load())
        self.assertEqual(pg["mode"], "degraded_sql")
        self.assertIn("information_schema.tables", pg["sql"])

    def test_06_preview_token_login_and_401_retry(self) -> None:
        import urllib.error

        with self.env_file.open("a", encoding="utf-8", newline="\n") as env_patch:
            env_patch.write("FR_USERNAME=svc_reader\nFR_PASSWORD=demo_secret\n")

        calls: list[tuple[str, dict[str, str]]] = []

        class _FakeResp:
            def __init__(self, status: int, url: str, body: bytes) -> None:
                self.status = status
                self._url = url
                self._body = body

            def geturl(self) -> str:
                return self._url

            def read(self) -> bytes:
                return self._body

            def __enter__(self) -> "_FakeResp":
                return self

            def __exit__(self, *args: object) -> None:
                return None

        # 场景 A：11.0 POST /login 返回 accessToken，通过请求头 fine_auth_token 鉴权并在 401 时重取一次
        token_seq = iter(["tok_1", "tok_2"])
        fetch_seq = iter(
            [
                (401, "http://localhost:8075/webroot/decision/view/report", b"Unauthorized"),
                (200, "http://localhost:8075/webroot/decision/view/report", b'[{"region":"\\u534e\\u4e1c"}]'),
            ]
        )

        def fake_urlopen(req: object, timeout: float = 10) -> _FakeResp:
            full_url = getattr(req, "full_url", "")
            hdrs = dict(getattr(req, "headers", {}))
            calls.append((full_url, hdrs))
            if full_url.endswith("/login"):
                tok = next(token_seq)
                payload = json.dumps({"data": {"accessToken": tok, "validity": -1}}).encode("utf-8")
                return _FakeResp(200, full_url, payload)
            st, final_u, body = next(fetch_seq)
            return _FakeResp(st, final_u, body)

        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            res = preview_check("sample.cpt", fmt="json")

        self.assertTrue(res["ok"])
        self.assertEqual(res["auth_mode"], "login_token")
        self.assertEqual(res["row_count"], 1)
        self.assertNotIn("tok_1", res["url"])
        self.assertNotIn("tok_2", res["url"])
        self.assertEqual(sum(1 for u, _ in calls if u.endswith("/login")), 2)
        view_hdrs = [h for u, h in calls if "/view/report" in u]
        self.assertIn("fine_auth_token=tok_2", view_hdrs[-1].get("Cookie", ""))

        # 场景 B：/login 返回 404 时回退 /token/login
        clear_token_cache()
        fb_calls: list[str] = []

        def fake_fallback(req: object, timeout: float = 10) -> _FakeResp:
            full_url = getattr(req, "full_url", "")
            fb_calls.append(full_url)
            if full_url.endswith("/token/login"):
                return _FakeResp(
                    200,
                    full_url,
                    json.dumps({"data": {"access_token": "tok_fb", "expires_in": 3600}}).encode("utf-8"),
                )
            if full_url.endswith("/login"):
                raise urllib.error.HTTPError(full_url, 404, "Not Found", {}, None)
            return _FakeResp(200, full_url, b"<html><body>OK</body></html>")

        with mock.patch("urllib.request.urlopen", side_effect=fake_fallback):
            res_fb = preview_check("sample.cpt", fmt="html")

        self.assertTrue(res_fb["ok"])
        self.assertTrue(any(u.endswith("/token/login") for u in fb_calls))

    def test_07_fastmcp_server_registration(self) -> None:
        tools = asyncio.run(mcp.list_tools())
        resources = asyncio.run(mcp.list_resources())
        self.assertEqual(len(tools), 16)
        self.assertEqual(len(resources), 2)
        self.assertEqual(
            {t.name for t in tools},
            {
                "fr_env_status",
                "fr_list_templates",
                "fr_inspect_template",
                "fr_inspect_grid",
                "fr_clone_template",
                "fr_patch_dataset_sql",
                "fr_patch_js_event",
                "fr_create_cpt_from_sql",
                "fr_build_cpt",
                "fr_edit_cpt_grid",
                "fr_upsert_param",
                "fr_validate_template",
                "fr_db_probe",
                "fr_db_dry_run",
                "fr_preview_check",
                "fr_preview_screenshot",
            },
        )


if __name__ == "__main__":
    unittest.main()
