"""Read and replace Word text without rebuilding document formatting or package relationships."""
import hashlib
import json
import os
import re
import sys
import tempfile
from copy import copy
from pathlib import Path
from shutil import copyfileobj
from zipfile import BadZipFile, ZipFile

from lxml import etree


WORD = {
    "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
    "http://purl.oclc.org/ooxml/wordprocessingml/main",
}
PART = re.compile(r"word/(?:document|header\d*|footer\d*|footnotes|endnotes)\.xml")
SPACE = "{http://www.w3.org/XML/1998/namespace}space"


def document_segments(tree, part):
    """Only combine adjacent text nodes which share formatting and the same semantic container."""
    word = etree.QName(tree).namespace
    if word not in WORD:
        raise ValueError(f"不支持的 Word 文档命名空间：{part}")
    w = "{%s}" % word
    groups = []
    skipped = {}
    depth = 0
    wrappers = {w + name for name in ("hyperlink", "smartTag", "sdt", "sdtContent", "customXml", "ins", "moveTo")}
    protected = {w + name for name in ("del", "moveFrom", "drawing", "pict", "object", "fldSimple", "sdtPr")}
    protected.add("{http://schemas.openxmlformats.org/markup-compatibility/2006}AlternateContent")
    for paragraph in tree.iter(w + "p"):
        if any(parent.tag in protected for parent in paragraph.iterancestors()):
            if any(n.text and n.text.strip() for n in paragraph.iter(w + "t")):
                skipped["protectedParagraphs"] = skipped.get("protectedParagraphs", 0) + 1
            continue
        collected = []

        def visit(container):
            nonlocal depth
            active = None
            key = None
            for child in container:
                # Word can mark a spelling range in the middle of a word.
                # The marker has no visible text and does not change formatting.
                if child.tag == w + "proofErr":
                    continue
                if child.tag != w + "r":
                    active = None
                    if child.tag in wrappers:
                        visit(child)
                    elif child.tag == w + "fldSimple":
                        skipped["fields"] = skipped.get("fields", 0) + 1
                    continue
                props = child.find(w + "rPr")
                style = etree.tostring(props, method="c14n", exclusive=True) if props is not None and len(props) else b""
                hidden = props.find(w + "vanish") if props is not None else None
                invisible = hidden is not None and hidden.get(w + "val") not in ("false", "0", "off")
                for node in child:
                    if node.tag == w + "rPr":
                        continue
                    if node.tag == w + "fldChar":
                        state = node.get(w + "fldCharType")
                        if state == "begin":
                            depth += 1
                            skipped["fields"] = skipped.get("fields", 0) + 1
                        elif state == "end":
                            depth = max(0, depth - 1)
                    if node.tag != w + "t" or depth or invisible:
                        active = None
                        continue
                    if active is None or style != key:
                        active = []
                        collected.append(active)
                        key = style
                    active.append(node)
        visit(paragraph)
        phrases = [(nodes, "".join(n.text or "" for n in nodes)) for nodes in collected]
        phrases = [(nodes, text) for nodes, text in phrases if text.strip()]
        for i, (nodes, text) in enumerate(phrases):
            item = {"id": f"{part}#{len(groups) + 1}", "text": text.strip()}
            if len(phrases) > 1:
                before = phrases[i-1][1][-48:] if i else ""
                after = phrases[i+1][1][:48] if i+1 < len(phrases) else ""
                item["context"] = before + " […] " + after
            groups.append((item, nodes, text))
    return groups, skipped


