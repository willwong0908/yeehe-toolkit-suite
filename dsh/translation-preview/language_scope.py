"""Resolve workbook columns against the language selection captured for the turn."""
import json
import re
import unicodedata
from pathlib import Path


def normalize(value):
    text = unicodedata.normalize("NFKC", str(value or "")).casefold().strip()
    return re.sub(r"[\s_]+", "-", text)


ALIASES = {
    normalize(label): code
    for code, labels in json.loads(Path(__file__).with_name("language-aliases.json").read_text("utf8")).items()
    for label in [code, *labels]
}
GENERIC_TARGET = {"target", "translation", "译文", "翻译", "目标语言", "译文列"}
GENERIC_SOURCE = {"source", "original", "原文", "源文", "源语言", "src", "原文列"}
TEXT_HEADERS = {"text", "texts", "content", "string", "str", "文本", "内容", "语句"}


def vacant(value):
    return value is None or (isinstance(value, str) and not value.strip())


def explicit(values):
    return {ALIASES.get(k, k) for v in values or [] if (k := normalize(v)) not in {"", "auto", "自动检测"}}


def column_language(header):
    value = normalize(header)
    if value in ALIASES:
        return ALIASES[value]
    # Common bilingual headers such as "English (Target)".
    value = re.sub(r"[-:(]*(target|source|translation|原文|译文)[-:)]*$", "", value)
    value = re.sub(r"^(target|source|translation|原文|译文)[-:(]+", "", value).strip("()-")
    return ALIASES.get(value, value)


def matches(code, selected):
    return code in selected or code.split("-")[0] in selected


def columns(headers, selected):
    sources, targets = explicit(selected.get("sourceLanguages")), explicit(selected.get("targetLanguages"))
    pairs = list(enumerate(headers, start=1))
    codes = [column_language(header) for header in headers]
    dst = [i for i, _ in pairs if matches(codes[i-1], targets)]
    if len(targets) == 1 and not dst:
        generic = [i for i, header in pairs if normalize(header) in GENERIC_TARGET]
        if len(generic) == 1:
            dst = generic
    src = [i for i, header in pairs if i not in dst and matches(codes[i-1], sources)]
    if not src and len(sources) == 1:
        code = next(iter(sources))
        if "-" in code:
            src = [i for i, _ in pairs if i not in dst and codes[i-1] == code.split("-")[0]]
    if not src:
        src = [i for i, header in pairs if i not in dst and normalize(header) in GENERIC_SOURCE]
    if not src:
        src = [i for i, header in pairs if i not in dst and normalize(header) in TEXT_HEADERS]
    if not src and not sources:
        # Supply a candidate for auto-detection. The all-language view remains available.
        candidates = [i for i, header in pairs if i not in dst and header != "ID" and codes[i-1] in ALIASES.values()]
        src = [i for i in candidates if codes[i-1] == codes[candidates[0]-1]]
    return src, dst, codes


def resolve_columns(headers, selected, hints=None):
    """Native headers supply the default. Chat column numbers apply only to this sheet and turn."""
    if hints and "targets" in hints:
        width = len(headers)
        src = hints["sourceCol"]
        targets = hints["targets"]
        dst = [target["column"] for target in targets]
        if not dst or type(src) is not int or not 1 <= src <= width or src in dst or len(set(dst)) != len(dst):
            raise ValueError("工作表映射的原文列或译文列无效")
        if any(type(index) is not int or not 1 <= index <= 16384 for index in dst):
            raise ValueError("译文列超出 Excel 范围")
        appended = sorted(index for index in dst if index > width)
        if appended != list(range(width + 1, width + 1 + len(appended))):
            raise ValueError("新增译文列应紧接工作表已有列")
        codes = [""] * max(width, max(dst))
        for index, label, field in [(src, hints["sourceLanguage"], "sourceLanguages"),
                                    *((t["column"], t["language"], "targetLanguages") for t in targets)]:
            detected = explicit([label])
            if not detected:
                raise ValueError("请根据工作表确定映射语种")
            code = detected.pop()
            allowed = explicit(selected.get(field))
            if allowed and not matches(code, allowed) and not any(v.split("-")[0] == code for v in allowed):
                raise ValueError("映射语种与本轮所选语种不符")
            if hints["headerRow"] and index <= width:
                header = column_language(headers[index-1])
                if header in ALIASES.values() and not (matches(header, {code}) or matches(code, {header})):
                    raise ValueError("映射语种与该列表头语种不符")
            codes[index-1] = code
        return [src], dst, codes
    src, dst, codes = columns(headers, selected)
    # A project direction may be regional while a workbook header is generic (e.g. 简体中文 and zh).
    # Never substitute another explicitly labelled variant or assign one column to two target variants.
    for active, field, opposite in ((dst, 'targetLanguages',src), (src, 'sourceLanguages',dst)):
        allowed = explicit(selected.get(field))
        if not active and len(allowed) == 1:
            variant = next(iter(allowed))
            if '-' in variant:
                active.extend(i for i, code in enumerate(codes,1) if i not in opposite and code == variant.split('-')[0])
    if not hints:
        return src, dst, codes
    for field, known, chosen in (('sourceCol', 'sourceLanguages', src), ('targetCol', 'targetLanguages', dst)):
        index = hints.get(field)
        if index is None:
            continue
        if type(index) is not int or not 1 <= index <= len(headers):
            raise ValueError('对话指定的列号不在工作表中')
        code, allowed = codes[index-1], explicit(selected.get(known))
        if code in ALIASES.values() and allowed and not matches(code, allowed):
            if not any(value.split('-')[0] == code for value in allowed):
                raise ValueError(f'指定列 {index} 的表头语种与本轮所选语种不符')
        chosen[:] = [index]
    if set(src) & set(dst):
        raise ValueError('原文列与译文列重复，请在对话中说明要使用的列号')
    return src, dst, codes
