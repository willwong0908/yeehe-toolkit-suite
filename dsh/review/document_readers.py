"""Register the review-specific view of document adapters shipped with the desktop app."""

from functools import lru_cache
from pathlib import Path
import json
import os
import re
import runpy
import sys
from itertools import groupby

from term_extractor_app.ai_review.readers import BaseReader, ReaderError, build_default_registry, decode_text, file_sha256
from term_extractor_app.ai_review.types import ReaderBlock, ReaderDocument


def excerpt(record, keys, offset=0):
    result = dict(record)
    for key in keys:
        text = result.get(key)
        if isinstance(text, str):
            result[key] = text[offset:offset+320]
            if len(text) > offset+320:
                result["nextTextOffset"] = offset+320
    return result


def block_excerpt(block, offset=0):
    result = excerpt(block, ("text",), offset)
    if block.get("metadata"):
        metadata = excerpt(block["metadata"], ("source_text",), offset)
        if "nextTextOffset" in metadata:
            result["nextTextOffset"] = metadata.pop("nextTextOffset")
        result["metadata"] = metadata
    return result


def manifest_preview(manifest):
    if "samples" not in manifest:
        return manifest
    return {**manifest, "samples":[block_excerpt(sample) for sample in manifest["samples"]]}


@lru_cache(maxsize=3)
def adapter(script):
    parent = Path(__file__).resolve().parent.parent
    locations = [parent / "dsh-translation-preview", parent / "translation-preview"]
    if os.environ.get("YEEHE_DSH_REPO"):
        locations.append(Path(os.environ["YEEHE_DSH_REPO"]) / "dsh" / "translation-preview")
    for directory in locations:
        path = directory / (script + ".py")
        if path.is_file():
            sys.path.insert(0, str(directory))
            try:
                return runpy.run_path(str(path))["run"]
            finally:
                sys.path.remove(str(directory))
    raise ReaderError("未安装文件读写组件：" + script)


class DocumentReader(BaseReader):
    def __init__(self, script, extensions, kind):
        self.script, self.extensions, self.name = script, extensions, kind

    def read(self, path, original_filename):
        bilingual = self.name in {"xliff", "gettext"}
        data = adapter(self.script)({"op": "read", "input": str(path), "fileName": original_filename,
                                     "mode": "review" if bilingual else "source"})
        blocks = []
        structure = {"source_language": data.get("sourceLanguage", ""), "target_language": data.get("targetLanguage", "")}
        for row in data["segments"]:
            metadata = {"source_text": row["text"], **structure} if bilingual else {}
            blocks.append(ReaderBlock(pointer=row["id"], text=row["target"] if bilingual else row["text"],
                                      language_hint=structure["target_language"], metadata=metadata))
        if not blocks:
            raise ReaderError("文件中没有可审校的非空译文")
        return ReaderDocument(self.name, self.name, original_filename, data["hash"], structure, blocks, data.get("warnings", []))


class JsonLinesReader(BaseReader):
    name = "jsonl"
    extensions = (".jsonl", ".ndjson")

    def read(self, path, original_filename):
        text, encoding = decode_text(path.read_bytes())
        blocks = []
        indexes = {}
        record_fields = False

        def fields(value, pointer):
            if isinstance(value, dict):
                for name, child in value.items():
                    key = name.replace("~", "~0").replace("/", "~1")
                    yield from fields(child, f"{pointer}/{key}")
            elif isinstance(value, list):
                for index, child in enumerate(value):
                    yield from fields(child, f"{pointer}/{index}")
            elif isinstance(value, str) and value.strip():
                yield pointer, value

        def unique(pairs):
            data = dict(pairs)
            if len(data) != len(pairs):
                raise ReaderError("JSONL 对象内有重复字段")
            return data

        for n, line in enumerate(re.split(r"\r\n|\r|\n", text), 1):
            if not line.strip():
                continue
            try:
                record = json.loads(line, object_pairs_hook=unique)
            except ValueError as e:
                raise ReaderError(f"JSONL 第 {n} 行不是有效记录") from e
            record_fields |= isinstance(record, (dict, list))
            for pointer, value in fields(record, ""):
                column = indexes.setdefault(pointer, len(indexes))
                blocks.append(ReaderBlock(f"line:{n}{pointer}", value, pointer,
                                          metadata={"row": n, "column_index": column, "header": pointer}))
        if not blocks:
            raise ReaderError("JSONL 文件中没有可读取的字符串")
        structure = {"encoding": encoding, "headers": list(indexes), "requiresFieldSelection": record_fields}
        return ReaderDocument(self.name, self.name, original_filename, file_sha256(path), structure, blocks)


def review_registry(layouts=None):
    registry = build_default_registry(layouts)
    registry.register(DocumentReader("text_io", (".srt", ".vtt", ".markdown"), "text"))
    registry.register(DocumentReader("structured_io", (".html", ".htm", ".resx"), "document"))
    registry.register(DocumentReader("localization_io", (".sdlxliff", ".mqxliff"), "xliff"))
    registry.register(DocumentReader("resource_io", (".po", ".pot"), "gettext"))
    registry.register(JsonLinesReader())
    return registry


def validate_jsonl_map(document, mappings):
    if not document.structure["requiresFieldSelection"] and not mappings:
        return
    if not mappings:
        raise ValueError("请根据 JSONL 的字段样本指定待审译文字段，可同时指定同一行的原文字段")
    count = len(document.structure["headers"])
    for m in mappings:
        target, source = m.get("target_column_index"), m.get("source_column_index")
        if (m.get("scope") not in (None, "", "table") or type(target) is not int or not 0 <= target < count
                or source is not None and (type(source) is not int or not 0 <= source < count or source == target)):
            raise ValueError("JSONL 映射需填写有效且不同的原译字段索引，scope 使用 table")


def jsonl_page(path, filename, sheet, offset, limit):
    from term_extractor_app.excel_streaming import page
    if sheet not in (None, "table"):
        raise ValueError("JSONL 的 scope 为 table")
    doc = JsonLinesReader().read(path, filename)
    headers = doc.structure["headers"]

    def rows():
        for n, blocks in groupby(doc.blocks, key=lambda block: block.metadata["row"]):
            cells = [""] * len(headers)
            for block in blocks:
                cells[block.metadata["column_index"]] = block.text
            yield n, cells

    return {"sheets": ["table"], "headers": headers, "tables": [{"name": "table", **page(rows(), offset, limit)}]}
