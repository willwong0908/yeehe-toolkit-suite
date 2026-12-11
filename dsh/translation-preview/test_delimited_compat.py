"""Cross-plugin regression checks with temporary local fixtures only."""
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[1]), str(HERE), str(HERE.parent / "preprocess")]

from classic import inspect as preprocess_inspect
from delimited_io import read_delimited
from memoq_export import export
from table_input import inspect
from term_extractor_app.ai_review.readers import DelimitedReader, physical_table_page
from term_extractor_app.core import read_source_records, scan_folder
from term_extractor_app.excel_streaming import source_table_rows


class DelimitedCompatibility(TestCase):
    def test_csv_literal_pipe_survives_preview_scan_and_export(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            src, dst = root / "dial.csv", root / "out.csv"
            raw = b"Ava | Ready\r\nKai | Wait\r\n"
            src.write_bytes(raw)
            values = ["Ava | Ready", "Kai | Wait"]
            page = physical_table_page(src, src.name, view="preview")
            self.assertEqual([r["values"] for r in page["tables"][0]["rows"]], [[v] for v in values])
            scope = {"sourceLanguages": ["en"], "targetLanguages": ["de"]}
            layouts = {"table": {"headerRow": 0, "dataStartRow": 1, "sourceCol": 1,
                "sourceLanguage": "en", "targets": [{"column": 2, "language": "de"}]}}
            records = inspect(src, {"bulk": True, "scope": scope, "columnHints": layouts})[0]["pending"]
            self.assertEqual([record["source"] for record in records], values)
            rows = [dict(record, sheet="table", translation=f"Deutsch {i}") for i, record in enumerate(records)]
            self.assertEqual(export(src, dst, {"fileName": src.name, "scope": scope, "columnHints": layouts,
                "rows": rows, "expected": rows})["written"], 2)
            self.assertEqual([record[0][0] for record in read_delimited(dst, dst.name)[0]], values)
            self.assertEqual(src.read_bytes(), raw)

    def test_legacy_and_shared_entry_points_agree_on_headers_and_physical_rows(self):
        for suffix, delim in (("csv", ","), ("csv", ";"), ("tsv", "\t"), ("psv", "|")):
            for encoding in ("utf-8", "utf-16"):
                with self.subTest(suffix=suffix, delimiter=delim, encoding=encoding), TemporaryDirectory() as folder:
                    root = Path(folder)
                    src = root / f"fixture.{suffix}"
                    src.write_bytes(f"ID{delim}Source\r\n\r\n001{delim}\"Line 1\r\nline 2\"\r\n002{delim}NA\r\n".encode(encoding))
                    cols = preprocess_inspect(root, src.name)["files"][0]["headers"]
                    self.assertEqual(cols, ["ID", "Source"])
                    self.assertEqual(scan_folder(folder).headers, cols)
                    preview = physical_table_page(src, src.name, view="preview")["tables"][0]
                    self.assertEqual([r["row"] for r in preview["rows"]], [1, 3, 4])
                    with source_table_rows(src, None) as (_, _, records):
                        self.assertEqual(list(records)[2][1], ["001", "Line 1\r\nline 2"])
                    reviewed = DelimitedReader().read(src, src.name)
                    self.assertTrue(any(b.metadata["row"] == 3 and "Line 1" in b.text for b in reviewed.blocks))
                    records, _ = read_source_records(folder, "csv", "Source", input_files=[str(src)])
                    self.assertEqual([(r.row_index, r.text) for r in records], [(3, "Line 1 line 2"), (4, "NA")])
