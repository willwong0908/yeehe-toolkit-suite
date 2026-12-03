from zipfile import ZipFile

import pytest
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font

from memoq_export import export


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