def put_text(nodes, original, value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Word 译文为空或格式错误")
    # Keep the original nodes and their formatting, preserving boundary whitespace.
    lead = original[:len(original)-len(original.lstrip())]
    trail = original[len(original.rstrip()):]
    # A target language can need a word separator at a style or hyperlink
    # boundary where the source needed none. Keep model-supplied separators.
    replacement = (lead or value[:len(value)-len(value.lstrip())]) + value.strip() + (trail or value[len(value.rstrip()):])
    if original == replacement:
        return
    nodes[0].text = replacement
    if replacement[:1].isspace() or replacement[-1:].isspace():
        nodes[0].set(SPACE, "preserve")
    for node in nodes[1:]:
        node.text = ""


def run(request):
    action = request["op"]
    if action not in ("read", "export"):
        raise ValueError("未知 Word 操作")
    path = Path(request["input"])
    rows = []
    changes = {}
    skipped = {}
    translations = request.get("translations", {})
    if action == "export" and not isinstance(translations, dict):
        raise ValueError("需按段落编号提供译文")
    with path.open("rb") as source:
        digest = hashlib.file_digest(source, "sha256").hexdigest()
        if request.get("expectedHash") is not None and request["expectedHash"] != digest:
            raise ValueError("Word 源文件已变化，请重新读取")
        source.seek(0)
        with ZipFile(source) as archive:
            names = archive.namelist()
            if "word/document.xml" not in names or len(names) != len(set(names)):
                raise ValueError("Word 主文档缺失或包内路径重复")
            if any(name.startswith("_xmlsignatures/") for name in names):
                raise ValueError("文档含有数字签名，翻译会使签名失效")
            for part in filter(PART.fullmatch, names):
                tree = etree.fromstring(archive.read(part), parser=etree.XMLParser(resolve_entities=False, no_network=True))
                if tree.getroottree().docinfo.doctype:
                    raise ValueError("不支持带 DTD 的 Word 文档")
                units, counts = document_segments(tree, part)
                for key, count in counts.items():
                    skipped[key] = skipped.get(key, 0) + count
                for item, nodes, original in units:
                    rows.append(item)
                    if action == "export":
                        if item["id"] not in translations:
                            raise ValueError("Word 译文不完整，缺少段落 " + item["id"])
                        put_text(nodes, original, translations[item["id"]])
                if action == "export" and units:
                    changes[part] = etree.tostring(tree, encoding="UTF-8", xml_declaration=True)
            if not rows:
                raise ValueError("Word 文档中没有可翻译的正文文本")
            warnings = []
            if skipped.get("protectedParagraphs"):
                warnings.append(f"保留了 {skipped['protectedParagraphs']} 个受保护的段落（如图形文字或修订记录）。")
            if skipped.get("fields"):
                warnings.append(f"保留了 {skipped['fields']} 个 Word 自动域。")
            if action == "read":
                return {"hash": digest, "segments": rows, "skipped": skipped, "warnings": warnings}
            if len(translations) != len(rows):
                raise ValueError("Word 译文含有不属于本文件的段落编号")
            output = Path(request["output"]).resolve()
            if output.exists():
                raise FileExistsError("Word 输出文件已存在")
            output.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=output.parent, delete=False, suffix=".tmp") as temp:
                name = Path(temp.name)
            try:
                with ZipFile(name, "w") as result:
                    result.comment = archive.comment
                    for entry in archive.infolist():
                        # Opening a zip member for writing mutates its ZipInfo; retain original offsets for reads.
                        if entry.filename in changes:
                            result.writestr(copy(entry), changes[entry.filename])
                        else:
                            with archive.open(entry) as incoming, result.open(copy(entry), "w") as outgoing:
                                copyfileobj(incoming, outgoing)
                # Both operations fail when another exporter has already published this destination.
                if os.name == "nt":
                    os.rename(name, output)
                else:
                    os.link(name, output)
            finally:
                name.unlink(missing_ok=True)
    return {"hash": digest, "written": len(rows), "file": str(output), "skipped": skipped, "warnings": warnings}


if __name__ == "__main__":
    try:
        print(json.dumps(run(json.load(sys.stdin)), ensure_ascii=False))
    except (BadZipFile, etree.XMLSyntaxError, ValueError, OSError, KeyError, TypeError) as error:
        sys.exit(str(error))
