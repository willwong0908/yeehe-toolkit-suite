"""Offset-based translation of UTF text, Markdown, subtitles and JSON resources."""

import codecs
from collections import Counter
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile


JSON_TYPES = {".json", ".jsonl", ".ndjson"}
SUBTITLES = {".srt", ".vtt"}
MD = {".md", ".markdown"}
EXTENSIONS = JSON_TYPES | SUBTITLES | MD | {".txt"}
DECODER = json.JSONDecoder()
VARIABLE = re.compile(
    r"\{\{[^{}\r\n]+\}\}|\$\{[^{}\r\n]+\}|\{(?:[A-Za-z_][\w.:-]*|\d+)(?:,[^{}\r\n]+)?\}"
    r"|%(?:\d+\$)?[-+0 #]*\d*(?:\.\d+)?[sdifouxXeEgGc]|\\[nrt]|%%"
)
MARK = re.compile(r"⟦\d+⟧")
TAG = r"</?[A-Za-z][^<>\r\n]*>|&(?:#\d+|#x[0-9a-fA-F]+|[A-Za-z][\w]+);"
URL = r"""(?:https?://|mailto:)[^\s<>()]+"""
CUE_MARKUP = re.compile(TAG + r"|<\d{2}:[^<>\r\n]+>|\{\\[^{}\r\n]+\}|⟦\d+⟧")
# Links with balanced parentheses and reference identifiers remain literal.
MD_SYNTAX = re.compile(
    r"(?P<code>\x60+)[^\r\n]*?(?P=code)|\\[^\w\s]|!?\[[^\[\]\r\n]*\](?:\[\]|(?![\[(]))"
    r"|!?\[|\]\((?:[^()\r\n]|\([^()\r\n]*\))*\)"
    r"|\]\[[^\]\r\n]*\]|\]|(?<!\w)_+(?!\s)|(?<!\s)_+(?!\w)|\*+|~~+|\|"
    r"|<!--.*?-->|<https?://[^>]+>|" + TAG + "|" + URL + r"|\{#[\w.:-]+\}|⟦\d+⟧"
)
MD_PREFIX = re.compile(r"(?:(?:>[ \t]?)+[ \t]*)?(?:#{1,6}\s+|(?:[-*+]|\d+[.)])\s+(?:\[[ xX]\]\s+)?)?")
TIMING = re.compile(
    r"^(?:\d{2,}:)?\d{2}:\d{2}[,.]\d{3}[ \t]+-->[ \t]+"
    r"(?:\d{2,}:)?\d{2}:\d{2}[,.]\d{3}(?:[ \t]+.*)?$"
)


def decode(data):
    for bom, codec in ((codecs.BOM_UTF32_LE, "utf-32-le"), (codecs.BOM_UTF32_BE, "utf-32-be"),
                       (codecs.BOM_UTF8, "utf-8"), (codecs.BOM_UTF16_LE, "utf-16-le"),
                       (codecs.BOM_UTF16_BE, "utf-16-be")):
        if data.startswith(bom):
            return data[len(bom):].decode(codec), bom, codec
    if b"\0" in data:
        raise ValueError("无法识别文本编码，请使用 UTF-8 或带 BOM 的 Unicode 文件")
    return data.decode("utf-8"), b"", "utf-8"


def lines(text):
    return [(m.start(), m.group()) for m in re.finditer(r"[^\r\n]*(?:\r\n|\r|\n|$)", text)
            if m.group()]


def trim(text, start, stop):
    while start < stop and text[start].isspace():
        start += 1
    while stop > start and text[stop-1].isspace():
        stop -= 1
    return start, stop


@dataclass
class Piece:
    start: int
    end: int
    id: str
    value: str
    tokens: list
    syntax: re.Pattern | None = None

    def translate(self, values):
        target = values[self.id]
        if not isinstance(target, str) or not target.strip() or "\n" in target or "\r" in target:
            raise ValueError(f"译文为空或改变了行结构：{self.id}")
        markers = [f"⟦{i}⟧" for i in range(1, len(self.tokens) + 1)]
        if MARK.findall(target) != markers:
            raise ValueError(f"译文未完整保留格式标记：{self.id}")
        if self.syntax and self.syntax.search(MARK.sub("", target)):
            raise ValueError(f"译文引入了未映射的格式或标记：{self.id}")
        if Counter(VARIABLE.findall(self.value)) != Counter(VARIABLE.findall(target)):
            raise ValueError(f"译文未保留占位符：{self.id}")
        return MARK.sub(lambda m: self.tokens[int(m.group()[1:-1]) - 1], target)


