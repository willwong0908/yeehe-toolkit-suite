from io import StringIO
import json
from uuid import UUID

import pytest

import logging

from memoq_resources import candidates, limit_tm_hits, lookup, serve, tm_fuzzy_cap


TB = {"id": str(UUID(int=1)), "name": "术语"}
TM = {"id": str(UUID(int=2)), "name": "记忆"}


class Service:
    def __init__(self):
        self.fail = None
        self.calls = []

    def request(self, verb, path, **kwargs):
        self.calls.append((verb, path, kwargs))
        if verb == "GET":
            if "/tbs/" in path:
                return dict(TBGuid=TB["id"], FriendlyName=TB["name"], Languages=["zho-CN", "eng"])
            return dict(TMGuid=TM["id"], FriendlyName=TM["name"], SourceLangCode="zho-CN", TargetLangCode="eng")
        if self.fail == path:
            raise ValueError("HTTP 403")
        key = "TBHits" if "/tbs/" in path else "TMHits"
        rows = [{key: []} for _ in kwargs["json"]["Segments"]]
        return {"Result": [] if self.fail == "short" else rows}


def test_batch_escaping_repeated_rows_and_both_libraries():
    client = Service()
    texts = ["<b>{n} & 奖励</b>"] * 32
    result = lookup(client, {"tb":[TB], "tm":[TM]}, texts, "zho-CN", "eng")
    assert not result["errors"] and [r["source"] for r in result["rows"]] == texts
    assert all(r["tm"][0]["status"] == "无记忆库命中" for r in result["rows"])
    wrapped = "<seg>&lt;b&gt;{n} &amp; 奖励&lt;/b&gt;</seg>"
    assert client.calls[1][2]["json"]["Segments"] == [wrapped] * 32
    assert client.calls[3][2]["json"]["Segments"] == [{"Segment":wrapped}] * 32


@pytest.mark.parametrize("texts", [[], [""], ["ok"] * 33])
def test_invalid_batch_makes_no_request(texts):
    client = Service()
    with pytest.raises(ValueError):
        lookup(client, {"tb":[TB]}, texts, "zho-CN", "eng")
    assert not client.calls


def test_conflicting_exact_matches_inline_tags_and_false_high_score():
    def hit(key, src, target):
        return {"MatchRate":100, "TransUnit":{"Key":key, "SourceSegment":src, "TargetSegment":target}}
    hits = candidates("tm", {"TMHits":[hit(1,"<seg>别的</seg>","<seg>Other</seg>"),
        hit(2,"<seg>&lt;b&gt;甲&lt;/b&gt;</seg>","<seg>&lt;b&gt;A&lt;/b&gt;</seg>"),
        hit(3,"<seg>&lt;b&gt;甲&lt;/b&gt;</seg>","<seg>B</seg>")]}, "<b>甲</b>")
    assert [(h["entry"],h["exact"],h["target"]) for h in hits] == [(2,True,"<b>A</b>"),(3,True,"B"),(1,False,"Other")]


def test_forbidden_and_alternate_terms_keep_their_own_flags():
    entry = {"Id":23,"Languages":[{"Language":"eng","TermItems":[{"Text":"OK","IsForbidden":False},{"Text":"Bad","IsForbidden":True}]}]}
    hits = candidates("tb", {"TBHits":[[{"SourceTerm":"术语","TargetTerm":v,"TargetLang":"eng","Entry":entry}
                                        for v in ("OK","Bad","OK")]]}, "术语")
    assert [(h["target"],h["forbidden"]) for h in hits] == [("OK",False),("Bad",True)]


def test_partial_failure_and_malformed_reply_are_not_misses():
    client = Service()
    client.fail = "/tms/" + TM["id"] + "/lookupsegments"
    result = lookup(client, {"tb":[TB],"tm":[TM]}, ["甲"], "zho-CN", "eng")
    assert result["errors"][0]["kind"] == "tm" and result["rows"][0]["tm"] == []
    assert result["rows"][0]["tb"][0]["status"] == "无术语命中"
    client.fail = "short"
    assert lookup(client, {"tm":[TM]}, ["甲"], "zho-CN", "eng")["errors"]


