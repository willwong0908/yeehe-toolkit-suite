import codecs
import json
from pathlib import Path

import pytest

from text_io import run


def read(path, **kwargs):
    return run(dict(op="read", input=path, **kwargs))


def export(path, target, data, values=None, **kwargs):
    if values is None:
        values = {row["id"]: "Translated " + row["text"] for row in data["segments"]}
    return run(dict(op="export", input=path, output=target, expectedHash=data["hash"],
                    translations=values, **kwargs))


@pytest.mark.parametrize("bom,codec", [(b"", "utf-8"), (codecs.BOM_UTF8, "utf-8"),
                                        (codecs.BOM_UTF16_LE, "utf-16-le"), (codecs.BOM_UTF32_BE, "utf-32-be")])
def test_text_bytes_and_hash(tmp_path, bom, codec):
    path = tmp_path / "cached"
    source = "\tWelcome, {name}! \r\n\r\n99\nThe end.\r"
    path.write_bytes(bom + source.encode(codec))
    target = tmp_path / "out.txt"
    data = read(path, fileName="input.TXT")
    assert [r["text"] for r in data["segments"]] == ["Welcome, {name}!", "The end."]
    receipt = export(path, target, data, fileName="input.TXT")
    assert Path(receipt["file"]) == target and receipt["written"] == 2
    assert target.read_bytes() == bom + source.replace("Welcome", "Translated Welcome").replace("The end.", "Translated The end.").encode(codec)
    assert path.read_bytes() == bom + source.encode(codec)
    with pytest.raises(FileExistsError):
        export(path, target, data, fileName="input.txt")


def test_markdown_keeps_technical_blocks_and_markup(tmp_path):
    text = ("---\ntitle: Metadata\n---\n# Heading ##\n\n- [x] Click [here](https://host/a(b)) "
            "and **read** \x60foo()\x60 now!  \n> ~~~~js\n> const x = 4;\n> ~~~~\n"
            "[ref]: https://host/\n    literal code\n<!--\nraw words\n-->\n"
            "Use [display][ref] and [ref][] and [ref].\n| Name | Value |\n| --- | --- |\n")
    path = tmp_path / "test.md"
    path.write_text(text, encoding="utf-8")
    data = read(path)
    rows = [r["text"] for r in data["segments"]]
    assert len(rows) == 4
    assert "here" in rows[1] and "foo()" not in rows[1] and "host" not in rows[1]
    assert "display" in rows[2] and "ref" not in rows[2]
    values = {r["id"]: r["text"].replace("Heading", "标题").replace("here", "这里").replace("display", "文字") for r in data["segments"]}
    target = tmp_path / "out.md"
    export(path, target, data, values)
    assert target.read_text(encoding="utf-8") == text.replace("Heading", "标题").replace("here", "这里").replace("display", "文字")


@pytest.mark.parametrize("name,text", [
    ("sample.srt", "1\r\n00:00:01,000 --> 00:00:04,000\r\n<i>Good morning</i>\r\nEveryone!\r\n\r\n2\r\n00:01:02,000 --> 00:01:08,000\r\n{\\an8}Hello, %s\r\n"),
    ("sample.vtt", "WEBVTT\r\nKind: captions\r\n\r\nSTYLE\r\n::cue { color: lime; }\r\n\r\nNOTE do not translate\r\nnotes\r\n\r\nitem-One\r\n00:01.000 --> 00:04.000 align:start\r\n<v Bob>Good morning</v>\r\nEveryone!\r\n\r\nitem-Two\r\n01:02.000 --> 01:08.000\r\nHello, %s\r\n"),
])
def test_subtitles_translate_only_cues(tmp_path, name, text):
    path = tmp_path / name
    path.write_bytes(text.encode("utf-8"))
    data = read(path)
    rows = data["segments"]
    assert len(rows) == 3 and rows[0]["text"] == "⟦1⟧Good morning⟦2⟧"
    values = {r["id"]: r["text"].replace("Good morning", "Bonjour").replace("Everyone!", "Tout le monde !") for r in rows}
    target = tmp_path / ("out-" + name)
    export(path, target, data, values)
    assert target.read_bytes() == text.replace("Good morning", "Bonjour").replace("Everyone!", "Tout le monde !").encode("utf-8")


