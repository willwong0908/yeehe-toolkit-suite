"""Local document readers shared by chat previews and the classic extraction worker."""
import hashlib
import json
import os
import runpy
import sqlite3
import sys
import tempfile
from contextlib import closing
from functools import lru_cache
from pathlib import Path

HERE = Path(__file__).resolve().parent
ADAPTERS = {
    **dict.fromkeys((".txt", ".md", ".markdown", ".srt", ".vtt", ".json", ".jsonl", ".ndjson"), "text_io"),
    **dict.fromkeys((".pptx", ".pdf", ".html", ".htm", ".xml", ".resx"), "structured_io"),
    **dict.fromkeys((".xlf", ".xliff", ".mqxliff", ".sdlxliff"), "localization_io"),
    **dict.fromkeys((".po", ".pot"), "resource_io"),
    ".docx": "docx_io",
}
TABLES = {".xls", ".xlsx", ".xlsm", ".csv", ".tsv", ".psv"}
OFFICE = {".doc":".docx", ".odt":".docx", ".ppt":".pptx", ".odp":".pptx", ".ods":".xlsx"}
ALLOWED = ADAPTERS.keys() | TABLES | OFFICE.keys()


def file_suffix(name):
    suffix = Path(name).suffix.casefold()
    return OFFICE.get(suffix, suffix)


def check_conversion(path, name):
    expected = OFFICE.get(Path(name).suffix.casefold())
    if expected and path.suffix.casefold() != expected:
        raise ValueError("此文件需要桌面版 Office 转换组件，请先转换为 "+expected+" 再读取。")


@lru_cache
def load_reader(module):
    locations = [HERE.parent / "dsh-translation-preview", HERE.parent / "translation-preview"]
    repo = os.environ.get("YEEHE_DSH_REPO")
    if repo:
        locations.append(Path(repo) / "dsh/translation-preview")
    for folder in locations:
        script = folder / (module + ".py")
        if script.is_file():
            if str(folder) not in sys.path:
                sys.path.insert(0, str(folder))
            return runpy.run_path(str(script))["run"]
    raise ValueError(f"安装目录缺少文件读取器 {module}。")


def read(path, name, options):
    check_conversion(path, name)
    suffix = file_suffix(name)
    module = ADAPTERS[suffix]
    request = {k:options[k] for k in ("fields", "fieldOffset", "fieldPrefix") if options.get(k) is not None}
    if module == "localization_io" and Path(name).suffix.lower() in {".xlf", ".xliff"}:
        # Older toolkit projects accepted unqualified XLIFF for reading. Keep
        # that compatibility in extraction only, without making it writable.
        from lxml import etree
        with path.open("rb") as stream:
            _, root = next(etree.iterparse(stream, events=("start",), resolve_entities=False, no_network=True))
            legacy = root.tag == "xliff" and root.get("version") in {"1.2", "2.0"} and not root.getroottree().docinfo.doctype
        if legacy:
            from term_extractor_app.ai_review.xliff_reader import iter_xliff_sources
            with path.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
                stream.seek(0)
                return {"hash":digest, "segments":[{"id":str(i),"location":key,"text":text}
                        for i,(text,key) in enumerate(iter_xliff_sources(stream),1)]}
    return load_reader(module)({"op":"read", "mode":"source", "input":str(path), "fileName":str(Path(name).with_suffix(suffix)), **request})


def cache_document(root, path, name, options):
    # The cache belongs to this preprocessing session and never appears in its
    # input directory. A changed source or field mapping creates a new snapshot.
    with path.open("rb") as f:
        digest = hashlib.file_digest(f, "sha256").hexdigest()
    signature = json.dumps([1, digest, str(path), name, options.get("fields")], ensure_ascii=False, sort_keys=True)
    key = hashlib.sha256(signature.encode()).hexdigest()
    folder = root / "document-inputs" / key
    output = folder / "segments.yhsegments"
    if output.is_file():
        return output, {}
    result = read(path, name, options)
    if result.get("state") == "needs_selection":
        return None, {k:v for k,v in result.items() if k != "segments"}
    if result.get("hash") != digest:
        raise ValueError("读取期间文件发生了变化，请重新读取。")
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=folder, delete=False) as temp:
        staging = Path(temp.name)
    try:
        with closing(sqlite3.connect(staging)) as db, db:
            db.execute("CREATE TABLE metadata(name TEXT, warnings TEXT)")
            db.execute("INSERT INTO metadata VALUES (?,?)", (name, json.dumps(result.get("warnings", []), ensure_ascii=False)))
            db.execute("CREATE TABLE segments(n INTEGER PRIMARY KEY, location TEXT, source TEXT, context TEXT)")
            db.executemany("INSERT INTO segments VALUES (?,?,?,?)",
                ((i, r.get("location") or r["id"], r["text"], r.get("context", ""))
                 for i,r in enumerate(result["segments"],1)))
        try:
            if os.name == "nt":
                os.rename(staging, output)
            else:
                os.link(staging, output)
        except FileExistsError:
            # Another process published the identical immutable snapshot.
            pass
    finally:
        staging.unlink(missing_ok=True)
    return output, {}


def open_snapshot(path):
    return sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True)
