from zipfile import ZipFile

import pytest
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font

from memoq_export import export
from table_input import inspect
from language_scope import columns


@pytest.mark.parametrize("existing_target", [False, True])
def test_underreported_dimensions_preview_scan_and_export(tmp_path, existing_target):
    from lxml import etree
    original, source, output = (tmp_path / n for n in ("fixture.xlsx", "attachment.xlsx", "translated.xlsx"))
    book = Workbook()
    ws = book.active
    ws.append(["步骤", "English"] if existing_target else ["步骤"])
    for i in range(1, 19):
        ws.append([f"第 {i} 步"])
    if existing_target:
        ws["B5"] = "Keep this"
    book.save(original)
    book.close()
    with ZipFile(original) as src, ZipFile(source, "w") as dst:
        for info in src.infolist():
            body = src.read(info)
            if info.filename == "xl/worksheets/sheet1.xml":
                root = etree.fromstring(body)
                root.find("{*}dimension").set("ref", "A1")
                body = etree.tostring(root)
            dst.writestr(info, body)

    query = {"physical": True, "paged": True, "limit": 16}
    first, = inspect(source, query)
    assert len(first["rows"]) == 16 and first["rows"][1][0] == "第 1 步"
    last, = inspect(source, dict(query, offset=first["nextOffset"]))
    assert last["rows"][-1][0] == "第 18 步" and last["nextOffset"] is None
    layout = {"Sheet": {"headerRow": 1, "dataStartRow": 2, "sourceCol": 1, "sourceLanguage": "zh",
                        "targets": [{"column": 2, "language": "en"}]}}
    scope = {"sourceLanguages": ["zh"], "targetLanguages": ["en"]}
    batch, = inspect(source, dict(bulk=True, scope=scope, columnHints=layout, firstRow=2, lastRow=19))
    expected_rows = [n for n in range(2, 20) if not (existing_target and n == 5)]
    assert [r["excelRow"] for r in batch["pending"]] == expected_rows
    rows = [dict(r, sheet="Sheet", translation=f"Step {r['excelRow']-1}") for r in batch["pending"]]
    assert export(source, output, dict(rows=rows, expected=rows, scope=scope, columnHints=layout))["written"] == len(rows)
    result = load_workbook(output, read_only=True)
    try:
        assert result.active.calculate_dimension() == "A1:B19"
        translated = list(result.active.values)
        assert translated[0][1] == ("English" if existing_target else "en")
        assert translated[4][1] == ("Keep this" if existing_target else "Step 4")
        assert translated[-1] == ("第 18 步", "Step 18")
    finally:
        result.close()


def test_scan_and_write_generic_text_210_rows(tmp_path):
    from lxml import etree
    source, template, output = (tmp_path / n for n in ("input.xlsx", "template.xlsx", "output.xlsx"))
    book = Workbook()
    ws = book.active
    ws.append(["Key", "Text", "en", "jp"])
    for n in range(210):
        ws.append([n, f"文本 {n}", "   " if n % 2 else "", None])
    for value in ["Keep Me", 0, False, '=""']:
        ws.append(["keep", "保留", value, None])
    book.save(template)
    book.close()
    # Excel can keep a real zero-length inline string after clearing a cell.
    with ZipFile(template) as old, ZipFile(source, "w") as new:
        for item in old.infolist():
            data = old.read(item)
            if item.filename == "xl/worksheets/sheet1.xml":
                root = etree.fromstring(data)
                for col in root.xpath('//*[local-name()="c" and @t="inlineStr" and not(*)]'):
                    ns = etree.QName(col).namespace
                    etree.SubElement(etree.SubElement(col, f"{{{ns}}}is"), f"{{{ns}}}t")
                data = etree.tostring(root)
            new.writestr(item, data)
    scope = {"sourceLanguages": ["auto"], "targetLanguages": ["英语"]}
    sheet, = inspect(source, {"bulk": True, "scope": scope})
    assert sheet["sourceColumns"] == [2] and sheet["targetColumns"] == [3]
    rows = [dict(row, sheet=sheet["name"], translation=f"Line {row['excelRow']}") for row in sheet["pending"]]
    assert len(rows) == 210
    assert export(source, output, {"scope": scope, "rows": rows, "expected": rows}) == {"written": 210, "preserved": []}
    original, translated = load_workbook(source), load_workbook(output)
    try:
        assert original.active["C2"].value == ""
        for row in original.active.iter_rows():
            for cell in row:
                expected = f"Line {cell.row}" if cell.column == 3 and 2 <= cell.row <= 211 else cell.value
                assert translated.active[cell.coordinate].value == expected
    finally:
        original.close()
        translated.close()


@pytest.mark.parametrize("headers,source", [
    (["Key", "jp", "en"], 2), (["Key", "Content", "en", "jp"], 2),
    (["说明", "文本", "en", "jp"], 2), (["Text", "原文", "en", "jp"], 2),
])
def test_source_header_precedence(headers, source):
    assert columns(headers, {"targetLanguages":["en"]})[:2] == ([source], [3])


def test_explicit_regional_source_precedes_unlabelled_text():
    assert columns(["Text", "zh", "en"], {"sourceLanguages":["简体中文"], "targetLanguages":["en"]})[:2] == ([2], [3])


