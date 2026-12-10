"""Read and safely fill bilingual XLIFF files. Only publish a complete new copy."""
import hashlib
import io
import json
import os
import re
import sys
import tempfile
from collections import Counter
from copy import deepcopy
from pathlib import Path

from lxml import etree


NS1 = "urn:oasis:names:tc:xliff:document:1.2"
NS2 = "urn:oasis:names:tc:xliff:document:2.0"
NS22 = "urn:oasis:names:tc:xliff:document:2.2"
SDL = "{http://sdl.com/FileTypes/SdlXliff/1.0}"
MQ = "{MQXliff}"
XML = "{http://www.w3.org/XML/1998/namespace}"
TOKEN = re.compile(r"⟦X[1-9][0-9]*⟧")
LANG = re.compile(r"[a-zA-Z]{2,8}(?:-[a-zA-Z0-9]{1,8})*")


def language(value):
    if value is None or value == "":
        return ""
    if not isinstance(value, str) or not LANG.fullmatch(value):
        raise ValueError("XLIFF 语向需使用单个语言代码（例如 en-US）。")
    return value


def compatible(requested, declared):
    left, right = requested.casefold(), declared.casefold()
    if not left or not right or left == right or left == right.split("-")[0] or right == left.split("-")[0]:
        return True
    # CAT tools may label Chinese with a script rather than a region. Accept
    # a script-only declaration without treating two explicit regions as equal.
    script_locales = {
        "zh-hans": {"zh-cn", "zh-sg", "zh-hans-cn", "zh-hans-sg"},
        "zh-hant": {"zh-tw", "zh-hk", "zh-mo", "zh-hant-tw", "zh-hant-hk", "zh-hant-mo"},
    }
    return right in script_locales.get(left, ()) or left in script_locales.get(right, ())


def layout(element, book):
    """Interleave writable XML text/tail slots with opaque codes.

    Shared code identities let review distinguish a reordered or changed code.
    Only known text containers are descended into; native code payloads, comments,
    processing instructions and protected inline text are preserved verbatim.
    """
    slots = [(element, "text")]
    tokens = []
    ns = etree.QName(element).namespace

    def marker(kind, node):
        identity = (kind, str(node.tag), tuple(sorted(node.attrib.items())))
        if kind == "code":
            # Canonical XML rejects the relative "MQXliff" namespace used by memoQ.
            # Include the native code payload, without irrelevant namespace prefixes.
            identity += (tuple((str(n.tag), tuple(sorted(n.attrib.items())), n.text,
                                None if n is node else n.tail) for n in node.iter()),)
        tokens.append(book.setdefault(identity, f"⟦X{len(book) + 1}⟧"))

    def visit(node):
        for child in node:
            native = isinstance(child.tag, str) and etree.QName(child).namespace == ns
            container = native and etree.QName(child).localname in {"g", "pc", "mrk"}
            if container and child.get("mtype") != "protected" and child.get("translate") != "no":
                marker("start", child)
                slots.append((child, "text"))
                visit(child)
                marker("end", child)
            else:
                marker("code", child)
            slots.append((child, "tail"))

    visit(element)
    values = [getattr(node, field) or "" for node, field in slots]
    if any(TOKEN.search(value) for value in values):
        raise ValueError("原文与 XLIFF 行内代码占位符冲突。")
    text = values[0] + "".join(token + value for token, value in zip(tokens, values[1:]))
    return text, slots, tokens


def fill(source, target, value):
    if not isinstance(value, str) or not TOKEN.sub("", value).strip():
        raise ValueError("XLIFF 译文为空或格式错误。")
    # Copy only inline content. Never copy the source's language/attributes onto the target.
    target.text = source.text
    if XML + "space" in source.attrib and XML + "space" not in target.attrib:
        target.set(XML + "space", source.get(XML + "space"))
    for child in source:
        target.append(deepcopy(child))
    _, slots, expected = layout(target, {})
    if TOKEN.findall(value) != expected:
        raise ValueError("XLIFF 行内代码缺失、重复或顺序变化，已取消导出。")
    for (node, field), piece in zip(slots, TOKEN.split(value)):
        setattr(node, field, piece or None)


def locked(source, target, sdl_segment):
    for node in [source, *source.iterancestors(), target, sdl_segment]:
        if node is None:
            continue
        if (node.get("translate") == "no" or node.get("approved") == "yes"
                or node.get("mtype") == "protected"
                or node.get(MQ + "locked", "").lower() in {"1", "true", "yes", "locked"}
                or node.get(MQ + "status", "NotStarted") not in {"NotStarted", ""}
                or node.get("state") in {"translated", "final", "reviewed", "signed-off"}):
            return True
    return sdl_segment is not None and (sdl_segment.get("locked", "").lower() in {"true", "1", "yes"}
                                        or sdl_segment.get("conf") not in {None, "", "Unspecified", "Draft"})


def units(container, ns, name):
    for node in container:
        if node.tag == ns + "group":
            yield from units(node, ns, name)
        elif node.tag == ns + name:
            yield node