def piece(text, start, end, id_, syntax=None, source_mode=False):
    start, end = trim(text, start, end)
    source = text[start:end]
    syntax = syntax or MARK
    has_protected = bool(VARIABLE.search(source) or re.search(TAG, source))
    if not (source_mode and has_protected) and not any(ch.isalpha() for ch in VARIABLE.sub("", syntax.sub("", source))):
        return None
    if source_mode:
        return Piece(start, end, id_, source, [])
    tokens = []

    def keep(match):
        tokens.append(match.group())
        return f"⟦{len(tokens)}⟧"

    return Piece(start, end, id_, syntax.sub(keep, source), tokens, syntax)


def publish(path, data):
    path = Path(path).resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        temp = Path(handle.name)
        try:
            handle.write(data)
        except BaseException:
            handle.close()
            temp.unlink(missing_ok=True)
            raise
    try:
        if os.name == "nt":
            os.rename(temp, path)
        else:
            os.link(temp, path)
    finally:
        temp.unlink(missing_ok=True)
    return str(path)


def apply(text, edits):
    offset = 0
    result = []
    for start, end, replacement in edits:
        result.extend((text[offset:start], replacement))
        offset = end
    result.append(text[offset:])
    return "".join(result)


def markdown_ranges(text, skipped):
    fence = None
    comment = False
    html = False
    front = False
    entries = lines(text)
    for n, (offset, raw) in enumerate(entries, 1):
        body = raw.rstrip("\r\n")
        stripped = body.lstrip()
        if n == 1 and stripped == "---" and any(
            line.rstrip("\r\n") in {"---", "..."} for _, line in entries[1:]
        ):
            front = True
            continue
        if front:
            if stripped in {"---", "..."}:
                front = False
            continue
        # Strip blockquote leaders before detecting nested fences.
        rest = re.sub(r"^(?:[ \t]*>[ \t]?)+", "", body).lstrip()
        open_fence = re.match(r"(\x60{3,}|~{3,})", rest)
        if fence:
            if rest.rstrip() and set(rest.rstrip()) == {fence[0]} and len(rest.rstrip()) >= len(fence):
                fence = None
            continue
        if open_fence:
            fence = open_fence.group()
            continue
        if comment or ("<!--" in body and "-->" not in body.split("<!--", 1)[1]):
            comment = "-->" not in body
            skipped["rawMarkupLines"] += 1
            continue
        if html:
            if not stripped:
                html = False
            else:
                skipped["rawMarkupLines"] += 1
                continue
        if re.match(r"^</?(?:pre|script|style|div|table|section|details|ul|ol|p)(?:\s|>|/)", stripped, re.I):
            html = True
            skipped["rawMarkupLines"] += 1
            continue
        if not stripped or body.startswith(("    ", "\t")) or re.match(r"^ {0,3}\[[^\]]+\]:", body):
            continue
        a, b = trim(text, offset, offset + len(body))
        a += MD_PREFIX.match(text[a:b]).end()
        tail = re.search(r"[ \t]+#+[ \t]*$", text[a:b])
        if stripped.startswith("#") and tail:
            b = a + tail.start()
        yield a, b, n


