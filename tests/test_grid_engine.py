"""finereport-mcp v0.5.0 单元测试：Batch 1 语义校验/预览体检 + Batch 2 通用语义网格引擎。"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from finereport_mcp.config import Settings, resolve_viewlet_path  # noqa: E402
from finereport_mcp.grid_engine import (  # noqa: E402
    build_cpt_from_spec,
    edit_cpt_grid,
    inspect_grid,
)
from finereport_mcp.preview_client import (  # noqa: E402
    _analyze_csv_preview,
    _diagnose_error_page,
)
from finereport_mcp.server import fr_validate_template  # noqa: E402
from finereport_mcp.xml_engine import check_xml_semantics  # noqa: E402


class GridEngineAndBatch1Tests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.rep = self.base / "webapps" / "webroot" / "WEB-INF" / "reportlets"
        self.rep.mkdir(parents=True, exist_ok=True)
        self.logs = self.base / "logs"
        self.logs.mkdir(parents=True, exist_ok=True)
        self.settings = Settings(
            fr_home=self.base,
            reportlets_dir=self.rep,
            demo_db=None,
            base_url="http://localhost:8075/webroot/decision",
            frm_skill_dir=None,
            readonly_dsn="",
            fr_username="",
            fr_password="",
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_01_resolve_viewlet_tolerates_reportlets_prefix(self) -> None:
        tpl = self.rep / "demo" / "a.cpt"
        tpl.parent.mkdir(parents=True, exist_ok=True)
        tpl.write_text("<WorkBook/>", encoding="utf-8")

        resolved = resolve_viewlet_path("reportlets/demo/a.cpt", self.settings, must_exist=True)
        self.assertEqual(resolved, tpl.resolve())
        with self.assertRaises(ValueError):
            resolve_viewlet_path("reportlets/../../etc/passwd", self.settings, must_exist=False)

    def test_02_xml_semantics_c01_to_c04(self) -> None:
        bad_xml = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<WorkBook xmlVersion="20211223" releaseVersion="11.5.0">\n'
            "<Report name=\"s1\">\n"
            "<ColumnWidth><![CDATA[" + ",".join(["2743200"] * 14) + "]]></ColumnWidth>\n"
            "<CellElementList>\n"
            '<C c="0" r="0" cs="2" s="0"><O><![CDATA[A]]></O><Expand/></C>\n'
            '<C c="1" r="0" s="0"><O><![CDATA[Overlap]]></O><Expand left="Z99"/></C>\n'
            '<C c="0" r="1" s="0"><O><![CDATA[Link]]></O>'
            "<NameJavaScriptGroup>"
            '<NameJavaScript name="sub">'
            '<JavaScript class="com.fr.js.ReportletHyperlink">'
            '<ReportletName showPI="true"><![CDATA[/sub.cpt]]></ReportletName>\n\n'
            "</JavaScript>"
            "</NameJavaScript>"
            "</NameJavaScriptGroup>"
            "<Expand/></C>\n"
            "</CellElementList>\n"
            "<ReportAttrSet><ReportSettings><PaperSetting><PaperSize width=\"10000000\" height=\"42768000\"/></PaperSetting></ReportSettings></ReportAttrSet>\n"
            "</Report>\n"
            "</WorkBook>\n"
        )
        root = ET.fromstring(bad_xml)
        sem = check_xml_semantics(bad_xml, root, reportlets_dir=self.rep)
        self.assertFalse(sem["passed"])
        codes = {i["code"] for i in sem["issues"]}
        self.assertEqual(codes, {"C01", "C02", "C03", "C04"})

    def test_03_error_page_and_csv_diagnostics(self) -> None:
        (self.logs / "fanruan.log").write_text(
            "2026/12/14 15:54:21 ERROR [standard] Failed to read template: reportlets/SY01.cpt\n"
            "java.lang.IllegalStateException: current state must be StartElement\n"
            "at com.fr.js.ReportletHyperlink$1.readXML(ReportletHyperlink.java:401)\n",
            encoding="utf-8",
        )
        err_html = "<html><head><title>出错页面</title></head><body>非常抱歉，出错啦。 current state must be StartElement 详细信息</body></html>"
        diag = _diagnose_error_page(err_html, "SY01.cpt", self.settings)
        self.assertIsNotNone(diag)
        assert diag is not None
        self.assertIn("ReportletName", diag["fix_hint"])
        self.assertTrue(any("ReportletHyperlink" in line for line in diag["log_excerpt"]))

        # CSV error + duplicate subtotal detection
        bad_csv = "\n".join(
            [
                "楼层,品牌,销售,达成率",
                "B1,店1,100,#DIV/0!",
                ",小计：,100,100%",
                "B1,店2,200,100%",
                ",小计：,200,100%",
                "B1,店3,300,100%",
                ",小计：,300,100%",
                "B1,店4,400,100%",
                ",小计：,400,100%",
                "总计：,,1000,100%",
            ]
        )
        csv_sum = _analyze_csv_preview(bad_csv)
        self.assertEqual(len(csv_sum["error_cells"]), 1)
        self.assertEqual(csv_sum["error_cells"][0]["value"], "#DIV/0!")
        self.assertTrue(any("divideMode" in w for w in csv_sum["warnings"]))

    def test_04_build_cpt_inspect_grid_and_edit_grid(self) -> None:
        # Sub-report so C03 hyperlink target param validation also passes cleanly
        sub_spec = {
            "datasets": [
                {
                    "name": "ds1",
                    "database_name": "MALL",
                    "sql": "SELECT store_code, sales FROM t WHERE floor_code = '${floor_codes}'",
                    "params": [{"name": "floor_codes", "default": "B1"}],
                }
            ],
            "cells": [
                {"coord": "A1", "text": "店铺"},
                {"coord": "B1", "text": "销售"},
                {"coord": "A2", "ds_col": "ds1.store_code", "expand": "vertical"},
                {"coord": "B2", "ds_col": "ds1.sales", "expand": "vertical"},
            ],
        }
        sub_path = self.rep / "sub_target.cpt"
        sub_res = build_cpt_from_spec(sub_path, sub_spec, settings=self.settings)
        self.assertTrue(sub_res["ok"], sub_res)

        # Complex master report with header_tree, grouped rows, subtotals, param_panel, highlights, multi-menu hyperlinks
        master_spec = {
            "datasets": [
                {"name": "ds_proj", "database_name": "MALL", "sql": "SELECT project_code, project_name FROM dim_project WHERE project_code IS NOT NULL"},
                {
                    "name": "ds_main",
                    "database_name": "MALL",
                    "sql": "SELECT project_code, floor_code, sales, forecast_sales FROM fact_floor WHERE sale_date BETWEEN '${cur_start}' AND '${cur_end}' ${if(len(project_codes)==0,'','AND project_code IN (\"'+project_codes+'\")')}",
                    "params": [
                        {"name": "project_codes", "default": ""},
                        {"name": "cur_start", "default": "2026-12-01"},
                        {"name": "cur_end", "default": "2026-12-31"},
                    ],
                },
            ],
            "param_panel": {
                "rows": [
                    [
                        {"name": "project_codes", "label": "项目", "type": "combo_checkbox", "dataset": "ds_proj", "key_col": "project_code", "value_col": "project_name"},
                        {"name": "cur_start", "label": "起始日期", "type": "date", "default": "2026-12-01"},
                        {"name": "cur_end", "label": "结束日期", "type": "date", "default": "2026-12-31", "validate_after": "cur_start"},
                    ]
                ]
            },
            "header_tree": {
                "start_row": 1,
                "nodes": [
                    {"title": "项目", "width": 14},
                    {"title": "楼层", "width": 10},
                    {"title": "业绩指标", "bg": "#E6EDF7", "children": [{"title": "销售额", "width": 12}, {"title": "达成率", "width": 9}]},
                ],
            },
            "col_widths": {"E": 0},
            "cells": [
                {"coord": "A3:A4", "ds_col": "ds_main.project_code", "mode": "group", "expand": "vertical", "left_parent": "none", "style": {"bold": True}},
                {
                    "coord": "B3",
                    "ds_col": "ds_main.floor_code",
                    "mode": "list",
                    "expand": "vertical",
                    "left_parent": "A3",
                    "style": {"fg": "#1D4ED8", "underline": True},
                    "hyperlinks": [
                        {"name": "查看楼层明细", "reportlet": "/sub_target.cpt", "target": "_blank", "params": {"floor_codes": "=B3"}},
                        {"name": "弹窗查看明细", "reportlet": "/sub_target.cpt", "target": "_dialog", "params": {"floor_codes": "=B3"}},
                    ],
                },
                {"coord": "C3", "ds_col": "ds_main.sales", "mode": "list", "expand": "vertical", "left_parent": "B3", "style": {"align": "right", "format": "int"}},
                {
                    "coord": "D3",
                    "formula": "=IF(C3=0,0,C3/10000)",
                    "left_parent": "B3",
                    "style": {"align": "right", "format": "percent_1"},
                    "highlights": [{"op": "<", "value": 1, "fg": "#DC2626"}],
                },
                {"coord": "E3", "ds_col": "ds_main.project_code", "mode": "list", "expand": "vertical", "left_parent": "B3"},
                {"coord": "B4", "text": "合计：", "left_parent": "A3", "style": {"bold": True, "bg": "#DEDEDE"}},
                {"coord": "C4", "formula": "=SUM(C3)", "left_parent": "A3", "style": {"bold": True, "bg": "#DEDEDE", "align": "right", "format": "int"}},
                {"coord": "D4", "formula": "=IF(C4=0,0,1)", "left_parent": "A3", "style": {"bold": True, "bg": "#DEDEDE", "align": "right", "format": "percent_1"}},
                {"coord": "E4", "text": "", "left_parent": "A3"},
            ],
            "page": {"freeze": "C3", "auto_fit_paper": True},
        }
        master_path = self.rep / "master.cpt"
        res = build_cpt_from_spec(master_path, master_spec, settings=self.settings)
        self.assertTrue(res["ok"], res)
        self.assertTrue(res["semantics"]["passed"], res["semantics"])
        raw_xml = master_path.read_text(encoding="utf-8")
        self.assertNotIn("</ReportletName>\n\n", raw_xml)
        self.assertEqual(raw_xml.count('<JavaScript class="com.fr.js.ReportletHyperlink">'), 4)  # 2 links * 2 nested layers

        # inspect_grid
        grid = inspect_grid(master_path, row_start=1, row_end=5, col_start="A", col_end="E")
        self.assertEqual(grid["layout"]["freeze"], "C3")
        b3 = next(c for c in grid["cells"] if c["coord"] == "B3")
        self.assertEqual(b3["hyperlinks"], ["查看楼层明细", "弹窗查看明细"])
        a3 = next(c for c in grid["cells"] if c["coord"] == "A3")
        self.assertEqual(a3["mode"], "group")

        # edit_cpt_grid: insert_column at D (shifting D -> E and updating formulas/parents), attach_highlight, set_page_layout
        edited_path = self.rep / "master_v2.cpt"
        edit_res = edit_cpt_grid(
            master_path,
            edited_path,
            [
                {
                    "op": "insert_column",
                    "at_col": "D",
                    "width": 12,
                    "header": {"row": 2, "text": "日均", "style": {"bold": True, "bg": "#E6EDF7"}},
                    "detail": {"row": 3, "formula": "=C3/30", "left_parent": "B3", "style": {"align": "right", "format": "int"}},
                    "total": {"row": 4, "formula": "=C4/30", "left_parent": "A3", "style": {"bold": True, "bg": "#DEDEDE", "align": "right", "format": "int"}},
                },
                {"op": "set_page_layout", "freeze": "C3", "auto_fit_paper": True},
            ],
            settings=self.settings,
        )
        self.assertTrue(edit_res["ok"], edit_res)
        grid2 = inspect_grid(edited_path, row_start=1, row_end=5, col_start="A", col_end="F")
        d3 = next(c for c in grid2["cells"] if c["coord"] == "D3")
        e3 = next(c for c in grid2["cells"] if c["coord"] == "E3")
        self.assertEqual(d3["value"], "=C3/30")
        self.assertEqual(e3["kind"], "formula")  # old D3 shifted to E3

        # fr_validate_template compact vs verbose
        with patch.dict(os.environ, {"FR_HOME": str(self.base), "FR_REPORTLETS_DIR": str(self.rep)}):
            compact = fr_validate_template("master_v2.cpt")
            verbose = fr_validate_template("master_v2.cpt", verbose=True)
        self.assertTrue(compact["passed"], compact)
        self.assertIn("next_action", compact)
        self.assertNotIn("report", compact["sql_gates"][0])
        self.assertIn("report", verbose["sql_gates"][0])
        self.assertLess(len(json.dumps(compact, ensure_ascii=False)), len(json.dumps(verbose, ensure_ascii=False)))


if __name__ == "__main__":
    unittest.main()
