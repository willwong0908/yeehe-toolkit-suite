from zipfile import BadZipFile

import pytest
from openpyxl import Workbook

from table_input import inspect


def test_workbook_sheets_and_requested_rows(tmp_path):
    path = tmp_path / "小样.xlsx"
    book = Workbook()
    book.active.title = "空表"
    rows = book.create_sheet("对白")
    rows.append(["ID", "中文", "英语"])
    for i in range(105):
        rows.append([i, "领取 {count} 张票", None])
    book.save(path)
    headers = inspect(path, {"headersOnly": True})
    assert [sheet["name"] for sheet in headers] == ["空表", "对白"]
    assert all(not s["rows"] for s in headers)
    selected, = inspect(path, {"sheet": "对白", "offset": 1, "limit": 1})
    assert selected["rows"] == [(1, "领取 {count} 张票", None)]
    assert selected["firstDataRow"] == 3
    assert len(inspect(path, {"sheet": "对白", "limit": 999})[0]["rows"]) == 100
    assert inspect(path, {"sheet": "对白", "offset": 999})[0]["rows"] == []
    with pytest.raises(KeyError):
        inspect(path, {"sheet": "missing"})


@pytest.mark.parametrize("suffix,encoding,separator", [(".csv", "utf-8-sig", ","), (".tsv", "utf-16", "\t")])
def test_multiline_and_empty_cells(tmp_path, suffix, encoding, separator):
    path = tmp_path / ("带换行" + suffix)
    path.write_bytes(("中文" + separator + "英语\r\n\"第一行\r\n第二行\"" + separator + "\r\n").encode(encoding))
    sheet, = inspect(path, {})
    assert sheet["headers"] == ["中文", "英语"]
    assert sheet["rows"] == [["第一行\r\n第二行", ""]]


def test_empty_and_invalid_files(tmp_path):
    empty = tmp_path / "空.csv"
    empty.touch()
    sheet, = inspect(empty, {})
    assert not sheet["headers"] and not sheet["rows"]
    broken = tmp_path / "损坏.xlsx"
    broken.write_bytes(b"invalid workbook")
    with pytest.raises(BadZipFile):
        inspect(broken, {})


def test_scoped_workbook_discovers_every_sheet_and_only_pages_missing_english(tmp_path):
    path = tmp_path / "【PT】UI.xlsx"
    book = Workbook()
    book.active.title = "界面"
    book.create_sheet("公告")
    for sheet in book:
        sheet.append(["Context", "zh", "pt-BR", "en"])
        sheet.append(["A", "继续", None, "Continue"])
        sheet.append(["B", "确认", "OK", None])
    book.save(path)
    book.close()
    options = dict(scope=dict(sourceLanguages=["auto"], targetLanguages=["英语"]), limit=1)
    first, second = inspect(path, options)
    assert [first["name"], second["name"]] == ["界面", "公告"]
    assert first["pending"] == [dict(excelRow=3, sourceCol=2, targetCol=4, source="确认", context={"1":"B"})]
    assert second["nextOffset"] == 0 and not second["pending"]
    last, = inspect(path, dict(options, sheet="公告", offset=second["nextOffset"]))
    assert last["pending"] == first["pending"] and "nextOffset" not in last


def test_bulk_scans_beyond_page_and_respects_formula_cells_and_row_range(tmp_path):
    book = Workbook()
    ws = book.active
    ws.append(["zh", "en"])
    for i in range(650):
        ws.append([f"文本{i}", None])
    ws["B3"] = '=IF(1,"","")'
    ws["A3"] = '="已有目标公式，无需计算原文"'
    path = tmp_path / "大表.xlsx"
    book.save(path)
    options = dict(bulk=True, scope=dict(sourceLanguages=["auto"], targetLanguages=["英语"]))
    sheet, = inspect(path, options)
    assert [r["excelRow"] for r in sheet["pending"]] == [2, *range(4, 652)]
    ranged, = inspect(path, {**options, "firstRow":648, "lastRow":650})
    assert [r["excelRow"] for r in ranged["pending"]] == [648, 649, 650]


def test_context_pages_long_cells_wide_rows_and_other_sheets(tmp_path):
    from openpyxl import Workbook
    book = Workbook()
    book.active.append(["a"*150]+list(range(1,16)))
    for i in range(41):
        book.create_sheet("page"+str(i)).append(["b"*900])
    path = tmp_path/"wide.xlsx"
    book.save(path)
    query = {"physical":True, "paged":True}
    page = inspect(path, query)
    assert len(page)==40 and page[1]=={"name":"page0","selectBy":"sheet"}
    assert len(page[0]["rows"][0][0])==128 and page[0]["nextColumnOffset"]==12
    assert inspect(path, dict(query,cellOffset=128))[0]["rows"][0][0]=="a"*22
    assert inspect(path, dict(query,columnOffset=12))[0]["rows"][0]==[12,13,14,15]
    assert inspect(path, dict(query,sheetOffset=40))[0]["name"]=="page39"
    assert inspect(path, dict(query,sheet="page12"))[0]["rows"][0][0]=="b"*128