def segment_pairs(source, seg_source, original, target, unit, ns):
    """Yield matching source and detached target nodes and optional SDL state.

    Refuse ambiguous key alignment rather than associating a translation with
    the wrong segment. Some CAT tools nest segment markers in other wrappers.
    """
    defs = unit.find(SDL + "seg-defs")
    definitions = {} if defs is None else {item.get("id"): item for item in defs.findall(SDL + "seg")}
    marker = ns + "mrk"
    marked = [] if seg_source is None else list(seg_source.iterfind(".//" + marker + "[@mtype='seg']"))
    if not marked:
        if len(definitions) > 1 or target.find(".//" + marker + "[@mtype='seg']") is not None:
            raise ValueError("无法对应分段编号。")
        return [(seg_source if seg_source is not None else source, target, next(iter(definitions.values()), None))]

    def direct_markers(node):
        by_id = {}
        if (node.text or "").strip():
            raise ValueError("分段标记之外有文本。")
        for child in node:
            mid = child.get("mid")
            if (child.tag != marker or child.get("mtype") != "seg" or not mid or mid in by_id
                    or (child.tail or "").strip() or child.find(".//" + marker + "[@mtype='seg']") is not None):
                raise ValueError("不支持嵌套、缺少编号或混合内容的分段。")
            by_id[mid] = child
        return by_id

    sources = direct_markers(seg_source)
    if original is None or not len(target) and not (target.text or "").strip():
        target.text = seg_source.text
        for mid, src in sources.items():
            dst = etree.SubElement(target, marker, {k: v for k, v in src.attrib.items() if k != XML + "lang"})
            dst.tail = src.tail
    destinations = direct_markers(target)
    if sources.keys() != destinations.keys() or definitions and sources.keys() != definitions.keys():
        raise ValueError("源文、译文或 SDL 分段编号不一致。")
    return [(src, destinations[mid], definitions.get(mid)) for mid, src in sources.items()]


