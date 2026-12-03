"""Isolated review-quality pilot using fixed fixtures and optional local feedback.

The production database is opened read-only. API execution requires --run.
Labels and human feedback reasons are never included in model requests.
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import json
import random
import re
import sqlite3
import sys
import time
from datetime import datetime
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from term_extractor_app.ai_review.config import DB_PATH
from term_extractor_app.ai_review.prompt_service import DEFAULT_SYSTEM_PROMPT, DEFAULT_USER_PROMPT
from term_extractor_app.ai_review import review_service as review
from term_extractor_app.ai_review.shared_provider import _load_provider_settings, get_shared_ai_settings
from term_extractor_app.models import LLMRequest
from term_extractor_app.providers import ProviderRegistry


CONTEXT_INSTRUCTION = (
    "items 中 nearby_context 仅为同文件、同工作表的邻近参考，不是待审校条目，关联尚未确认。"
    "先判断它与当前条目是否确实相关；位置相邻或话题相似本身不足以认定关联。"
    "只在语义或结构有明确依据时使用，不得把无关邻近条目中的事实强加给当前条目。"
    "只为 items 返回结果，不为参考条目生成结果。"
)
VERIFY_INSTRUCTION = (
    "请独立核实本批条目。initial_assessments 是同一模型的初步判断，可能报错或漏报，不是标准答案。"
    "核对原译文中的具体依据、否定、条件、数字、指代和变量，同时检查修改建议是否改变原意。"
    "允许保留、纠正或补充初步判断；不要为了与初步结果不同而改判，不补造上下文。"
    "返回与通常审校相同的 items JSON 格式。"
)


def synthetic_samples() -> list[dict]:
    pairs = [
        ("获得100金币。", "Receive 100 gold.", "Receive 10 gold."),
        ("不能在战斗中使用。", "Cannot be used in combat.", "Can be used in combat."),
        ("每回合只能触发一次。", "Can only trigger once per turn.", "Can only trigger once per battle."),
        ("生命值低于30%时，攻击力提高20%。", "When HP is below 30%, ATK increases by 20%.", "When HP is below 50%, ATK increases by 20%."),
        ("向{player}发送邀请。", "Send an invitation to {player}.", "Send an invitation."),
        ("按住按钮蓄力，松开后释放技能。", "Hold the button to charge, then release it to use the skill.", "Press the button once to use the skill immediately."),
        ("别愣着，快跑！", "Don't just stand there—run!", "Stand still and wait!"),
        ("至少需要15级。", "Requires level 15 or higher.", "Requires a level below 15."),
        ("她把钥匙交给了哥哥。", "She handed the key to her older brother.", "He handed the key to his older brother."),
        ("仅限本次活动期间使用。", "Can only be used during this event.", "Can be used after this event ends."),
        ("恢复所有友军的生命值。", "Restores HP to all allies.", "Restores HP to all enemies."),
        ("他每天巡逻。", "He patrols every day.", "He patrol every day."),
    ]
    cases = []
    for index, (source, correct, incorrect) in enumerate(pairs, 1):
        for suffix, target, expected in (("correct", correct, False), ("error", incorrect, True)):
            cases.append({"id": f"fixture-{index:02}-{suffix}", "kind": "fixture", "source": source,
                          "target": target, "expected_has_issue": expected, "info": []})
    random.Random(20261021).shuffle(cases)
    for index, case in enumerate(cases):
        case["nearby_context"] = [
            {"relative_position": other - index, "source": cases[other]["source"], "target": cases[other]["target"]}
            for other in range(max(0, index - 2), min(len(cases), index + 3)) if other != index
        ]
    for name, expected, before, after in [
        ("physical", True, "他的衣服被冰水浸透了。", "快给他一条毯子，别冻伤了。"),
        ("personality", False, "他对任何人的求助都无动于衷。", "没人指望他会心软。"),
    ]:
        cases.append({"id": "fixture-context-" + name, "kind": "fixture", "source": "他很冷。",
                      "target": "He's cold-hearted.", "info": [], "expected_has_issue": expected,
                      "nearby_context": [{"relative_position": -1, "source": before, "target": ""},
                                         {"relative_position": 1, "source": after, "target": ""}]})
    return cases


def feedback_samples(limit: int) -> list[dict]:
    if limit <= 0 or not DB_PATH.exists():
        return []
    conn = sqlite3.connect(DB_PATH.resolve().as_uri() + "?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute("""SELECT f.result_id, f.reason, f.original_json,
            i.batch_id, i.source_file, i.sheet_name, i.item_order, t.config_json
            FROM review_feedback f JOIN review_results r ON r.id=f.result_id
            JOIN file_items i ON i.id=r.item_id JOIN review_tasks t ON t.id=f.task_id
            WHERE f.decision='disagree' AND trim(f.reason)<>''
            ORDER BY f.updated_at, f.result_id LIMIT ?""", (limit,)).fetchall()
        result = []
        for row in rows:
            original = json.loads(row["original_json"])
            config = json.loads(row["config_json"])
            if config.get("source_language") != "简体中文" or config.get("target_language") != "英语":
                continue
            nearby = conn.execute("""SELECT source_text,target_text,item_order FROM file_items
                WHERE batch_id=? AND source_file=? AND COALESCE(sheet_name,'')=? AND item_order<>?
                ORDER BY ABS(item_order-?),item_order LIMIT 4""",
                (row["batch_id"], row["source_file"], row["sheet_name"] or "", row["item_order"], row["item_order"])).fetchall()
            nearby = [item for item in nearby if abs(item["item_order"] - row["item_order"]) <= 2]
            result.append({"id": "feedback-" + row["result_id"], "kind": "feedback_observation",
                           "source": original.get("source_text", ""), "target": original.get("target_text", ""),
                           "info": json.loads(original.get("info_json") or "[]"),
                           "human_reason": row["reason"],
                           "original_issue": original.get("issue", ""),
                           "nearby_context": [{"relative_position": item["item_order"] - row["item_order"],
                                               "source": item["source_text"], "target": item["target_text"]}
                                              for item in sorted(nearby, key=lambda item: item["item_order"])]})
        return result
    finally:
        conn.close()


def model_item(case: dict, variant: str) -> dict:
    value = {key: case[key] for key in ("id", "source", "target")}
    if case.get("info"):
        value["info"] = case["info"]
    if variant == "neighbors":
        value["nearby_context"] = case.get("nearby_context", [])
    return value


def verification_needed(case: dict, result: dict) -> bool:
    return bool(result.get("has_issue")) or bool(re.search(r"\d|不能|不|未|仅|每|至少|\{|\}", case["source"]))


def summarize(cases: list[dict], results: dict[str, dict], records: list[dict]) -> dict:
    scored = [case for case in cases if case["kind"] == "fixture" and case["id"] in results]
    positives = [case for case in scored if case["expected_has_issue"]]
    negatives = [case for case in scored if not case["expected_has_issue"]]
    missed = [case["id"] for case in positives if not results[case["id"]]["has_issue"]]
    false = [case["id"] for case in negatives if results[case["id"]]["has_issue"]]
    return {"scored_fixtures": len(scored), "error_fixtures": len(positives), "correct_fixtures": len(negatives),
            "missed_error_ids": missed, "false_positive_ids": false,
            "miss_rate": len(missed) / len(positives) if positives else None,
            "false_positive_rate": len(false) / len(negatives) if negatives else None,
            "feedback_observations": sum(case["kind"] == "feedback_observation" for case in cases),
            "feedback_scored": sum(case["kind"] == "feedback_observation" and case["id"] in results for case in cases),
            "feedback_flagged": sum(bool(results.get(case["id"], {}).get("has_issue")) for case in cases if case["kind"] == "feedback_observation" and case["id"] in results),
            "requests": len(records), "failed_requests": sum(not record["ok"] for record in records),
            "request_seconds_sum": round(sum(record.get("wall_seconds", 0) for record in records), 2),
            "prompt_tokens": sum(record.get("usage", {}).get("prompt_tokens", 0) for record in records),
            "completion_tokens": sum(record.get("usage", {}).get("completion_tokens", 0) for record in records)}


async def run_pilot(cases: list[dict], out: Path) -> None:
    shared = get_shared_ai_settings()
    provider_name, provider = _load_provider_settings()
    if not provider.api_key:
        raise RuntimeError("No configured API key")
    provider.timeout_seconds = min(120, int(provider.timeout_seconds or 90))
    adapter = ProviderRegistry.create_adapter(provider_name, provider)
    config = {"mode": "normal", "source_language": "简体中文", "target_language": "英语", "user_prompt": DEFAULT_USER_PROMPT}
    # Use the same bounded partition for both arms, with all labels withheld.
    batches = []
    for kind in ("fixture", "feedback_observation"):
        subset = [case for case in cases if case["kind"] == kind]
        for offset in range(0, len(subset), 4):
            batches.append(subset[offset:offset + 4])
    records: dict[str, list[dict]] = {name: [] for name in ("baseline", "neighbors", "verification")}
    results: dict[str, dict] = {name: {} for name in records}
    semaphore = asyncio.Semaphore(3)

    async def submit(variant, batch, batch_index):
        async with semaphore:
            payload = {"items": [model_item(case, variant) for case in batch]}
            if variant == "verification":
                payload["initial_assessments"] = [results["baseline"][case["id"]] for case in batch]
            prompt = review._build_user_prompt(config, json.dumps(payload, ensure_ascii=False), any(case.get("info") for case in batch))
            extra = CONTEXT_INSTRUCTION if variant == "neighbors" else VERIFY_INSTRUCTION if variant == "verification" else ""
            if extra:
                prompt = extra + "\n\n" + prompt
            request = LLMRequest(task_id=f"quality_pilot_{variant}_{batch_index}", task_type="candidate_review_batch", prompt=prompt,
                                 messages=[{"role": "system", "content": DEFAULT_SYSTEM_PROMPT}, {"role": "user", "content": prompt}],
                                 metadata={"enable_thinking": shared["enable_thinking"], "reasoning_effort": shared["reasoning_effort"]})
            start = time.perf_counter()
            try:
                response = await asyncio.wait_for(adapter.send_prompt(request), timeout=130)
            except asyncio.TimeoutError:
                response = None
            record = {"case_ids": [case["id"] for case in batch], "messages": request.messages,
                      "ok": bool(response and response.success), "content": response.content if response else "",
                      "wall_seconds": time.perf_counter() - start,
                      "usage": response.response_metadata.get("usage", {}) if response else {}}
            if response and response.success:
                try:
                    parsed = review._parse_json_object(response.content)
                    review._validate_response_items(parsed, [{"id": case["id"]} for case in batch], config)
                    results[variant].update({item["id"]: item for item in parsed["items"]})
                except (ValueError, review.ReviewTaskError) as exc:
                    record.update(ok=False, error=str(exc))
            else:
                # Response error text is intentionally kept out of exports.
                record["error_type"] = response.error_type if response else "pilot_timeout"
            records[variant].append(record)
            (out / f"{variant}-{batch_index:02}.json").write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"{variant} batch={batch_index} items={len(batch)} ok={record['ok']} seconds={record['wall_seconds']:.1f}", flush=True)

    try:
        # Interleave the independent arms to reduce time-of-run/provider drift.
        await asyncio.gather(*(submit(variant, batch, index) for index, batch in enumerate(batches, 1) for variant in ("baseline", "neighbors")))
        results["verification"] = dict(results["baseline"])
        candidates = [case for case in cases if case["id"] in results["baseline"] and verification_needed(case, results["baseline"][case["id"]])]
        for offset in range(0, len(candidates), 4):
            # Small bounded groups; no retry loops or production state writes.
            await submit("verification", candidates[offset:offset + 4], offset // 4 + 1)
    finally:
        await adapter.close()
    summary = {
        "model": provider.model, "reasoning_effort": shared["reasoning_effort"],
        "scope": "26 authored boundary fixtures plus optional historical feedback observations; one run per arm",
        "limits": ["Feedback disagreements do not establish that the whole translation is error-free.",
                   "Fixtures are not representative production prevalence; item-level detection does not grade suggestion quality.",
                   "All arms use current defaults with no learned memory or terminology, isolating context and verification.",
                   "Verification totals include the baseline requests it depends on."],
        "variants": {},
    }
    for variant in results:
        measured = records[variant] if variant != "verification" else records["baseline"] + records["verification"]
        summary["variants"][variant] = summarize(cases, results[variant], measured)
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / "results.json").write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    with (out / "comparison.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["id", "kind", "source", "target", "expected_has_issue", "human_reason", "original_issue", *[variant + suffix for variant in results for suffix in ("_has_issue", "_issue", "_suggestion")]])
        for case in cases:
            values = [case["id"], case["kind"], case["source"], case["target"], case.get("expected_has_issue", ""), case.get("human_reason", ""), case.get("original_issue", ""),
                      *[results[variant].get(case["id"], {}).get(key, "") for variant in results for key in ("has_issue", "issue", "suggestion")]]
            writer.writerow(["'" + value if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")) else value for value in values])
    print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", action="store_true", help="Execute this bounded pilot with the configured provider")
    parser.add_argument("--feedback-limit", type=int, default=0, choices=range(0, 11), metavar="0..10")
    args = parser.parse_args()
    cases = synthetic_samples() + feedback_samples(args.feedback_limit)
    if not args.run:
        print(json.dumps({"fixtures": 26, "feedback_observations": len(cases) - 26, "model_calls": 0}))
        return
    out = ROOT / "output" / "quality_pilot" / (datetime.now().strftime("%Y%m%d_%H%M%S") + "_" + uuid4().hex[:6])
    out.mkdir(parents=True)
    (out / "dataset.json").write_text(json.dumps(cases, ensure_ascii=False, indent=2), encoding="utf-8")
    print("PILOT_OUTPUT=" + str(out), flush=True)
    asyncio.run(run_pilot(cases, out))


if __name__ == "__main__":
    main()
