"""Local text surfaces for slides, PDFs, HTML and XML resources."""
import codecs
import hashlib
import html
import io
import json
import os
import re
import sys
import tempfile
from html.parser import HTMLParser
from pathlib import Path
from zipfile import ZipFile

from lxml import etree


def decoded(raw):
    for bom, encoding in ((codecs.BOM_UTF8, "utf-8"), (codecs.BOM_UTF16_LE, "utf-16-le"), (codecs.BOM_UTF16_BE, "utf-16-be")):
        if raw.startswith(bom):
            return raw[len(bom):].decode(encoding), encoding, bom
    mark = re.search(br'<meta\b[^>]*?\bcharset\s*=\s*["\x27]?([\w.-]+)', raw[:1024], re.I)
    encoding = mark[1].decode("ascii") if mark else "utf-8"
    return raw.decode(encoding), encoding, b""


class HTMLText(HTMLParser):
    """Edit only the exact spans of visible text and accessible labels."""
    void = set("area base br col embed hr img input link meta param source track wbr".split())
    excluded = set("script style pre code kbd samp template svg math textarea".split())

    def __init__(self, text):
        super().__init__(convert_charrefs=False)
        self.text = text
        self.starts = [0, *(m.end() for m in re.finditer("\n", text))]
        self.stack = []
        self.spans = []
        self.pending = None
        self.feed(text)
        self.close()
        self.flush()

    def position(self):
        line, column = self.getpos()
        return self.starts[line-1] + column

    def flush(self):
        if self.pending:
            self.spans.append(self.pending)
            self.pending = None

    def data(self, length):
        if self.stack and self.stack[-1][1]:
            return
        start = self.position()
        end = start + length
        if self.pending and self.pending[1] == start:
            self.pending = (self.pending[0], end, False)
        else:
            self.flush()
            self.pending = (start, end, False)

    def handle_data(self, data):
        self.data(len(data))

    def reference(self, name, prefix):
        length = len(name)+prefix
        self.data(length + int(self.text[self.position()+length:self.position()+length+1] == ";"))

    def handle_entityref(self, name):
        self.reference(name, 1)

    def handle_charref(self, name):
        self.reference(name, 2)

    def handle_starttag(self, tag, attrs):
        self.flush()
        attributes = dict(attrs)
        hidden = bool(self.stack and self.stack[-1][1]) or tag in self.excluded or attributes.get("translate","") == "no" or "hidden" in attributes
        if not hidden:
            raw = self.get_starttag_text()
            base = self.position()
            # Match every attribute in order so text resembling an attribute inside
            # another quoted value never becomes a writable position.
            offset = re.match(r"<\s*[^\s/>]+", raw).end()
            attr = re.compile(r"""\s+([^\s"'=<>/]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+)))?""")
            while match := attr.match(raw, offset):
                offset = match.end()
                if match[1].lower() not in {"alt", "aria-label", "title", "placeholder"}:
                    continue
                for index in (2, 3, 4):
                    if match[index] is not None:
                        self.spans.append((base+match.start(index),base+match.end(index),"unquoted" if index == 4 else "quoted"))
        if tag not in self.void:
            self.stack.append((tag, hidden))

    def handle_endtag(self, tag):
        self.flush()
        for i in range(len(self.stack)-1,-1,-1):
            if self.stack[i][0] == tag:
                del self.stack[i:]
                break

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in self.void:
            self.handle_endtag(tag)


def xml_tree(raw):
    tree = etree.fromstring(raw, etree.XMLParser(resolve_entities=False, no_network=True))
    if tree.getroottree().docinfo.doctype:
        raise ValueError("此 XML 含 DTD，请先转换为无 DTD 的资源副本")
    return tree


def serialize(tree):
    return etree.tostring(tree.getroottree(), encoding="UTF-8", xml_declaration=True)


def preserve_edges(source, translation):
    left = source[:len(source)-len(source.lstrip())]
    right = source[len(source.rstrip()):]
    value = left + translation.lstrip() if left else translation
    return value.rstrip() + right if right else value