def test_all_planned_cells_preserved_cannot_deliver(tmp_path):
    src, out = tmp_path/"input.xlsx", tmp_path/"result.xlsx"
    source_book(src)
    rows = [record(3, "钻石", "New translation")]
    with pytest.raises(ValueError, match="写入 0 格"):
        export(src, out, {"rows": rows, "expected": rows})
    assert not out.exists()


def source_book(path):
    book = Workbook()
    sheet = book.active
    sheet.title = "UI"
    for row in [["ID","原文","EN","PT","计算"],[1,"钻石",None,None,"=A2+1"],
                [2,"钻石","Confirmed",None,None],[3,"其它",None,None,None]]:
        sheet.append(row)
    sheet["C2"].font = Font(bold=True)
    sheet.column_dimensions["C"].width = 22
    sheet.merge_cells("E4:F4")
    book.create_sheet("翻译依据")["A1"] = "原有项目说明"
    book.save(path)
    book.close()


def record(number, source, target, col=3):
    return dict(sheet="UI",excelRow=number,sourceCol=2,targetCol=col,translation=target,note="采用术语",
                evidence={"source":source,"tb":[{"library":"TB","status":"术语命中","hits":[
                    {"entry":2366,"source":"钻石","target":"Diamond","score":100,"ref":"tb1.1"}]}],"tm":[]},
                used=["tb1.1"], errors=[])


def test_only_translated_cells_change_without_an_adoption_report(tmp_path):
    src, out = tmp_path/"input.xlsx", tmp_path/"translated.xlsx"
    source_book(src)
    original = src.read_bytes()
    records = [record(2,"钻石","Diamond"),record(3,"钻石","Changed"),record(2,"钻石","=Diamante",4)]
    result = export(src,out,{"rows":records})
    assert result == {"written":2,"preserved":["UI!C3"]}
    assert original == src.read_bytes()
    book = load_workbook(out)
    assert book.sheetnames == ["UI","翻译依据"]
    sheet = book["UI"]
    assert sheet["C2"].value == "Diamond" and sheet["C2"].font.bold
    assert sheet["D2"].value == "=Diamante" and sheet["D2"].data_type == "s"
    assert sheet["C3"].value == "Confirmed" and sheet["E2"].value == "=A2+1"
    assert sheet["D4"].value is None and "E4:F4" in sheet.merged_cells
    assert book["翻译依据"]["A1"].value == "原有项目说明"
    book.close()
    with ZipFile(src) as old, ZipFile(out) as new:
        assert old.namelist()==new.namelist()
        for name in set(old.namelist())-{"xl/worksheets/sheet1.xml"}:
            assert old.read(name) == new.read(name)


@pytest.mark.parametrize("mistake",["source","duplicate","same_col","wrong_target","invalid_sheet","bad_row","missing_expected"])
def test_failed_write_never_delivers_a_partial_copy(tmp_path,mistake):
    src, out = tmp_path/"input.xlsx", tmp_path/"result.xlsx"
    source_book(src)
    rows = [record(2,"钻石","Diamond"),record(4,"其它","Other")]
    payload = {"rows":rows}
    if mistake == "source": rows[-1]["evidence"]["source"] = "错误"
    if mistake == "duplicate": rows[-1] = rows[0]
    if mistake == "same_col": rows[-1]["targetCol"] = 2
    if mistake == "wrong_target": payload["scope"]={"targetLanguages":["葡萄牙语"]}
    if mistake == "invalid_sheet": rows[-1]["sheet"]="不存在"
    if mistake == "bad_row": rows[-1]["excelRow"]=1
    if mistake == "missing_expected": payload["expected"]=[*rows,record(2,"钻石","Diamante",4)]
    original = src.read_bytes()
    with pytest.raises((KeyError,ValueError)):
        export(src,out,payload)
    assert not out.exists() and src.read_bytes()==original


def test_formula_sources_use_saved_value_and_keep_original_formula(tmp_path):
    src, with_cache, out = (tmp_path/name for name in ("formula.xlsx","cached.xlsx","translated.xlsx"))
    book=Workbook()
    sheet=book.active
    sheet.title="UI"
    sheet.append(["ID","原文","EN"])
    sheet.append([1,'="打开"',None])
    book.save(src)
    book.close()
    from lxml import etree
    with ZipFile(src) as old, ZipFile(with_cache,"w") as new:
        for item in old.infolist():
            raw=old.read(item)
            if item.filename=="xl/worksheets/sheet1.xml":
                tree=etree.fromstring(raw)
                cell=tree.find(".//{*}c[@r='B2']")
                cell.set("t","str")
                cell.find("{*}v").text="打开"
                raw=etree.tostring(tree, encoding="UTF-8")
            new.writestr(item,raw)
    data={"rows":[record(2,"打开","Open")],"scope":{"targetLanguages":["英语"]}}
    with pytest.raises(ValueError, match="计算结果"):
        export(src,out,data)
    assert export(with_cache,out,data)["written"]==1
    book=load_workbook(out)
    assert book.active["B2"].value=='="打开"' and book.active["C2"].value=="Open"
    book.close()