def subtitle_ranges(text, extension):
    entries = lines(text)
    groups = []
    block = []
    for i, (start, raw) in enumerate(entries, 1):
        line = raw.rstrip("\r\n")
        if line.strip():
            block.append((start, line, i))
        elif block:
            groups.append(block)
            block = []
    if block:
        groups.append(block)
    if extension == ".vtt":
        if not groups or not re.fullmatch(r"WEBVTT(?:[ \t].*)?", groups[0][0][1]):
            raise ValueError("WebVTT 缺少有效文件头")
        if any("-->" in row[1] for row in groups[0]):
            raise ValueError("WebVTT 文件头与字幕之间缺少空行")
        groups = groups[1:]
    for group in groups:
        head = group[0][1].strip()
        if extension == ".vtt" and (head in {"STYLE", "REGION"} or re.match(r"NOTE(?:\s|$)", head)):
            continue
        index = next((i for i, row in enumerate(group[:2]) if TIMING.fullmatch(row[1].strip())), None)
        if index is None:
            raise ValueError(f"无法识别第 {group[0][2]} 行附近的字幕时间轴")
        for start, line, n in group[index+1:]:
            if "-->" in line:
                raise ValueError(f"第 {n} 行附近的字幕缺少空行分隔")
            yield start, start + len(line), n


def pointer_key(value):
    # Also escape literal asterisks, reserving * for array items.
    return value.replace("~", "~0").replace("/", "~1").replace("*", "~2")


def json_items(text, extension):
    items = []
    has_objects = False
    ws = re.compile(r"[ \t\r\n]*").match

    def walk(i, path):
        nonlocal has_objects
        i = ws(text, i).end()
        token = text[i:i + 1]
        if token == "{":
            has_objects = True
            i = ws(text, i + 1).end()
            keys = set()
            while text[i:i+1] != "}":
                key, i = DECODER.raw_decode(text, i)
                if not isinstance(key, str) or key in keys:
                    raise ValueError("JSON 对象字段重复或无效")
                keys.add(key)
                i = ws(text, i).end()
                if text[i:i+1] != ":":
                    raise ValueError("JSON 字段缺少冒号")
                i = ws(text, walk(i + 1, path + "/" + pointer_key(key))).end()
                if text[i:i+1] == "}":
                    break
                if text[i:i+1] != ",":
                    raise ValueError("JSON 字段之间缺少逗号")
                i = ws(text, i + 1).end()
                if text[i:i+1] == "}":
                    raise ValueError("JSON 对象尾部存在多余逗号")
            return i + 1
        if token == "[":
            i = ws(text, i + 1).end()
            while text[i:i+1] != "]":
                i = ws(text, walk(i, path + "/*")).end()
                if text[i:i+1] == "]":
                    break
                if text[i:i+1] != ",":
                    raise ValueError("JSON 数组项之间缺少逗号")
                i = ws(text, i + 1).end()
                if text[i:i+1] == "]":
                    raise ValueError("JSON 数组尾部存在多余逗号")
            return i + 1
        value, end = DECODER.raw_decode(text, i)
        if isinstance(value, str):
            items.append((i, end, path, value))
        return end

    if extension == ".json":
        end = walk(0, "")
        if text[end:].strip():
            raise ValueError("JSON 尾部存在多余数据")
    else:
        for start, raw in lines(text):
            if not raw.strip():
                continue
            end = walk(start, "")
            line_end = start + len(raw.rstrip("\r\n"))
            if end > line_end or text[end:line_end].strip():
                raise ValueError("JSONL 每行只支持一个完整的 JSON 值")
    return items, has_objects


def selected_fields(fields, counts):
    if not isinstance(fields, list) or not fields or not all(isinstance(f, str) for f in fields):
        raise ValueError("JSON 字段选择无效，请重新读取字段列表")
    selected = set()
    for pattern in fields:
        parts = pattern.split("/")
        if "*" not in parts:
            matches = {pattern} & counts.keys()
        else:
            matches = {key for key in counts if len(parts) == len(key.split("/"))
                       and all(wanted in ("*", actual) for wanted, actual in zip(parts, key.split("/")))}
        if not matches:
            raise ValueError("JSON 字段选择无效，请重新读取字段列表")
        selected.update(matches)
    return selected


