"""Adapt classic multi-file source snapshots to the same pre-export reviewer as Agent tasks."""
from collections import defaultdict
from contextlib import closing
import hashlib
import json
import sqlite3

import term_review


def location_key(item):
    return tuple(item.get(k) for k in ("file_name","sheet_or_unit","row_index","column_name"))


def reconcile(runtime, reviewed, root, job, scope, mode, identity, progress, cancel):
    from term_extractor_app.models import ReviewedTerm
    records = runtime.source_records
    entries = defaultdict(dict)
    incomplete = set()
    for item in reviewed:
        if item.decision != "approved":
            continue
        if item.occurrence_count > len(item.source_locations):
            incomplete.add(item.surface_form)
        for loc in item.source_locations:
            entries[location_key(loc)][item.surface_form] = item.term_type
    contexts = defaultdict(list)
    for segment in getattr(runtime, "segments", ()):
        contexts[segment["source_record_id"]].append(segment.get("context_text", ""))
    groups, representatives, member_of = {}, {}, {}
    for number, record in enumerate(records, 1):
        text = record["text"]
        key = location_key(record)
        terms = {t:c for t,c in entries.get(key, {}).items() if t in text}
        area = term_review.dumps([key[0],key[1],key[3]])
        context = contexts.get(record.get("record_id"))
        # If no segment context survived the old snapshot, keep the physical rows separate.
        signature = hashlib.sha256(term_review.dumps([area,text,context,sorted(terms.items()),
                                  number if not context else None]).encode()).digest()
        rep = representatives.setdefault(signature,number)
        member_of[number] = rep
        if rep not in groups:
            hint = " · ".join(str(x) for x in (key[1],key[3]) if x)
            if context:
                extra = " · ".join(dict.fromkeys(c for c in context if c and c != text))
                if extra:
                    hint += " · " + extra[:400]
            groups[rep] = [rep,text,hint,terms,0,area]
        groups[rep][4] += 1
    digest = hashlib.sha256()
    for row in groups.values():
        digest.update(term_review.dumps(row).encode())
    for number, record in enumerate(records,1):
        digest.update(term_review.dumps([member_of[number],location_key(record)]).encode())
    digest.update(term_review.dumps(["candidate-review-v1",scope,mode,sorted(incomplete)]).encode())
    path = root / ("review-" + job + "-" + digest.hexdigest()[:20] + ".sqlite")
    with closing(sqlite3.connect(path)) as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE IF NOT EXISTS checkpoint(stats TEXT)")
        saved = db.execute("SELECT stats FROM checkpoint").fetchone()
        if saved:
            stats = json.loads(saved[0])
        else:
            stats = term_review.plan(db, groups.values(), mode)
            # Older candidate lists may keep only ten example locations. Revisit every possible
            # source for such terms before rebuilding their counts.
            if stats["mode"] == "focused":
                for term in incomplete:
                    db.execute("UPDATE review_rows SET selected=1 WHERE selected=0 AND instr(source,?)>0", (term,))
                stats["planned"] = stats["initialPlanned"] = db.execute("SELECT count(*) FROM review_rows WHERE selected=1").fetchone()[0]
            db.execute("INSERT INTO checkpoint VALUES(?)", (term_review.dumps(stats),))
        db.commit()
        while stats["checked"] < stats["planned"]:
            cancel()
            progress(dict(stats))
            previous_errors = stats.get("invalidReplies",0)
            try:
                term_review.run_page(db,stats,scope,identity)
            except ValueError:
                db.execute("UPDATE checkpoint SET stats=?", (term_review.dumps(stats),))
                db.commit()
                if stats.get("invalidReplies",0) > previous_errors and stats.get("retriesHere") == 1:
                    continue
                raise
            db.execute("UPDATE checkpoint SET stats=?", (term_review.dumps(stats),))
            db.commit()
        progress(dict(stats))
        # Preserve the legacy output for untouched terms; rebuild only terms affected by a
        # correction, using each record's own source location and category.
        touched = {r[0] for r in db.execute("SELECT DISTINCT term FROM review_changes")}
        corrected = [item for item in reviewed if item.decision != "approved" or item.surface_form not in touched]
        edits = defaultdict(dict)
        for number,op,term,category,reason in db.execute("SELECT id,op,term,category,reason FROM review_changes"):
            edits[number][term] = (None if op=="remove" else category, reason)
        for number, record in enumerate(records,1):
            key = location_key(record)
            current = {term:(cat,"沿用初提") for term,cat in entries.get(key,{}).items()
                       if term in touched and term in record["text"]}
            current.update(edits.get(member_of[number],{}))
            loc = {k:v for k,v in record.items() if k in ("file_name","sheet_or_unit","row_index","column_name","source_type")}
            for term,(category,reason) in current.items():
                if category is not None:
                    corrected.append(ReviewedTerm(f"source-review-{number}-{term}",term,category,"approved",
                                                  [loc],reason,[record["text"]],1))
        return corrected, stats, path


def append_audit(workbook, ledger, records, stats):
    from backend import export_table, review_metrics
    with closing(sqlite3.connect(ledger)) as db:
        export_table(workbook,"复核概况",["项目","结果"],review_metrics(stats))
        def changes():
            for number,op,term,previous,category,reason in db.execute(
                    "SELECT id,op,term,previous,category,reason FROM review_changes ORDER BY id,term"):
                record = records[number-1]
                yield (*location_key(record), {"add":"补入","remove":"移除","reclassify":"改分类"}[op],
                       term,previous,category,reason,record["text"])
        export_table(workbook,"复核变更",["来源文件","工作表/段落","行号","原文列","操作","术语","原分类","新分类","理由","原文"],changes())