def test_object_field_selection_escapes_metadata_and_arrays(tmp_path):
    path = tmp_path / "resource.json"
    source = '{"notes": "READ ME", "id" : "abc", "rooms" : [ { "*/~" : "Welcome, {name}!\\n  Exit  ", "color" : "\\u0072ed" } ], "count":1.00 }'
    path.write_text(source, encoding="utf-8")
    fields = ["/rooms/*/~2~1~0"]
    plan = read(path)
    assert plan["state"] == "needs_selection" and not plan["segments"]
    assert fields[0] in [f["path"] for f in plan["fields"]]
    data = read(path, fields=fields)
    assert [r["text"] for r in data["segments"]] == ["Welcome, {name}!", "Exit"]
    target = tmp_path / "out.json"
    export(path, target, data, fields=fields)
    assert target.read_text(encoding="utf-8") == source.replace("Welcome, ", "Translated Welcome, ").replace("Exit", "Translated Exit")
    with pytest.raises(ValueError, match="选择无效"):
        read(path, fields=["/missing"])
    with pytest.raises(ValueError, match="请先选择"):
        export(path, tmp_path / "auto.json", data)


def test_jsonl_fields_and_paging(tmp_path):
    path = tmp_path / "file.jsonl"
    path.write_bytes(b'{"id":"a","word":"One"}\r\n\r\n { "word" : "Two","id":"b" }\r\n')
    discovery = read(path)
    assert discovery["fields"] == [{"path": "/id", "count": 2}, {"path": "/word", "count": 2}]
    data = read(path, fields=["/word"])
    target = tmp_path / "out.jsonl"
    export(path, target, data, fields=["/word"])
    assert target.read_bytes() == path.read_bytes().replace(b"One", b"Translated One").replace(b"Two", b"Translated Two")
    path.write_text(json.dumps({f"key{i:03}": "Contents" for i in range(110)}), encoding="utf-8")
    first = read(path)
    second = read(path, fieldOffset=first["nextOffset"])
    assert first["fieldCount"] == 110 and len(first["fields"]) == 40
    assert first["fields"][-1]["path"] == "/key039" and second["fields"][0]["path"] == "/key040"
    last = read(path, fieldPrefix="/key10")
    assert len(last["fields"]) == 10 and last["nextOffset"] is None


@pytest.mark.parametrize("name,source", [("a.json", '"Hello"'), ("a.json", '["Hello","World",5]'),
                                        ("a.ndjson", '"Hello"\n"World"\n')])
def test_unambiguous_json(tmp_path, name, source):
    path = tmp_path / name
    path.write_text(source, encoding="utf-8")
    assert read(path)["segments"][0]["text"] == "Hello"


@pytest.mark.parametrize("name,source", [("x.srt", "1\nbad time\nSentence"),
                                        ("x.vtt", "broken\n\n00:00.000 --> 00:04.000\ntext\n"),
                                        ("x.json", '{"same":"a","same":"b"}'),
                                        ("x.jsonl", '{\n "t":"test"\n}'), ("x.jsonl", '"a" "b"'),
                                        ("x.json", '["a",]')])
def test_malformed_structured_content_fails(tmp_path, name, source):
    path = tmp_path / name
    path.write_text(source, encoding="utf-8")
    with pytest.raises(ValueError):
        read(path)


def test_bad_export_never_creates_result(tmp_path):
    path = tmp_path / "text.md"
    path.write_text("Open **here** {id}.", encoding="utf-8")
    data = read(path)
    target = tmp_path / "out.md"
    for values in [{}, {"l1": ""}, {"l1": "删除格式 {id}"}, {"l1": "丢失变量 ⟦1⟧标记⟦2⟧"}]:
        with pytest.raises(ValueError):
            export(path, target, data, values)
        assert not target.exists()
    path.write_text("Changed after read", encoding="utf-8")
    with pytest.raises(ValueError, match="源文件已变化"):
        export(path, target, data)


def test_preprocessing_uses_unmasked_text_and_variable_only_entries(tmp_path):
    src = tmp_path / "raw.subtitles"
    src.write_text("1\n00:00:00,000 --> 00:00:02,000\n<b>Hello</b>\n{name}", encoding="utf-8")
    result = read(src, fileName="demo.srt", mode="source")
    assert [row["text"] for row in result["segments"]] == ["<b>Hello</b>", "{name}"]
    translated = read(src, fileName="demo.srt")
    assert [row["text"] for row in translated["segments"]] == ["⟦1⟧Hello⟦2⟧"]


def test_selected_dictionary_group_and_bare_markdown_hr(tmp_path):
    path = tmp_path / "bundle.json"
    path.write_text('{"id":"v1","labels":{"begin":"Start","end":"End"}}', encoding="utf-8")
    assert {"path": "/labels/*", "distinctFields": 2} in read(path)["fieldGroups"]
    assert [row["text"] for row in read(path, fields=["/labels/*"])["segments"]] == ["Start", "End"]
    other = tmp_path / "body.md"
    other.write_text("---\nBody text\n")
    assert [row["text"] for row in read(other)["segments"]] == ["Body text"]