def slide_phrases(tree):
    namespaces = {"http://schemas.openxmlformats.org/drawingml/2006/main",
                  "http://purl.oclc.org/ooxml/drawingml/main"}
    for para in tree.iter():
        if not isinstance(para.tag, str):
            continue
        name = etree.QName(para)
        if name.localname != "p" or name.namespace not in namespaces:
            continue
        ns = "{" + name.namespace + "}"
        groups = []
        last = None
        for child in para:
            node = child.find(ns + "t") if child.tag == ns + "r" else None
            if node is None:
                last = None
                continue
            props = child.find(ns + "rPr")
            style = etree.tostring(props, method="c14n", exclusive=True) if props is not None else b""
            if last != style:
                groups.append([])
            groups[-1].append(node)
            last = style
        phrases = ["".join(n.text or "" for n in group) for group in groups]
        for i, group in enumerate(groups):
            before = phrases[i-1][-48:] if i else ""
            after = phrases[i+1][:48] if i+1 < len(groups) else ""
            yield group, before + " […] " + after if before or after else None


def run(request):
    path = Path(request["input"])
    ext = Path(request.get("fileName") or path).suffix.lower()
    raw = path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    writing = request["op"] == "export"
    if request["op"] not in {"read","export"}:
        raise ValueError("未知文件操作")
    if writing and request.get("expectedHash") != digest:
        raise ValueError("源文件已变化，请重新读取")
    rows, warnings, values = [], [], request.get("translations", {})
    def slot(key, original, context=None):
        if not original or not original.strip():
            return original
        item = {"id":key, "text":original.strip()}
        if context:
            item["context"] = context
        rows.append(item)
        if not writing:
            return original
        value = values.get(key)
        if not isinstance(value,str) or not value.strip():
            raise ValueError("译文缺失："+key)
        return preserve_edges(original,value)

    if ext in {".html",".htm"}:
        text, encoding, bom = decoded(raw)
        pieces, last = [], 0
        for start, end, attribute in HTMLText(text).spans:
            source = html.unescape(text[start:end])
            value = slot(f"html:{start}", source)
            if writing and value != source:
                replacement = html.escape(value, quote=bool(attribute))
                if attribute == "unquoted":
                    replacement = '"' + replacement + '"'
                pieces.extend([text[last:start], replacement])
                last = end
        if writing:
            result = bom + ("".join(pieces)+text[last:]).encode(encoding,errors="xmlcharrefreplace")
    elif ext in {".xml",".resx"}:
        root = xml_tree(raw)
        nodes = []
        fields = request.get("fields")
        android = root.tag == "resources" and any(child.tag in {"string","string-array","plurals"} or child.tag=="item" and child.get("type")=="string" for child in root)
        resx = ext == ".resx" or root.tag == "root" and root.find("resheader") is not None
        def visit(element, scope):
            if not isinstance(element.tag,str) or element.get("translatable") == "false":
                return
            scope = scope + "/" + etree.QName(element).localname
            nodes.append((scope, element, "text"))
            for child in element:
                visit(child,scope)
                nodes.append((scope, child, "tail"))
        if android:
            for item in root:
                if item.tag in {"string","string-array","plurals"} or item.tag=="item" and item.get("type")=="string":
                    visit(item,"/resources")
        elif resx:
            for item in root.findall("data"):
                node = item.find("value")
                if not item.get("type") and not item.get("mimetype") and node is not None:
                    visit(node,"/data")
        else:
            visit(root,"")
            candidates = sorted({scope for scope,n,prop in nodes if (getattr(n,prop) or "").strip()})
            if not fields:
                if writing:
                    raise ValueError("请先选择要写回的 XML 路径")
                available = [field for field in candidates if field.startswith(request.get("fieldPrefix") or "")]
                start = max(0, int(request.get("fieldOffset") or 0))
                page = available[start:start+40]
                wanted = set(page)
                examples = {}
                for scope, node, prop in nodes:
                    value = (getattr(node,prop) or "").strip()
                    if value and scope in wanted:
                        examples[scope] = value[:72]
                        wanted.remove(scope)
                        if not wanted:
                            break
                return {"state":"needs_selection","reason":"请用 fields 指定要翻译的 XML 元素路径。","hash":digest,
                        "fieldExamples":examples,
                        "fields":[{"path":p} for p in available[start:start+40]],"fieldCount":len(available),
                        "nextOffset":start+40 if start+40<len(available) else None}
            if set(fields)-set(candidates):
                raise ValueError("文件中找不到指定 XML 文本路径")
            nodes = [(scope,n,prop) for scope,n,prop in nodes if scope in fields]
        for i,(scope,node,prop) in enumerate(nodes):
            old = getattr(node,prop)
            value = slot(f"xml:{i}",old)
            if writing and old != value:
                setattr(node,prop,value)
        if writing:
            result = serialize(root)
    elif ext == ".pptx":
        from copy import copy
        from shutil import copyfileobj
        parts = {}
        with ZipFile(io.BytesIO(raw)) as archive:
            names = archive.namelist()
            if "ppt/presentation.xml" not in names or len(set(names)) != len(names) or any(n.startswith("_xmlsignatures/") for n in names):
                raise ValueError("演示文稿含签名或包结构无效")
            for part in names:
                if not re.fullmatch(r"ppt/(slides/slide|notesSlides/notesSlide)\d+\.xml",part):
                    continue
                tree = xml_tree(archive.read(part))
                for i, (nodes, context) in enumerate(slide_phrases(tree)):
                    original = "".join(n.text or "" for n in nodes)
                    new = slot(f"{part}#{i}", original, context)
                    if writing and new != original:
                        nodes[0].text = new
                        if new[:1].isspace() or new[-1:].isspace():
                            nodes[0].set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
                        for node in nodes[1:]:
                            node.text = ""
                if writing:
                    parts[part] = serialize(tree)
            warnings.append("处理幻灯片和备注中的文字；图表、母版及图片中的文字保留原样。")
            if writing:
                buf = io.BytesIO()
                with ZipFile(buf,"w") as dest:
                    dest.comment = archive.comment
                    for info in archive.infolist():
                        if info.filename in parts:
                            dest.writestr(copy(info), parts[info.filename])
                        else:
                            with archive.open(info) as src, dest.open(copy(info),"w") as dst:
                                copyfileobj(src,dst)
                result = buf.getvalue()
    elif ext == ".pdf":
        from pypdf import PdfReader
        pdf = PdfReader(io.BytesIO(raw))
        if pdf.is_encrypted:
            raise ValueError("PDF 已加密，请提供解密副本")
        pages = []
        for page_no, page in enumerate(pdf.pages,1):
            text = page.extract_text() or ""
            if not text.strip() and len(page.images):
                raise ValueError(f"第 {page_no} 页只有图像，需要先 OCR 后再翻译")
            pages.append("\n".join(slot(f"page:{page_no}:{i}",line) for i,line in enumerate(text.splitlines())))
        if not rows:
            raise ValueError("PDF 没有可提取的文字，需要文字版或 OCR")
        warnings.append("PDF 按页提取文字并交付 TXT；嵌入图像中的文字需要 OCR。")
        if writing:
            result = "\n\f\n".join(pages).encode("utf-8")
    else:
        raise ValueError("不支持此格式")
    if not writing:
        return {"hash":digest,"segments":rows,"warnings":warnings}
    if len(values) != len(rows):
        raise ValueError("译文数量与文件段落不符")
    output = Path(request["output"])
    with tempfile.NamedTemporaryFile(dir=output.parent,delete=False) as temp:
        staging = Path(temp.name)
    try:
        staging.write_bytes(result)
        if os.name == "nt":
            os.rename(staging,output)
        else:
            os.link(staging,output)
    finally:
        staging.unlink(missing_ok=True)
    return {"hash":digest,"written":len(rows),"file":str(output),"warnings":warnings}


if __name__ == "__main__":
    try:
        print(json.dumps(run(json.load(sys.stdin)),ensure_ascii=False))
    except Exception as error:
        sys.exit(str(error))
