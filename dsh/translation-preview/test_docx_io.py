from hashlib import sha256
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

from lxml import etree
import pytest

import docx_io


W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
NS = {"w": W}
BODY = f"""<w:document xmlns:w="{W}" xmlns:r="{R}"><w:body><w:p>
<w:r><w:t xml:space="preserve"> 漏</w:t></w:r><w:r><w:t>斗</w:t></w:r>
<w:r><w:rPr><w:b/></w:rPr><w:t>警报</w:t></w:r>
<w:hyperlink r:id="rId2"><w:r><w:t>查看</w:t></w:r></w:hyperlink>
<w:bookmarkStart w:id="8" w:name="book"/><w:r><w:t>编号</w:t><w:tab/><w:t>结果</w:t><w:br/></w:r>
<w:r><w:fldChar w:fldCharType="begin"/></w:r><w:r><w:instrText>PAGE</w:instrText></w:r></w:p>
<w:p><w:r><w:fldChar w:fldCharType="separate"/></w:r><w:r><w:t>123</w:t></w:r>
<w:r><w:fldChar w:fldCharType="end"/></w:r><w:bookmarkEnd w:id="8"/>
<w:r><w:drawing/><w:t>末尾</w:t></w:r></w:p>
<w:tbl><w:tr><w:tc><w:p><w:r><w:t>单元格</w:t></w:r></w:p></w:tc></w:tr></w:tbl>
</w:body></w:document>"""


def doc(tmp_path):
    path = tmp_path / "input.docx"
    with ZipFile(path, "w", ZIP_DEFLATED) as archive:
        archive.writestr("word/document.xml", BODY)
        archive.writestr("word/media/image1.png", bytes(range(200)))
        archive.writestr("word/_rels/document.xml.rels", b"<!---->")
        archive.writestr("word/header1.xml", f'<w:hdr xmlns:w="{W}"><w:p><w:r><w:t>标题</w:t></w:r></w:p></w:hdr>')
        archive.writestr("word/footer1.xml", f'<w:ftr xmlns:w="{W}"><w:p><w:r><w:t>页尾</w:t></w:r></w:p></w:ftr>')
    return path


def plan(src, target):
    data = docx_io.run({"input": src, "op": "read"})
    translations = {row["id"]: "译" + row["text"] for row in data["segments"]}
    return {"input": src, "output": target, "op": "export", "expectedHash": data["hash"], "translations": translations}, data


def test_all_parts_retain_word_structure_and_original(tmp_path):
    source = doc(tmp_path)
    target = tmp_path / "out.docx"
    job, data = plan(source, target)
    assert data["hash"] == sha256(source.read_bytes()).hexdigest()
    assert [row["text"] for row in data["segments"]] == ["漏斗","警报","查看","编号","结果","末尾","单元格","标题","页尾"]
    assert data["skipped"]["fields"] == 1
    assert "警报" in data["segments"][0]["context"]
    receipt = docx_io.run(job)
    assert receipt["written"] == len(job["translations"]) and Path(receipt["file"]) == target
    assert data["hash"] == sha256(source.read_bytes()).hexdigest()
    with ZipFile(target) as out, ZipFile(source) as src:
        assert out.testzip() is None
        assert out.namelist() == src.namelist()
        assert out.read("word/_rels/document.xml.rels") == src.read("word/_rels/document.xml.rels")
        assert out.read("word/media/image1.png") == src.read("word/media/image1.png")
        root = etree.fromstring(out.read("word/document.xml"))
        assert root.find(".//w:r/w:t",NS).text == " 译漏斗"
        assert root.find(".//w:hyperlink",NS).get(f"{{{R}}}id") == "rId2"
        assert root.find(".//w:hyperlink/w:r/w:t",NS).text == "译查看"
        assert root.find(".//w:rPr/w:b",NS) is not None
        assert root.find(".//w:instrText",NS).text == "PAGE"
        assert root.xpath("count(//w:t[text()='123'])", namespaces=NS) == 1
        for tag in ("drawing","tab","br","bookmarkStart","bookmarkEnd","tbl"):
            assert root.find(f".//w:{tag}",NS) is not None
    again = docx_io.run({"input":target, "op":"read"})
    assert [r["text"] for r in again["segments"]] == list(job["translations"].values())


def test_style_boundary_can_gain_a_target_language_word_separator(tmp_path):
    source = doc(tmp_path)
    job, data = plan(source, tmp_path / "styled.docx")
    job["translations"][data["segments"][0]["id"]] = "Funnel"
    job["translations"][data["segments"][1]["id"]] = " alert"
    docx_io.run(job)
    with ZipFile(job["output"]) as archive:
        tree = etree.fromstring(archive.read("word/document.xml"))
        bold = tree.xpath("//w:r[w:rPr/w:b]/w:t", namespaces=NS)[0]
        assert bold.text == " alert" and bold.get(docx_io.SPACE) == "preserve"


@pytest.mark.parametrize("failure", ["missing", "extra", "blank", "changed", "occupied", "invalid_xml"])
def test_never_publish_partial_or_overwrite(tmp_path, failure):
    src = doc(tmp_path)
    output = tmp_path / "译文.docx"
    job, data = plan(src, output)
    key = data["segments"][1]["id"]
    if failure == "missing":
        job["translations"].pop(key)
    if failure == "extra":
        job["translations"]["other"] = "new"
    if failure == "blank":
        job["translations"][key] = "  "
    if failure == "changed":
        job["expectedHash"] = "0" * 64
    if failure == "occupied":
        output.write_bytes(b"original")
    if failure == "invalid_xml":
        job["translations"][key] = "disallowed\x00"
    with pytest.raises((ValueError, OSError)):
        docx_io.run(job)
    if failure == "occupied":
        assert output.read_bytes() == b"original"
    else:
        assert not output.exists()
    assert not list(tmp_path.glob("*.tmp"))


def test_spelling_annotations_do_not_split_a_word(tmp_path):
    source, output = tmp_path / "proof.docx", tmp_path / "out.docx"
    document = f"""<w:document xmlns:w="{W}"><w:body><w:p>
<w:r><w:t>蒸</w:t></w:r><w:proofErr w:type="spellStart"/>
<w:r><w:t>汽</w:t></w:r><w:proofErr w:type="spellEnd"/>
<w:r><w:t>城</w:t></w:r>
</w:p></w:body></w:document>"""
    with ZipFile(source, "w") as archive:
        archive.writestr("word/document.xml", document)
    request, data = plan(source, output)
    assert [row["text"] for row in data["segments"]] == ["蒸汽城"]
    request["translations"][data["segments"][0]["id"]] = "Steam City"
    docx_io.run(request)
    with ZipFile(output) as archive:
        root = etree.fromstring(archive.read("word/document.xml"))
        assert "".join(root.xpath("//w:t/text()", namespaces=NS)) == "Steam City"
        assert len(root.findall(".//w:proofErr", NS)) == 2