def test_wrong_direction_renamed_resource_and_empty_selection():
    client = Service()
    for library, source, target in [(TM,"eng","zho-CN"),({**TM,"name":"旧名称"},"zho-CN","eng")]:
        assert lookup(client, {"tm":[library]}, ["甲"], source, target)["errors"]
    assert all(verb == "GET" for verb, *_ in client.calls)
    assert lookup(client, {}, ["甲"], "zho-CN", "eng") == {"rows":[{"source":"甲","tb":[],"tm":[]}],"errors":[]}


def test_multilingual_project_queries_compatible_memories_for_each_batch():
    client = Service()
    german = {"id":str(UUID(int=8)), "name":"德语记忆", "languages":["zho-CN","ger"]}
    english = {**TM, "languages":["zho-CN","eng"]}
    data = lookup(client, {"tm":[german,english]}, ["甲"], "zho-CN", "eng")
    assert data["errors"] == [] and len(data["rows"][0]["tm"]) == 1
    assert all(german["id"] not in path for _, path, _ in client.calls)


def _tm_hit(key, source, target, rate):
    return {"MatchRate": rate, "TransUnit": {"Key": key, "SourceSegment": source, "TargetSegment": target}}


def test_tm_prompt_cap_keeps_exact_hits_and_limits_fuzzy_hits(caplog, monkeypatch):
    hits = [_tm_hit(i, "<seg>其他</seg>", f"<seg>F{i}</seg>", 70 + i) for i in range(10)]
    hits.append(_tm_hit(99, "<seg>甲</seg>", "<seg>Exact</seg>", 100))
    parsed = candidates("tm", {"TMHits": hits}, "甲")
    assert sum(hit["exact"] for hit in parsed) == 1
    assert tm_fuzzy_cap() == 3
    with caplog.at_level(logging.INFO, logger="yeehe.memoq"):
        kept, omitted = limit_tm_hits(parsed)
    assert omitted == 7 and len(kept) == 4
    assert kept[0]["exact"] is True and kept[0]["target"] == "Exact"
    assert "fuzzy" in caplog.text

    monkeypatch.setenv("YEEHE_TM_PROMPT_FUZZY_CAP", "0")
    only_exact, dropped = limit_tm_hits(parsed)
    assert dropped == 10 and [hit["target"] for hit in only_exact] == ["Exact"]
    monkeypatch.setenv("YEEHE_TM_PROMPT_FUZZY_CAP", "nope")
    fallback, _ = limit_tm_hits(parsed)
    assert len(fallback) == 4

    class Client(Service):
        def request(self, verb, path, **kwargs):
            self.calls.append((verb, path, kwargs))
            if verb == "GET":
                return dict(TMGuid=TM["id"], FriendlyName=TM["name"], SourceLangCode="zho-CN", TargetLangCode="eng")
            return {"Result": [{"TMHits": hits}]}

    monkeypatch.delenv("YEEHE_TM_PROMPT_FUZZY_CAP", raising=False)
    result = lookup(Client(), {"tm": [TM]}, ["甲"], "zho-CN", "eng")
    group = result["rows"][0]["tm"][0]
    assert group["omitted"] == 7
    assert sum(hit["exact"] for hit in group["hits"]) == 1
    assert len(group["hits"]) == 4
    assert group["status"] == "原文精确命中"


def test_workbook_reuses_connection_and_metadata_but_always_queries_fresh_hits():
    reader = Service()
    reader.client = reader
    closed = []
    reader.close = lambda: closed.append(True)
    opens = []
    def connect(account):
        opens.append(account)
        return reader
    accounts = iter(["current", "current", "other"])
    query = dict(op="lookup", selected={"tb":[TB], "tm":[TM]}, source="zho-CN", target="eng", texts=["甲"])
    stdout = StringIO()
    serve([json.dumps(query)] * 3, stdout, lambda: next(accounts), connect)
    a, b, switched = map(json.loads, stdout.getvalue().splitlines())
    assert a == b and not a["data"]["errors"]
    assert "登录信息已变更" in switched["error"]
    assert opens == ["current"] and closed == [True]
    assert [verb for verb, *_ in reader.calls] == ["GET", "POST", "GET", "POST", "POST", "POST"]
