"""Resolve selected composer languages against actual sheet columns before creating tasks."""
import json
import re
from functools import lru_cache
from pathlib import Path

from term_extractor_app.ai_review import workspace_service as planner


def selected(value):
    return [s.strip() for s in re.split(r"[,，、]", value or "") if s.strip() not in ("", "auto", "自动检测")]


def normalized(value):
    return str(value or "").strip().casefold().replace("_", "-")


@lru_cache(maxsize=1)
def language_names():
    parent = Path(__file__).resolve().parents[1]
    directory = parent / "dsh-translation-preview"
    if not directory.is_dir():
        directory = parent / "translation-preview"
    return json.loads((directory / "language-aliases.json").read_text(encoding="utf8"))


@lru_cache(maxsize=1)
def aliases():
    return {normalized(name):code for code,names in language_names().items() for name in [code,*names]}


def language_key(value):
    text = normalized(value)
    return aliases().get(text, text)


def declared_language_choice(declared, choices):
    """A generic UI choice can match a regional document, including zh vs zh-CN."""
    def tag(value):
        key = normalized(language_key(value))
        base, _, region = key.partition("-")
        # Some aliases fold en-GB/en-US into English; retain an explicitly requested region.
        explicit = re.fullmatch(r"([a-z]{2,3})-(\w+(?:-\w+)*)", normalized(value))
        if explicit:
            base = normalized(language_key(explicit[1]))
            if not region:
                region = explicit[2]
        return base, region

    base, region = tag(declared)
    matches = []
    for choice in choices:
        other, variant = tag(choice)
        if base == other:
            if region == variant:
                return choice
            if not region or not variant:
                matches.append(choice)
    if len(matches) > 1:
        raise ValueError(f"文件语种 {declared} 同时匹配多个所选变体，请指定一个语向")
    return matches[0] if matches else None


def header_key(label, choices):
    text = normalized(label)
    known = aliases().get(text)
    if known or text in choices:
        return known or text
    # "English (Source)" and longer localized header names from older workbooks.
    name = planner._language_from_label(text)
    return language_key(name) if name else ""


def sheet_headers(doc):
    if doc.file_type == "excel":
        return {s["name"]: {c["index"]: str(c["header"]) for c in s["columns"]} for s in doc.structure["sheets"]}
    if doc.file_type in ("csv", "tsv", "psv"):
        return {"table": dict(enumerate(doc.structure.get("headers", [])))}
    return {}


def scoped_table_mappings(doc, aid, proposals, sources, targets):
    source_names = {language_key(name):name for name in sources}
    target_names = {language_key(name):name for name in targets}
    choices = set(source_names) | set(target_names)
    result = []
    by_sheet = sheet_headers(doc)
    for sheet, headers in by_sheet.items():
        langs = {i:header_key(h, choices) for i,h in headers.items()}
        suggested = [m for m in proposals if m.get("scope") in (sheet, "", None)]
        if proposals and not suggested:
            continue
        explicit_sources = [i for i,k in langs.items() if k in source_names]
        if not explicit_sources and len(source_names)==1:
            requested = next(iter(source_names))
            if "-" in requested:
                explicit_sources = [i for i,lang in langs.items() if lang==requested.split("-")[0]]
        marked_sources = [i for i,h in headers.items() if re.search(r"source|original|\bsrc\b|原文|源文",h,re.I)]
        for dest, header in headers.items():
            hint = next((m for m in suggested if m.get("target_column_index")==dest), {})
            if suggested and not hint:
                continue
            target = target_names.get(langs[dest])
            if not target and not langs[dest]:
                target = target_names.get(language_key(hint.get("language")))
                if not target and len(target_names)==1 and normalized(header) in {"译文","目标文本","翻译","target","translation","translated","tgt"}:
                    target = next(iter(target_names.values()))
            if not target or dest in explicit_sources+marked_sources and not hint:
                continue
            hinted = hint.get("source_column_index")
            if sources == ["none"]:
                origin = None
            elif len(explicit_sources)==1:
                origin = explicit_sources[0]
            elif hinted is not None and hinted in headers and hinted!=dest and (
                    not source_names or hinted in explicit_sources or not langs[hinted]):
                origin = hinted
            else:
                eligible = [i for i in marked_sources if not source_names or not langs[i] or langs[i] in source_names]
                if not eligible and not sources:
                    eligible = [i for i,lang in langs.items() if lang and lang not in target_names]
                if not eligible and len(headers)==2:
                    eligible = [i for i in headers if i!=dest and (not source_names or not langs[i] or langs[i] in source_names)]
                if len(eligible)!=1:
                    if not sources and len(headers)==1:
                        origin = None
                    else:
                        raise ValueError(f"{doc.filename} / {sheet} 无法确定所选源语种的原文列，请在对话中指定原文列。")
                else:
                    origin = eligible[0]
            if origin == dest:
                continue
            origin_language = source_names.get(langs.get(origin)) or (
                sources[0] if len(sources)==1 else hint.get("source_language") or "auto")
            result.append({**hint, "attachment_id":aid, "scope":sheet, "language":target,
                           "source_column_index":origin,"source_language":origin_language,
                           "target_column_index":dest,"reference_column_indexes":hint.get("reference_column_indexes",[
                               i for i,h in headers.items() if normalized(h) in {"context","key","id","description","备注","上下文"}])})
    return result