def run(request):
    op, mode = request["op"], request.get("mode", "translate")
    if op not in {"read", "export"} or mode not in {"source", "review", "translate"} or op == "export" and mode != "translate":
        raise ValueError("不支持的 XLIFF 操作。")
    input_path = Path(request["input"])
    raw = input_path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if request.get("expectedHash") is not None and digest != request["expectedHash"]:
        raise ValueError("XLIFF 源文件已变化，请重新读取。")
    tree = etree.parse(io.BytesIO(raw), etree.XMLParser(resolve_entities=False, no_network=True, strip_cdata=False))
    root = tree.getroot()
    if tree.docinfo.doctype or root.find(".//{http://www.w3.org/2000/09/xmldsig#}Signature") is not None:
        raise ValueError("不支持带 DTD 或数字签名的 XLIFF 文件。")
    version, ns_uri = root.get("version"), etree.QName(root).namespace
    two = (version in {"2.0", "2.1"} and ns_uri == NS2) or (version == "2.2" and ns_uri == NS22)
    if etree.QName(root).localname != "xliff" or not (two or version == "1.2" and ns_uri == NS1):
        raise ValueError("需要 XLIFF 1.2 或 2.x 的标准 XML 单文件。")
    ns = "{" + ns_uri + "}"
    files = root.findall(ns + "file")
    if not files:
        raise ValueError("XLIFF 中没有 file。")
    def file_language(root_attr, file_attr):
        if two:
            return language(root.get(root_attr))
        tags = {language(file.get(file_attr)) for file in files if file.get(file_attr)}
        if len({tag.casefold() for tag in tags}) > 1:
            raise ValueError("XLIFF 包含多种语向，请按语向拆分后处理。")
        return next(iter(tags), "")
    src_lang = file_language("srcLang", "source-language")
    dst_lang = file_language("trgLang", "target-language")
    if not compatible(language(request.get("sourceLanguage")), src_lang):
        raise ValueError(f"XLIFF 源语言 {src_lang} 与本次所选源语不一致。")
    selected = language(request.get("targetLanguage"))
    if not compatible(selected, dst_lang):
        raise ValueError(f"XLIFF 目标语言 {dst_lang} 与所选 {selected} 不一致。")
    supplied = request.get("translations", {})
    if op == "export" and not isinstance(supplied, dict):
        raise ValueError("请按 XLIFF 段落编号提供译文。")
    rows, skipped, seen = [], Counter(), set()
    for fno, file in enumerate(files, 1):
        prefix = f"f{fno}:" if len(files) > 1 else ""
        body = file if two else file.find(ns + "body")
        if body is None:
            raise ValueError("XLIFF 缺少正文。")
        for u, unit in enumerate(units(body, ns, "unit" if two else "trans-unit"), 1):
            if mode == "translate" and two and unit.find(".//" + ns + "sm[@translate='no']") is not None:
                skipped["spanningProtection"] += 1
                continue
            records = unit.findall(ns + "segment") if two else [unit]
            for s, record in enumerate(records, 1):
                source = record.find(ns + "source")
                seg_source = None if two else record.find(ns + "seg-source")
                if source is None:
                    raise ValueError("XLIFF 条目缺少 source。")
                targets = record.findall(ns + "target")
                if len(targets) > 1:
                    raise ValueError("一个 XLIFF 条目有多个 target，无法确定对应译文。")
                original = targets[0] if targets else None
                target = deepcopy(original) if original is not None else etree.Element(ns + "target", nsmap=source.nsmap)
                local_lang = language(target.get(XML + "lang"))
                if local_lang and (not compatible(local_lang, dst_lang) or not compatible(local_lang, selected)):
                    raise ValueError("段落目标语言与文件或所选语向不一致。")
                if local_lang and not dst_lang:
                    dst_lang = local_lang
                try:
                    pairs = segment_pairs(source, seg_source, original, target, unit, ns)
                except ValueError:
                    skipped["ambiguousSegmentation"] += 1
                    continue
                changed = False
                for m, (src, dst, sdl_segment) in enumerate(pairs, 1):
                    if src is None:
                        continue
                    protected = locked(src, original, sdl_segment) or locked(dst, None, None)
                    if mode == "translate" and protected:
                        skipped["lockedOrComplete"] += 1
                        continue
                    book = {}
                    text = layout(src, book)[0]
                    if not (text if mode == "source" else TOKEN.sub("", text)).strip():
                        skipped["emptySource"] += 1
                        continue
                    previous = layout(dst, book)[0]
                    if mode == "translate" and previous.strip():
                        skipped["existingTarget"] += 1
                        continue
                    if mode == "review" and not TOKEN.sub("", previous).strip():
                        skipped["missingTarget"] += 1
                        continue
                    segment_id = prefix + f"u{u}:s{s}:m{m}"
                    item = {"id": segment_id, "text": text}
                    if mode == "source":
                        # Preserve inline XML as data for terminology and non-translatable
                        # marker extraction. The translation-only masks must never become
                        # learned tags. Use native identifiers alongside the stable key.
                        display = deepcopy(src)
                        for node in display.iter():
                            if isinstance(node.tag, str) and etree.QName(node).namespace == ns_uri:
                                node.tag = etree.QName(node).localname
                        etree.cleanup_namespaces(display)
                        item["text"] = (display.text or "") + "".join(etree.tostring(
                            child, encoding="unicode", with_tail=True) for child in display)
                        item["location"] = src.get("mid") or record.get("id") or unit.get("id") or segment_id
                    if previous.strip():
                        item["target"] = previous
                    if protected:
                        item["locked"] = True
                    rows.append(item)
                    seen.add(segment_id)
                    if op == "export":
                        if segment_id not in supplied:
                            raise ValueError(f"XLIFF 缺少段落译文 {segment_id}。")
                        fill(src, dst, supplied[segment_id])
                        if sdl_segment is not None:
                            sdl_segment.set("conf", "Draft")
                            sdl_segment.set("origin", "mt")
                        changed = True
                if changed:
                    if two:
                        record.set("state", "translated")
                    elif seg_source is None:
                        target.set("state", "needs-review-translation")
                        target.set("state-qualifier", "leveraged-mt")
                    if MQ + "status" in unit.attrib:
                        unit.set(MQ + "status", "MachineTranslated")
                    if original is not None:
                        record.replace(original, target)
                    else:
                        (seg_source if seg_source is not None else source).addnext(target)
    warnings = []
    if skipped["ambiguousSegmentation"]:
        warnings.append(f"保留了 {skipped['ambiguousSegmentation']} 个分段结构无法安全匹配的单元。")
    if skipped["spanningProtection"]:
        warnings.append(f"保留了 {skipped['spanningProtection']} 个含跨段保护范围的单元。")
    info = {"hash": digest, "sourceLanguage": src_lang, "targetLanguage": dst_lang or selected,
            "warnings": warnings, "skipped": dict(skipped)}
    if op == "read":
        return {**info, "segments": rows}
    if supplied.keys() != seen or not seen:
        raise ValueError("XLIFF 译文或段落编号不匹配，或者没有可写内容。")
    if not dst_lang and not selected:
        raise ValueError("XLIFF 未指定目标语言，请明确所选语向。")
    if two and not root.get("trgLang"):
        root.set("trgLang", dst_lang or selected)
    if not two:
        for file in files:
            if not file.get("target-language"):
                file.set("target-language", dst_lang or selected)
    output = Path(request["output"]).resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.exists():
        raise FileExistsError("XLIFF 输出文件已存在。")
    temp = None
    try:
        with tempfile.NamedTemporaryFile(dir=output.parent, delete=False) as stream:
            temp = Path(stream.name)
            tree.write(stream, encoding=tree.docinfo.encoding or "UTF-8", xml_declaration=True)
        if os.name == "nt":
            os.rename(temp, output)
        else:
            os.link(temp, output)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)
    return {**info, "written": len(seen), "file": str(output)}


if __name__ == "__main__":
    try:
        print(json.dumps(run(json.load(sys.stdin)), ensure_ascii=False))
    except (ValueError, OSError, etree.LxmlError, KeyError, TypeError) as error:
        sys.exit(str(error))
