import os
import tempfile
import unittest
from pathlib import Path

from openpyxl import Workbook, load_workbook

from term_extractor_app.diff_excel import (
    CompareMeta,
    apply_highlight_to_records,
    apply_highlight_from_cache,
    compare_excel_files,
    compare_paths,
    export_cached_diff_records,
    export_diff_records,
    read_cached_diff_preview,
    run_compare_to_cache,
)


def create_sample_workbook(path: str, value_b2: str, value_c3: str) -> None:
    workbook = Workbook()
    worksheet = workbook.active
    worksheet.title = "Main"
    worksheet["A1"] = "ID"
    worksheet["B1"] = "Text"
    worksheet["C1"] = "Comment"
    worksheet["A2"] = 1
    worksheet["B2"] = value_b2
    worksheet["C2"] = "same"
    worksheet["A3"] = 2
    worksheet["B3"] = "same"
    worksheet["C3"] = value_c3
    workbook.save(path)
    workbook.close()


class DiffExcelTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.path_a = os.path.join(self.temp_dir.name, "a.xlsx")
        self.path_b = os.path.join(self.temp_dir.name, "b.xlsx")
        create_sample_workbook(self.path_a, "Alpha", "Old note")
        create_sample_workbook(self.path_b, "Beta", "New note")

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_compare_excel_files_returns_expected_cells(self) -> None:
        diffs = compare_excel_files(self.path_a, self.path_b)
        addresses = sorted(diff.cell_address for diff in diffs)
        self.assertEqual(addresses, ["B2", "C3"])

    def test_compare_paths_directory_mode_matches_same_name_files(self) -> None:
        dir_a = os.path.join(self.temp_dir.name, "dir_a")
        dir_b = os.path.join(self.temp_dir.name, "dir_b")
        os.makedirs(dir_a, exist_ok=True)
        os.makedirs(dir_b, exist_ok=True)
        file_a = os.path.join(dir_a, "same.xlsx")
        file_b = os.path.join(dir_b, "same.xlsx")
        create_sample_workbook(file_a, "One", "Same")
        create_sample_workbook(file_b, "Two", "Same")

        diffs, meta = compare_paths(dir_a, dir_b)

        self.assertEqual(len(diffs), 1)
        self.assertEqual(diffs[0].cell_address, "B2")
        self.assertEqual(meta.mode_label, "目录对目录")
        self.assertEqual(meta.matched_pairs, 1)

    def test_compare_paths_rejects_paths_without_a_pair(self) -> None:
        empty_a = os.path.join(self.temp_dir.name, "empty_a")
        empty_b = os.path.join(self.temp_dir.name, "empty_b")
        os.makedirs(empty_a, exist_ok=True)
        os.makedirs(empty_b, exist_ok=True)
        with self.assertRaisesRegex(ValueError, "未找到可配对"):
            run_compare_to_cache(empty_a, empty_b)

    def test_apply_highlight_to_records_marks_target_workbook(self) -> None:
        diffs = compare_excel_files(self.path_a, self.path_b)
        changed_cells, workbook_count = apply_highlight_to_records(diffs, "A", "#FFD966")

        self.assertEqual(changed_cells, 2)
        self.assertEqual(workbook_count, 1)

        workbook = load_workbook(self.path_a)
        try:
            worksheet = workbook["Main"]
            self.assertTrue((worksheet["B2"].fill.start_color.rgb or "").endswith("FFD966"))
            self.assertTrue((worksheet["C3"].fill.start_color.rgb or "").endswith("FFD966"))
        finally:
            workbook.close()

    def test_export_diff_records_writes_result_file(self) -> None:
        diffs = compare_excel_files(self.path_a, self.path_b)
        output_path = os.path.join(self.temp_dir.name, "diff_output.xlsx")

        result = export_diff_records(diffs, output_path)

        self.assertEqual(result["diff_count"], 2)
        self.assertTrue(os.path.exists(output_path))

        workbook = load_workbook(output_path)
        try:
            worksheet = workbook["差异列表"]
            self.assertEqual(worksheet["A2"].value, "a.xlsx")
            self.assertEqual(worksheet["D2"].value, "B2")
            self.assertEqual(worksheet["E2"].value, "Alpha")
            self.assertEqual(worksheet["F2"].value, "Beta")
        finally:
            workbook.close()

    def test_run_compare_to_cache_limits_preview_and_preserves_total(self) -> None:
        result = run_compare_to_cache(self.path_a, self.path_b, preview_limit=1)

        self.assertEqual(result["total_count"], 2)
        self.assertEqual(len(result["preview_records"]), 1)
        self.assertTrue(result["preview_truncated"])
        self.assertTrue(os.path.exists(result["cache_file"]))

        preview = read_cached_diff_preview(result["cache_file"], limit=5)
        self.assertEqual(preview["matched_count"], 2)
        self.assertEqual(len(preview["records"]), 2)

        second_page = read_cached_diff_preview(result["cache_file"], limit=1, offset=1)
        self.assertEqual(second_page["offset"], 1)
        self.assertEqual(len(second_page["records"]), 1)
        self.assertEqual(second_page["records"][0]["cell_address"], "C3")

    def test_export_and_highlight_from_cache_work_with_query(self) -> None:
        result = run_compare_to_cache(self.path_a, self.path_b, preview_limit=10)
        output_path = os.path.join(self.temp_dir.name, "diff_filtered.xlsx")

        exported = export_cached_diff_records(result["cache_file"], output_path, query="old note")
        self.assertEqual(exported["diff_count"], 1)
        self.assertTrue(os.path.exists(output_path))

        changed_cells, workbook_count = apply_highlight_from_cache(result["cache_file"], "A", "#9DC3E6", query="old note")
        self.assertEqual(changed_cells, 1)
        self.assertEqual(workbook_count, 1)

        workbook = load_workbook(self.path_a)
        try:
            worksheet = workbook["Main"]
            self.assertTrue((worksheet["C3"].fill.start_color.rgb or "").endswith("9DC3E6"))
            self.assertFalse((worksheet["B2"].fill.start_color.rgb or "").endswith("9DC3E6"))
        finally:
            workbook.close()

    def test_position_pairs_reordered_renamed_and_added_sheets_with_real_coordinates(self):
        a, b = Workbook(), Workbook()
        a.active.title = "Old"
        a.active["A1"] = "=1+1"
        a.create_sheet("Common")["A1"] = "unchanged"
        b.active.title = "Common"
        b.active["A1"] = "unchanged"
        b.create_sheet("New")["A1"] = "=1+2"
        b.create_sheet("Added")["B3"] = "new"
        b.create_sheet("Empty added")
        a.save(self.path_a)
        b.save(self.path_b)
        a.close()
        b.close()
        result = run_compare_to_cache(self.path_a, self.path_b)
        records = read_cached_diff_preview(result["cache_file"], limit=20)["records"]
        self.assertEqual([(r["sheet_a"],r["sheet_b"],r["cell_address_a"],r["cell_address_b"])
                          for r in records if r["diff_kind"]=="cell"], [("Old","New","A1","A1"),("","Added","","B3")])
        self.assertEqual([(r["sheet_a"],r["sheet_b"]) for r in records if r["diff_kind"]=="sheet"],
                         [("Old","New"),("","Added"),("","Empty added")])
        self.assertEqual(apply_highlight_from_cache(result["cache_file"], "A", "#FFD966"), (1,1))
        self.assertEqual(apply_highlight_from_cache(result["cache_file"], "B", "#FFD966"), (2,1))
        output = os.path.join(self.temp_dir.name, "formula-diff.xlsx")
        export_cached_diff_records(result["cache_file"], output, query="=1+1")
        with open(output, "rb") as stream:
            report = load_workbook(stream, read_only=True)
            self.assertEqual((report.active["E2"].value,report.active["E2"].data_type), ("=1+1","s"))
            self.assertEqual(report.active["L2"].value, "New")
            report.close()

    def test_duplicate_directory_filenames_match_relative_paths(self):
        root = Path(self.temp_dir.name)
        for side in ("before","after"):
            for directory in ("project1","project2"):
                target=root/side/directory
                target.mkdir(parents=True)
                create_sample_workbook(target/"content.xlsx", side if directory=="project2" else "same", "same")
        rows, meta=compare_paths(str(root/"before"),str(root/"after"))
        self.assertEqual((meta.matched_pairs,len(rows)),(2,1))
        self.assertEqual(Path(rows[0].file_path_b).parent.name,"project2")

    def test_field_match_accepts_different_headers_and_rejects_reused_reference(self):
        a,b=Workbook(),Workbook()
        for book,headings,values,path in [(a,["ID","English"],["1","Hi"],self.path_a),
                                          (b,["译文","编号"],["Hello","1"],self.path_b)]:
            book.active.append(headings)
            book.active.append(values)
            book.save(path)
            book.close()
        opts=dict(compare_mode="field_match",reference_field="ID",reference_b="编号",compare_fields=["English"])
        result=run_compare_to_cache(self.path_a,self.path_b,fields_b={"English":"译文"},**opts)
        self.assertEqual(result["meta"]["compared_field_count"],1)
        r=result["preview_records"][0]
        self.assertEqual((r["cell_address_a"],r["cell_address_b"],r["value_a"],r["value_b"]),("B2","A2","Hi","Hello"))
        with self.assertRaisesRegex(ValueError,"参考字段"):
            run_compare_to_cache(self.path_a,self.path_b,fields_b={"English":"编号"},**opts)

    def test_field_match_pairs_rows_across_sheet_names_and_positions(self) -> None:
        left = Workbook()
        left_sheet = left.active
        left_sheet.title = "Left"
        left_sheet.append(["key", "中文", "英文"])
        left_sheet.append(["happy", "快乐", "happy"])
        left_sheet.append(["happy", "开心", "glad"])
        left_sheet.append(["only-a", "仅A", "A"])
        left.save(self.path_a)
        left.close()

        right = Workbook()
        right_sheet = right.active
        right_sheet.title = "Different sheet"
        right_sheet.append(["英文", "key", "中文"])
        right_sheet.append(["happy", "happy", "快乐"])
        right_sheet.append(["glad", "happy", "高兴"])
        right_sheet.append(["B", "only-b", "仅B"])
        right.save(self.path_b)
        right.close()

        result = run_compare_to_cache(
            self.path_a,
            self.path_b,
            compare_mode="field_match",
            reference_field="key",
            compare_fields=["中文", "英文"],
            include_unmatched=True,
        )
        records = read_cached_diff_preview(result["cache_file"], limit=20)["records"]
        self.assertEqual(result["meta"]["paired_reference_rows"], 2)
        self.assertEqual(result["meta"]["unmatched_reference_rows"], 2)
        self.assertEqual(result["total_count"], 3)
        self.assertEqual(sum(item["diff_kind"] == "unmatched_reference" for item in records), 2)
        chinese_diff = next(item for item in records if item["compare_field"] == "中文")
        self.assertEqual(chinese_diff["value_a"], "开心")
        self.assertEqual(chinese_diff["value_b"], "高兴")


if __name__ == "__main__":
    unittest.main()
