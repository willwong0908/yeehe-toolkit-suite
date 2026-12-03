"""Attach exact, language-matched TMX examples while streaming the selected project resource."""
import xml.etree.ElementTree as ET

from term_extractor_app.ai_review.memoq_service import _language_code


PRIMARY = dict(zip("zho eng jpn kor fra deu spa por ita rus ara tha vie ind".split(),
                   "zh en ja ko fr de es pt it ru ar th vi id".split()))


def locale(value):
    text = _language_code(str(value)).strip().lower().replace("_","-")
    text = {"中文":"zh","中文简体":"zh-cn","中文繁体":"zh-tw","zh-hans":"zh-cn","zh-hant":"zh-tw"}.get(text,text)
    head,sep,tail = text.partition("-")
    return PRIMARY.get(head,head) + sep + tail


def language(wanted, choices):
    if wanted in choices:
        return wanted
    if "-" in wanted:
        return wanted.split("-")[0] if wanted.split("-")[0] in choices else ""
    candidates = [key for key in choices if key.startswith(wanted+"-")]
    return candidates[0] if len(candidates)==1 else ""


def entries_in_tmx(path):
    if path.suffix.lower() != ".tmx":
        raise ValueError("审校项目的翻译记忆库需要选择工作区内的 TMX 文件")
    body = None
    default_source = ""
    try:
        for event,elem in ET.iterparse(path,events=("start","end")):
            tag = elem.tag.rsplit("}",1)[-1]
            if event == "start":
                if tag == "body":
                    body = elem
                elif tag == "header":
                    default = elem.get("srclang","")
                    default_source = locale(default) if default!="*all*" else ""
                continue
            if tag != "tu":
                continue
            entries = {}
            for tuv in elem:
                lang = locale(tuv.get("{http://www.w3.org/XML/1998/namespace}lang",tuv.get("lang","")))
                seg = next((s for s in tuv if s.tag.rsplit("}",1)[-1]=="seg"),None)
                if lang and seg is not None:
                    entries[lang] = "".join(seg.itertext()).strip()
            yield default_source,entries
            elem.clear()
            if body is not None:
                body.clear()
    except ET.ParseError as exc:
        raise ValueError("无法解析选定的 TMX 翻译记忆库") from exc
    if body is None:
        raise ValueError("选定文件缺少 TMX 翻译记忆正文")

def search_tmx(path, query, source_language, target_language):
    query = str(query or "").strip().casefold()
    if not query or len(query)>1000:
        raise ValueError("请提供需要查证的原文词组或短句")
    hits = []
    for default, entries in entries_in_tmx(path):
        src = language(locale(source_language) or default, entries)
        dst = language(locale(target_language), entries)
        if not src or not dst or src==dst or query not in entries[src].casefold():
            continue
        pair = {"source":entries[src], "target":entries[dst]}
        if pair not in hits:
            hits.append(pair)
        if len(hits)>=8:
            break
    return hits
