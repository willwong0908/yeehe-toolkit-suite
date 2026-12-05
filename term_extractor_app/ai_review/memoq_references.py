"""Read-only memoQ resources for translation and on-demand review."""
import logging
import os
from uuid import UUID
from xml.sax.saxutils import escape, unescape

# Review lookupTM already keeps the first 8 hits after an exact-first sort.
# Exact matches are never dropped here. Fuzzy hits use that same window unless
# YEEHE_TM_PROMPT_FUZZY_CAP overrides it. Truncation is logged and returned.
DEFAULT_TM_FUZZY_CAP = 8
_log = logging.getLogger("yeehe.memoq")


def tm_fuzzy_cap():
    raw = os.environ.get("YEEHE_TM_PROMPT_FUZZY_CAP", "")
    if raw == "":
        return DEFAULT_TM_FUZZY_CAP
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return DEFAULT_TM_FUZZY_CAP
    return value if value >= 0 else DEFAULT_TM_FUZZY_CAP


def limit_tm_hits(hits, cap=None):
    if cap is None:
        cap = tm_fuzzy_cap()
    exact = [hit for hit in hits if hit.get("exact")]
    fuzzy = [hit for hit in hits if not hit.get("exact")]
    kept_fuzzy = fuzzy[:cap]
    omitted = len(fuzzy) - len(kept_fuzzy)
    if omitted:
        _log.info(
            "memoQ TM prompt cap kept %s exact and %s of %s fuzzy hits (YEEHE_TM_PROMPT_FUZZY_CAP=%s)",
            len(exact), len(kept_fuzzy), len(fuzzy), cap)
    return exact + kept_fuzzy, omitted


def resource(row, kind):
    guid = str(UUID(row["TBGuid" if kind == "tb" else "TMGuid"]))
    languages = row["Languages"] if kind == "tb" else [row["SourceLangCode"], row["TargetLangCode"]]
    return dict(id=guid, name=row["FriendlyName"], project=row.get("Project") or "",
                languages=languages, modified=row.get("LastModified", ""))


def segment(value):
    if not isinstance(value, str):
        raise ValueError("memoQ 译文格式异常")
    # Remove only the transport wrapper. Keep inline tags and placeholders.
    if value.startswith("<seg>") and value.endswith("</seg>"):
        value = value[5:-6]
    return unescape(value, {"&quot;": '"', "&apos;": "'"})


def candidates(kind, row, original):
    hits = row["TBHits" if kind == "tb" else "TMHits"]
    if not isinstance(hits, list):
        raise ValueError("memoQ 命中列表格式异常")
    result = []
    if kind == "tb":
        for group in hits:
            for hit in group:
                entry = hit["Entry"]
                target = hit["TargetTerm"]
                flags = [t["IsForbidden"] for lang in entry["Languages"] if lang["Language"] == hit["TargetLang"]
                         for t in lang["TermItems"] if t["Text"] == target]
                item = dict(source=hit["SourceTerm"], target=target, entry=entry["Id"],
                            forbidden=any(flags) if flags else None, score=hit.get("MatchRate"))
                if item not in result:
                    result.append(item)
    else:
        for hit in hits:
            unit = hit["TransUnit"]
            source = segment(unit["SourceSegment"])
            result.append(dict(source=source, target=segment(unit["TargetSegment"]), entry=unit["Key"],
                               score=hit["MatchRate"], exact=source == original))
        result.sort(key=lambda h: (h["exact"], h["score"]), reverse=True)
    return result


def supports_direction(kind, languages, source, target):
    if kind == "tm":
        return languages == [source, target]
    return source in languages and target in languages


def lookup(client, selected, texts, source, target, metadata=None):
    if not isinstance(texts, list) or not 1 <= len(texts) <= 32 or any(
            not isinstance(t, str) or not t.strip() for t in texts):
        raise ValueError("每次查询须提供 1 至 32 条非空原文")
    if not source or not target or source == target:
        raise ValueError("请指定不同的源语种和目标语种（memoQ 语言代码）")
    wrapped = ["<seg>" + escape(t) + "</seg>" for t in texts]
    rows = [dict(source=t, tb=[], tm=[]) for t in texts]
    errors = []
    for kind in ("tb", "tm"):
        requested = selected.get(kind, [])
        # Older selections only carry the GUID/name and need live validation.
        matching = [item for item in requested if not item.get("languages")
                    or supports_direction(kind, item["languages"], source, target)]
        # If none match the saved metadata, check the live resource. This also
        # reports a genuine direction mismatch instead of recording a TM miss.
        for chosen in matching or requested:
            path = None
            try:
                guid = str(UUID(chosen["id"]))
                path = f"/{kind}s/{guid}"
                if metadata is None or path not in metadata:
                    live = resource(client.request("GET", path), kind)
                    if metadata is not None:
                        metadata[path] = live
                else:
                    live = metadata[path]
                if live["id"] != guid or live["name"] != chosen["name"]:
                    raise ValueError("库名称或标识已变更，请重新选择")
                langs = live["languages"]
                if not supports_direction(kind, langs, source, target):
                    raise ValueError("所选资源不支持本次语言方向")
                if kind == "tb":
                    data = client.request("POST", path + "/lookupterms", json=dict(
                        SourceLanguage=source, TargetLanguage=target, Segments=wrapped))
                else:
                    data = client.request("POST", path + "/lookupsegments", json=dict(
                        Segments=[{"Segment": t} for t in wrapped],
                        Options=dict(MatchThreshold=70, OnlyBest=False, ShowFragmentHits=False, AdjustFuzzyMatches=False)))
                if not isinstance(data.get("Result"), list) or len(data["Result"]) != len(rows):
                    raise ValueError("memoQ 返回的行数与查询不符")
                parsed = [candidates(kind, r, t) for r, t in zip(data["Result"], texts)]
                for row, items in zip(rows, parsed):
                    omitted = 0
                    if kind == "tm":
                        items, omitted = limit_tm_hits(items)
                    if kind == "tb":
                        status = "术语命中" if items else "无术语命中"
                    else:
                        status = ("原文精确命中" if any(h["exact"] for h in items)
                                  else "模糊命中" if items else "无记忆库命中")
                    group = dict(library=chosen["name"], id=guid, status=status, hits=items)
                    if omitted:
                        group["omitted"] = omitted
                    row[kind].append(group)
            except Exception as exc:
                if metadata is not None:
                    metadata.pop(path, None)
                errors.append(dict(kind=kind, library=chosen["name"], error=str(exc)))
    return dict(rows=rows, errors=errors)


def main(request):
    from term_extractor_app.ai_review import memoq_service as mq
    credentials = mq._read_resource_credentials()
    if not credentials:
        raise ValueError("请先登录公司 memoQ 账号。可在飞书文件传输中登录，或在审校的资源库选择器中登录当前项目账号。")
    client = mq.MemoQClient(credentials)
    client.client.follow_redirects = False
    try:
        if request["op"] == "catalog":
            kind = request["kind"]
            if kind not in ("tb", "tm"):
                raise ValueError("未知资源类型")
            data = client.request("GET", "/" + kind + "s")
            return [resource(r, kind) for r in (data if isinstance(data, list) else data["Items"])]
        if request["op"] == "lookup":
            return lookup(client, request["selected"], request["texts"], request["source"], request["target"])
        raise ValueError("未知 memoQ 操作")
    finally:
        client.close()
