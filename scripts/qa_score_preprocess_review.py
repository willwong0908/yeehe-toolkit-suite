"""Score exported workbooks against held-out answers after both paid passes finish."""
import argparse
from collections import Counter, defaultdict
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3

from openpyxl import load_workbook


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def error_kind(expected, actual):
    if expected == actual:
        return ""
    if not actual:
        return "漏提"
    if not expected:
        return "误收"
    return "错分类"


def score(folder):
    run = read(folder/"实测对比.json")
    rows = read(folder/"模拟初提与标准答案.json")
    groups = defaultdict(list)
    for row in rows:
        groups[row["text"],row["context"]].append(row)
    modes = {"focused":"重点","full":"全量"}
    exports, visited = {}, {}
    source_file, = (folder/"模拟项目").glob("*.xlsx")
    assert hashlib.sha256(source_file.read_bytes()).hexdigest() == run["fileSha256"]
    assert hashlib.sha256(json.dumps([r["initial"] for r in rows],ensure_ascii=False).encode()).hexdigest() == run["initialSha256"]
    receipts = [json.loads(line) for line in (folder/"调用记录.jsonl").read_text(encoding="utf-8").splitlines()]
    for mode, label in modes.items():
        result = run["results"][mode]["review"]
        calls = [c for c in receipts if c["mode"] == mode]
        for prop, key in (("promptTokens","prompt_tokens"),("completionTokens","completion_tokens"),("totalTokens","total_tokens")):
            assert result[prop] == sum(c["usage"][key] for c in calls)
        assert len(calls) == result["calls"] and result["total"] == len(groups)
        assert not result.get("usageIncomplete") and len({c["model"] for c in receipts}) == 1
        values = exports[mode] = defaultdict(dict)
        with closing(load_workbook(folder/(label+"复核.xlsx"),read_only=True)) as book:
            for term, category, _, _, _, number, *_ in list(book["来源"].values)[1:]:
                values[number][term] = category
    for database in (folder/"state").rglob("*.sqlite"):
        with closing(sqlite3.connect(database.as_uri()+"?mode=ro",uri=True)) as db:
            meta = json.loads(db.execute("SELECT meta FROM task WHERE id=1").fetchone()[0])
            assert meta["status"] == "finished"
            visited[meta["review"]["mode"]] = {r[0] for r in db.execute("SELECT id FROM review_rows WHERE done=1")}
    details = []
    for (text, context), entries in groups.items():
        first = entries[0]
        rid, gold, base = first["row"], first["gold"], first["initial"]
        for duplicate in entries[1:]:
            assert duplicate["initial"] == base and duplicate["gold"] == gold
            for values in exports.values():
                assert values[rid] == values[duplicate["row"]]
        terms = gold.keys() | base.keys() | exports["focused"][rid].keys() | exports["full"][rid].keys()
        for term in sorted(terms):
            state = {mode: vals[rid].get(term) for mode,vals in exports.items()}
            if all(v == gold.get(term) for v in [base.get(term), *state.values()]):
                continue
            details.append(dict(row=rid,rows=[r["row"] for r in entries],text=text,context=context,term=term,
                                gold=gold.get(term),initial=base.get(term),**state,
                                focusedChecked=rid in visited["focused"],fullChecked=rid in visited["full"]))
    initial = Counter()
    for d in details:
        err = error_kind(d["gold"],d["initial"])
        if err:
            initial[err] += 1
    summary = {"physicalRows":len(rows),"uniqueRows":len(groups),"initialErrors":dict(initial),"modes":{}}
    for mode in modes:
        fixed, left, new = Counter(), Counter(), Counter()
        for d in details:
            old = error_kind(d["gold"],d["initial"])
            err = error_kind(d["gold"],d[mode])
            if old and not err:
                fixed[old] += 1
            if err:
                left[err] += 1
                if not old:
                    new[err] += 1
        stats = run["results"][mode]["review"]
        assert len(visited[mode]) == stats["checked"]
        summary["modes"][mode] = dict(fixed=dict(fixed),left=dict(left),introduced=dict(new),review=stats)
    extra = [d for d in details if d["focused"] != d["gold"] and d["full"] == d["gold"]]
    reverse = [d for d in details if d["full"] != d["gold"] and d["focused"] == d["gold"]]
    savings = summary["modes"]["full"]["review"]["totalTokens"] - summary["modes"]["focused"]["review"]["totalTokens"]
    summary.update(tokensSaved=savings,percentSaved=round(100*savings/summary["modes"]["full"]["review"]["totalTokens"],2),
                   onlyFocusedWrong=extra,onlyFullWrong=reverse)
    (folder/"逐条评分.json").write_text(json.dumps({**summary,"details":details},ensure_ascii=False,indent=2),encoding="utf-8")
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("folder",type=Path)
    args = parser.parse_args()
    print(json.dumps(score(args.folder.resolve()),ensure_ascii=False,indent=2))
