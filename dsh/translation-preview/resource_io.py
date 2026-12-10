"""Read GNU gettext catalogs and fill empty singular translations in a new .po."""
import codecs
from collections import Counter
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re
import sys

from text_io import TAG, VARIABLE, lines, publish


DIRECTIVE = re.compile(r'(msgctxt|msgid_plural|msgid|msgstr(?:\[\d+\])?)\s+(.+)')
QUOTED = re.compile(r'"(?:[^"\\]|\\.)*"')
ESCAPES = {'\\': '\\', '"': '"', 'n': '\n', 'r': '\r', 't': '\t', 'a': '\a',
           'b': '\b', 'v': '\v', 'f': '\f', '?': '?', "'": "'"}
ENCODE = {v: '\\' + k for k, v in ESCAPES.items() if k not in {"'", '?'}}
CHARSET = re.compile(r'(?im)^(Content-Type:[^\r\n]*?charset\s*=\s*)([\w.-]+)')
LANG = re.compile(r'(?im)^Language:[ \t]*([^\r\n]*)')
PARAM = re.compile(r'%\([^)]+\)[#0 +\-]*\d*(?:\.\d+)?[diouxXeEfFgGcrsa]|'
                   r'%(?:\d+\$)?[-+#0 \']*(?:\*|\d+)?(?:\.(?:\*|\d+))?(?:hh|ll|[hljztL])?[diuoxXfFeEgGaAcspn]|'
                   r'\{(?:\w+(?:[.:\[\]!\w-]+)?|)\}|' + VARIABLE.pattern + '|' + TAG)


@dataclass
class Field:
    start: int
    end: int
    text: str


def unquote(value, num):
    if not QUOTED.fullmatch(value):
        raise ValueError(f'PO 第 {num} 行的字符串格式无效。')

    def escape(m):
        if m[1] not in ESCAPES:
            raise ValueError(f'PO 第 {num} 行使用无法安全解码的转义字符。')
        return ESCAPES[m[1]]
    return re.sub(r'\\(.)', escape, value[1:-1])


def catalog(text):
    """Index field spans without rewriting comments, obsolete entries or whitespace."""
    records, fields, flags, keys = [], {}, set(), set()
    current = None

    def finish():
        nonlocal current
        if fields:
            plural = 'msgid_plural' in fields
            targets = [name for name in fields if name.startswith('msgstr')]
            if ('msgid' not in fields or not targets or
                    (plural and 'msgstr' in targets) or (not plural and targets != ['msgstr'])):
                raise ValueError('PO 条目缺少原译文或使用了不一致的复数格式。')
            key = (fields.get('msgctxt').text if 'msgctxt' in fields else None, fields['msgid'].text)
            if key in keys:
                raise ValueError('PO 有重复的 msgctxt/msgid，无法确定译文条目。')
            keys.add(key)
            records.append((dict(fields), frozenset(flags)))
        fields.clear()
        flags.clear()
        current = None

    for num, (offset, raw) in enumerate(lines(text), 1):
        value = raw.strip()
        if not value or value.startswith('#'):
            if fields or not value:
                finish()
            if value.startswith('#,'):
                flags.update(part.strip() for part in value[2:].split(','))
            elif value.startswith('#~'):
                flags.clear()
            continue
        m = DIRECTIVE.fullmatch(value)
        if m:
            name = m[1]
            if name in {'msgid', 'msgctxt'} and any(k.startswith('msgstr') for k in fields):
                finish()
            if name in fields:
                raise ValueError(f'PO 第 {num} 行重复声明 {name}。')
            current = Field(offset, offset + len(raw.rstrip('\r\n')), unquote(m[2], num))
            fields[name] = current
        elif current is not None and value.startswith('"'):
            current.text += unquote(value, num)
            current.end = offset + len(raw.rstrip('\r\n'))
        else:
            raise ValueError(f'无法识别 PO 第 {num} 行的条目。')
    finish()
    if not records:
        raise ValueError('没有可识别的 gettext 条目。')
    return records


def metadata(records):
    return next((f['msgstr'] for f, _ in records if not f['msgid'].text and 'msgctxt' not in f), None)


def field_string(value, newline):
    def quoted(s):
        return '"' + ''.join(ENCODE.get(ch, ch) for ch in s) + '"'
    if '\n' not in value:
        return 'msgstr ' + quoted(value)
    return 'msgstr ""' + newline + newline.join(quoted(part) for _, part in lines(value))


