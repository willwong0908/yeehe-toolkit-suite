"""动态表头/正文起始行回归测试（H2b）。

覆盖 excel_reader 在表头不在第一行时的读取能力，同时确认缺省行为与历史一致。
"""
import tempfile
import unittest
from pathlib import Path

from openpyxl import Workbook, load_workbook

from term_extractor_app.ai_review.excel_reader import (
    _normalize_layout,
    read_excel_headers,
    read_excel_items,
    read_excel_items_by_mapping,
)


def _make_offset_workbook(path: Path) -> None:
    """第1行大标题、第2行空、第3行表头、第4行起正文。"""
    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "Sheet1"
    ws.append(["这是一个大标题，占第一行"])
    ws.append([None])
    ws.append(["原文", "译文", "备注"])
    ws.append(["hello", "你好", "x"])
    ws.append(["world", "世界", ""])
    wb.save(path)


class DynamicHeaderLayoutTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.path = Path(self._tmp.name) / "offset_header.xlsx"
        _make_offset_workbook(self.path)

    def tearDown(self):
        self._tmp.cleanup()

    def test_default_layout_keeps_legacy_behaviour(self):
        meta = read_excel_headers(self.path)
        self.assertEqual((meta["header_row"], meta["data_start_row"]), (1, 2))
        # 默认假定首行表头，读到的是标题而非真实表头
        self.assertIn("这是一个大标题，占第一行", meta["headers_by_sheet"]["Sheet1"])

    def test_explicit_header_row_detects_real_headers(self):
        meta = read_excel_headers(self.path, header_row=3, data_start_row=4)
        heads = meta["headers_by_sheet"]["Sheet1"]
        self.assertIn("原文", heads)
        self.assertIn("译文", heads)
        self.assertEqual(meta["header_row"], 3)
        self.assertEqual(meta["data_start_row"], 4)

    def test_read_items_with_dynamic_layout(self):
        items = read_excel_items(
            self.path, "原文", "译文", self.path.name, header_row=3, data_start_row=4
        )
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0]["source_text"], "hello")
        self.assertEqual(items[0]["target_text"], "你好")
        self.assertEqual(items[0]["row_number"], 4)

    def test_read_items_by_mapping_uses_sheet_layout(self):
        mapping = {
            "sheets": [
                {
                    "sheet_name": "Sheet1",
                    "header_row": 3,
                    "data_start_row": 4,
                    "mappings": [
                        {"source_column": 0, "target_column": 1, "info_columns": []}
                    ],
                }
            ]
        }
        items = read_excel_items_by_mapping(self.path, mapping, self.path.name)
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0]["source_text"], "hello")
        self.assertEqual(items[0]["row_number"], 4)

    def test_headerless_layout(self):
        meta = read_excel_headers(self.path, header_row=0, data_start_row=1)
        self.assertEqual(meta["header_row"], 0)

    def test_layout_validation(self):
        with self.assertRaises(ValueError):
            _normalize_layout(-1, 2)
        with self.assertRaises(ValueError):
            _normalize_layout(3, 2)  # 正文起始早于/等于表头
        with self.assertRaises(ValueError):
            _normalize_layout(0, 0)

    def test_sheet_header_alone_derives_its_own_data_start(self):
        wb = load_workbook(self.path)
        regular = wb.create_sheet("Regular")
        regular.append(["Source", "Target"])
        regular.append(["skip this note", "skip"])
        regular.append(["one", "一"])
        wb.save(self.path)
        wb.close()
        pairs = [{"source_column": 0, "target_column": 1}]
        mapping = {
            "header_row": 1, "data_start_row": 3,
            "sheets": [
                {"sheet_name": "Regular", "mappings": pairs},
                {"sheet_name": "Sheet1", "header_row": 3, "mappings": pairs},
            ],
        }
        items = read_excel_items_by_mapping(self.path, mapping, self.path.name)
        self.assertEqual(
            [(item["sheet_name"], item["row_number"], item["source_text"]) for item in items],
            [("Regular", 3, "one"), ("Sheet1", 4, "hello"), ("Sheet1", 5, "world")],
        )

    def test_headerless_defaults_to_first_row(self):
        wb = Workbook()
        wb.active.title = "NoHeader"
        wb.active.append(["first", "第一"])
        wb.active.append(["second", "第二"])
        wb.save(self.path)
        wb.close()
        meta = read_excel_headers(self.path, header_row=0)
        self.assertEqual((meta["header_row"], meta["data_start_row"]), (0, 1))
        mapping = {
            "header_row": 0,
            "sheets": [{"sheet_name": "NoHeader", "mappings": [
                {"source_column": 0, "target_column": 1}
            ]}],
        }
        items = read_excel_items_by_mapping(self.path, mapping, self.path.name)
        self.assertEqual([item["source_text"] for item in items], ["first", "second"])
        with self.assertRaisesRegex(ValueError, "按列位置"):
            read_excel_items(self.path, "A", "B", self.path.name, header_row=0)

    def test_non_integer_layout_values_are_rejected(self):
        for invalid in (False, True, 2.5, "3"):
            with self.subTest(invalid=invalid):
                with self.assertRaisesRegex(ValueError, "整数"):
                    _normalize_layout(invalid, None)
                with self.assertRaisesRegex(ValueError, "整数"):
                    _normalize_layout(None, invalid)


if __name__ == "__main__":
    unittest.main()