def run(request):
    action = request["op"]
    if action not in {"read", "export"}:
        raise ValueError("未知文件操作")
    source_mode = request.get("mode") == "source"
    if source_mode and action != "read":
        raise ValueError("源文模式仅用于读取")
    path = Path(request["input"])
    suffix = Path(request.get("fileName") or path.name).suffix.lower()
    if suffix not in EXTENSIONS:
        raise ValueError("不支持此文本格式")
    raw = path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if (action == "export" or request.get("expectedHash") is not None) and request.get("expectedHash") != digest:
        raise ValueError("源文件已变化或缺少源文件校验值，请重新读取")
    text, bom, codec = decode(raw)
    groups = []
    skipped = Counter()
    if suffix in JSON_TYPES:
        items, objects = json_items(text, suffix)
        counts = Counter(key for _, _, key, _ in items)
        fields = request.get("fields")
        if objects and fields is None and counts:
            if action == "export":
                raise ValueError("请先选择 JSON 翻译字段")
            prefix = request.get("fieldPrefix", "")
            options = sorted(key for key in counts if key.startswith(prefix))
            dictionaries = Counter(key.rsplit("/", 1)[0] for key in options if key and not key.endswith("/*"))
            offset = max(0, int(request.get("fieldOffset", 0)))
            page = options[offset:offset+40]
            examples = {}
            wanted = set(page)
            for _, _, key, value in items:
                if key in wanted:
                    examples[key] = value[:72]
                    wanted.remove(key)
                    if not wanted:
                        break
            return {"state": "needs_selection", "hash": digest, "segments": [], "fieldCount": len(options),
                    "fieldExamples": examples,
                    "fields": [{"path": key, "count": counts[key]} for key in page],
                    "fieldGroups": [{"path": group + "/*", "distinctFields": n}
                                    for group, n in dictionaries.most_common(10) if n > 1],
                    "nextOffset": offset+len(page) if offset+len(page) < len(options) else None}
        selected = selected_fields(fields, counts) if fields is not None else set(counts)
        for i, (start, end, key, value) in enumerate(items, 1):
            if key not in selected:
                continue
            pieces = []
            for j, (pos, row) in enumerate(lines(value), 1):
                unit = piece(value, pos, pos + len(row.rstrip("\r\n")), f"j{i}.{j}", source_mode=source_mode)
                if unit:
                    pieces.append(unit)
            if pieces:
                groups.append((start, end, value, key, pieces))
    else:
        if suffix in MD:
            ranges, syntax = markdown_ranges(text, skipped), MD_SYNTAX
        elif suffix in SUBTITLES:
            ranges, syntax = subtitle_ranges(text, suffix), CUE_MARKUP
        else:
            ranges = ((start, start + len(row.rstrip("\r\n")), i)
                      for i, (start, row) in enumerate(lines(text), 1))
            syntax = None
        pieces = []
        for start, end, line in ranges:
            unit = piece(text, start, end, f"l{line}", syntax, source_mode)
            if unit:
                pieces.append(unit)
        if pieces:
            groups.append((0, len(text), text, None, pieces))
    rows = [{"id": p.id, "text": p.value, **({"context": key} if key else {})}
            for _, _, _, key, pieces in groups for p in pieces]
    if not rows:
        raise ValueError("所选文件或字段中没有可翻译的文本")
    warnings = ["保留了原始 HTML 区块或注释行。"] if skipped else []
    if action == "read":
        return {"hash": digest, "segments": rows, "skipped": skipped, "warnings": warnings}
    values = request["translations"]
    if not isinstance(values, dict) or values.keys() != {r["id"] for r in rows}:
        raise ValueError("译文编号与源文件条目不一致")
    edits = []
    for start, end, value, _, pieces in groups:
        changed = apply(value, [(p.start, p.end, p.translate(values)) for p in pieces])
        if suffix in JSON_TYPES:
            if changed == value:
                continue
            changed = json.dumps(changed, ensure_ascii=False)
        edits.append((start, end, changed))
    result = apply(text, edits)
    output = publish(request["output"], bom + result.encode(codec))
    return {"hash": digest, "written": len(rows), "file": output, "skipped": skipped, "warnings": warnings}


if __name__ == "__main__":
    try:
        print(json.dumps(run(json.load(sys.stdin)), ensure_ascii=False))
    except (ValueError, OSError, RecursionError, KeyError, TypeError) as error:
        sys.exit(str(error))