def run(request):
    source = Path(request['input'])
    suffix = Path(request.get('fileName') or source.name).suffix.lower()
    op, mode = request['op'], request.get('mode', 'translate')
    if suffix not in {'.po', '.pot'} or op not in {'read', 'export'} or mode not in {'source','review','translate'}:
        raise ValueError('需要受支持的 gettext PO/POT 操作。')
    if op == 'export' and mode != 'translate':
        raise ValueError('只有翻译任务可以生成 PO 文件。')
    raw = source.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if (op == 'export' or 'expectedHash' in request) and request.get('expectedHash') != digest:
        raise ValueError('PO 源文件已变化或缺少校验值，请重新读取。')
    has_bom = raw.startswith(codecs.BOM_UTF8)
    body = raw[len(codecs.BOM_UTF8):] if has_bom else raw
    # Parse the ASCII directive syntax before trusting a Content-Type header.
    # For multibyte encodings a trail byte can look like an escape character;
    # scan only the header stanza in that pass.
    match = re.search(rb'(?m)^msgid[ \t]+""[ \t]*\r?\n[ \t]*msgstr[ \t]+("[^\r\n]*")((?:\r?\n[ \t]*"[^\r\n]*")*)', body)
    initial = metadata(catalog(match[0].decode('latin-1'))) if match else None
    encoding_field = CHARSET.search(initial.text) if initial else None
    try:
        codec = codecs.lookup(encoding_field[2] if encoding_field and encoding_field[2].lower() != 'charset' else 'utf-8').name
    except LookupError as exc:
        raise ValueError('PO 声明了无法识别的字符集。') from exc
    if has_bom and codec != 'utf-8':
        raise ValueError('PO 的 UTF-8 BOM 与声明字符集冲突。')
    text = body.decode(codec)
    entries = catalog(text)
    header = metadata(entries)
    old_meta = header.text if header else ''
    lang_header = LANG.search(old_meta)
    declared = lang_header[1].strip() if lang_header else ''
    selected = request.get('targetLanguage') or ''
    if selected and (not isinstance(selected,str) or not re.fullmatch(r'[A-Za-z]{2,8}(?:[-_][A-Za-z0-9]{1,8})*', selected)):
        raise ValueError('PO 目标语言需要语言代码，例如 en-US。')
    left, right = declared.lower().replace('_','-'), selected.lower().replace('_','-')
    if suffix == '.pot' and declared.upper() == 'LANGUAGE':
        declared = left = ''
    if left and right and left != right and left != right.split('-')[0] and right != left.split('-')[0]:
        raise ValueError('PO 声明的目标语言与所选语向不一致。')
    rows, writable, skipped = [], {}, Counter()
    for i, (fields, flags) in enumerate(entries, 1):
        key = fields['msgid'].text
        if not key:
            continue
        row = {'id': f'p{i}', 'text': key}
        if 'msgctxt' in fields:
            row['context'] = fields['msgctxt'].text
        if 'msgid_plural' in fields:
            if mode == 'source':
                rows.extend([row, {**row, 'id': f'p{i}.plural', 'text':fields['msgid_plural'].text}])
            else:
                skipped['pluralEntries'] += 1
            continue
        previous = fields['msgstr']
        if mode == 'translate' and ('fuzzy' in flags or previous.text != ''):
            skipped['fuzzyOrTranslated'] += 1
            continue
        if mode == 'review' and not previous.text.strip():
            skipped['missingTarget'] += 1
            continue
        if previous.text:
            row['target'] = previous.text
        rows.append(row)
        writable[row['id']] = previous
    warnings = []
    if skipped['pluralEntries']:
        warnings.append(f"有 {skipped['pluralEntries']} 个复数条目。自动翻译和审校仅处理单数；复数需按目标语言的 Plural-Forms 单独处理。")
        if suffix == '.pot' and mode == 'translate':
            raise ValueError('此 POT 含复数条目。请先使用 gettext 为目标语言初始化复数规则和 PO 文件。')
    info = {'hash':digest,'sourceLanguage':'','targetLanguage':declared or selected,'warnings':warnings,'skipped':dict(skipped)}
    if op == 'read':
        return {**info, 'segments':rows}
    supplied = request.get('translations')
    if not rows or not isinstance(supplied, dict) or supplied.keys() != writable.keys():
        raise ValueError('PO 译文编号与可写单数条目不匹配。' + ' '.join(warnings))
    target = declared or selected
    if not target:
        raise ValueError('请提供 PO 的目标语言。')
    newline_match = re.search(r'\r\n|\r|\n', text)
    newline = newline_match[0] if newline_match else '\n'
    edits = []
    for row in rows:
        value = supplied[row['id']]
        if not isinstance(value, str) or not value.strip() or '\0' in value:
            raise ValueError(f"PO 译文为空或包含无效字符：{row['id']}。")
        before, after = PARAM.findall(row['text']), PARAM.findall(value)
        # Unnumbered printf arguments are bound by position; tag nesting is ordered.
        def ordered(params):
            return [p for p in params if p.startswith('<') or (p.startswith('%') and
                    not p.startswith(('%%', '%(')) and not re.match(r'%\d+\$', p))]
        if Counter(before) != Counter(after) or ordered(before) != ordered(after):
            raise ValueError(f"PO 译文的占位符或标签与原文不一致：{row['id']}。")
        field = writable[row['id']]
        edits.append((field.start, field.end, field_string(value, newline)))
    meta = old_meta
    if suffix == '.pot':
        meta = re.sub(r'(?im)^Plural-Forms:[^\r\n]*(?:INTEGER|EXPRESSION)[^\r\n]*\n?', '', meta)
    if not declared:
        line = 'Language: ' + target.replace('-','_')
        meta = LANG.sub(lambda _:line,meta,1) if lang_header else meta.rstrip('\n') + ('\n' if meta else '') + line + '\n'
    if not CHARSET.search(meta):
        meta = meta.rstrip('\n') + '\nContent-Type: text/plain; charset=UTF-8\n'
    elif encoding_field and encoding_field[2].upper() == 'CHARSET':
        meta = CHARSET.sub(lambda m:m[1]+'UTF-8',meta,1)
    if meta != old_meta:
        if header:
            edits.append((header.start, header.end, field_string(meta,newline)))
        else:
            edits.append((0, 0, 'msgid ""'+newline+field_string(meta,newline)+newline+newline))
    pieces, cursor = [], 0
    for start,end,replacement in sorted(edits):
        pieces.extend((text[cursor:start],replacement))
        cursor = end
    pieces.append(text[cursor:])
    out = Path(request['output'])
    if out.suffix.lower() != '.po':
        raise ValueError('gettext 交付文件需使用 .po 扩展名。')
    data = (codecs.BOM_UTF8 if has_bom else b'') + ''.join(pieces).encode(codec)
    return {**info,'file':publish(out,data),'written':len(rows)}


if __name__ == '__main__':
    try:
        print(json.dumps(run(json.load(sys.stdin)), ensure_ascii=False))
    except (KeyError, OSError, TypeError, ValueError) as exc:
        sys.exit(str(exc))
