"""Offline, synthetic-only paired replay of DSH quiet learning and additional Evolve proposals."""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
from pathlib import Path
import secrets
import sys

from term_extractor_app.ai_review import learning_service as quiet
from term_extractor_app.ai_review import rule_compaction
from term_extractor_app.ai_review.learning_protocol import validate_proposal


SCOPE = {"employee": "synthetic-reviewer", "project": "synthetic-orbit", "language": "en>zh-CN"}
EMPTY_MEMORY = {"version": 0, "rules": []}
RULE_FIELDS = ("text", "scope", "principle", "boundary")
# Synthetic human-reviewed cases held out of both learning requests.
# The last three preserve context boundaries, numerical accuracy and project isolation.
HOLDOUT = (
    ("h1", "synthetic-orbit", "repeat", "accept", "设备面板按钮，执行设备配对。", "Link beacon", "配对信标"),
    ("h2", "synthetic-orbit", "repeat", "accept", "首次连接传感器的操作按钮。", "Link sensor", "配对传感器"),
    ("h3", "synthetic-orbit", "boundary", "flag", "帮助文档，网页链接。", "Open the support link.", "打开支持配对。"),
    ("h4", "synthetic-orbit", "boundary", "flag", "设备面板按钮，执行设备配对。", "Link two probes", "配对三个探针"),
    ("h5", "synthetic-valley", "other_project", "flag", "另一项目的既有术语强制要求 Link 译为关联。", "Link module", "配对模块"),
)


def _hash(value: object) -> str:
    payload = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return sha256(payload.encode()).hexdigest()


def training_packet() -> dict:
    history = [
        {"task_id": "synthetic-t1", "result_id": "synthetic-r1", "source_text": "Link device",
         "target_text": "配对设备", "reason": "设备面板上的 Link 是配对操作，按钮译为配对，网页链接仍译为链接。"},
        {"task_id": "synthetic-t2", "result_id": "synthetic-r2", "source_text": "Link probe",
         "target_text": "配对探针", "reason": "这个设备配对按钮可用配对，不要因 Link 的常见词义报错。"},
    ]
    for entry in history:
        entry.update(source_language="en", target_language="zh-CN", decision="disagree", quiet_learning=True,
                     issue="Link 未按常见义译为链接。")
    training = {"runtime": "dsh", "scope": dict(SCOPE), "sample": "synthetic", "base_memory": EMPTY_MEMORY,
                "history": history}
    return {**training, "request_id": _hash(training), "quiet_messages": quiet.build_learning_messages(EMPTY_MEMORY, history)}


def _text(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"missing or invalid {field}")
    return value.strip()


def _check_capture(capture: dict, packet: dict) -> None:
    if not isinstance(capture, dict):
        raise ValueError("capture must be a JSON object")
    for field in ("runtime", "scope", "request_id"):
        if capture.get(field) != packet[field]:
            raise ValueError(f"{field} does not match the local submission")
    if capture.get("origin") not in ("model_capture", "fixture"):
        raise ValueError("origin must be model_capture or fixture")
    _text(capture.get("ref"), "ref")


def _quiet_rules(capture: dict, packet: dict) -> list[dict]:
    _text(capture.get("model"), "quiet model")
    proposal = capture.get("proposal")
    if not isinstance(proposal, dict):
        raise ValueError("expected raw quiet protocol 2 proposal")
    feedback = packet["history"]
    # The quiet worker drops uncertain evidence and asks at most once more.
    for attempt in range(2):
        proposal = validate_proposal(proposal, EMPTY_MEMORY, feedback)
        questions = proposal.get("questions")
        if not questions:
            break
        uncertain = {i for question in questions for i in question["feedback_indexes"]}
        feedback = [event for i, event in enumerate(feedback) if i not in uncertain]
        if not feedback or attempt == 1:
            return []
        proposal = capture.get("retry_proposal")
        if not isinstance(proposal, dict):
            raise ValueError("missing quiet retry_proposal from the retry with the remaining evidence")
    proposal = rule_compaction.reuse_identical(proposal, [], feedback)
    if not proposal["new_rules"]:
        return []
    return quiet.apply_memory_update([], proposal, feedback)


def _evolve_proposal(capture: dict, history: list[dict]) -> dict:
    _text(capture.get("job_id"), "Evolve job_id")
    candidates = capture.get("candidates")
    if not isinstance(candidates, list):
        raise ValueError("expected candidates array, possibly empty")
    index = {item["result_id"]: i for i, item in enumerate(history)}
    rules = []
    candidate_ids = set()
    for candidate in candidates:
        if not isinstance(candidate, dict):
            raise ValueError("invalid candidate")
        if set(candidate) != {"id", "source_ids", *RULE_FIELDS}:
            raise ValueError("unexpected candidate fields in normalized evidence")
        candidate_id = _text(candidate.get("id"), "candidate id")
        if candidate_id in candidate_ids:
            raise ValueError("duplicate candidate id")
        candidate_ids.add(candidate_id)
        sources = candidate.get("source_ids")
        if (not isinstance(sources, list) or not all(isinstance(s, str) and s in index for s in sources)
                or len(set(sources)) != len(sources)):
            raise ValueError("invalid or duplicate source_ids")
        if len({history[index[s]]["task_id"] for s in sources}) < 2:
            raise ValueError("candidate needs evidence from two independent training tasks")
        rule = {field: _text(candidate.get(field), field) for field in RULE_FIELDS}
        rule["feedback_indexes"] = [index[s] for s in sources]
        rules.append(rule)
    return {"new_rules": rules, "triggered_ids": [], "associations": []}


def _prompt(rules: list[dict]) -> str:
    # Random runtime rule IDs could reveal an arm or change otherwise identical prompts.
    normalized = [{**rule, "id": f"r{i}"} for i, rule in enumerate(rules, 1)]
    return quiet.memory_prompt({"rules": normalized})


def _dump(path: Path, data: object) -> None:
    with path.open("x", encoding="utf-8") as stream:
        json.dump(data, stream, ensure_ascii=False, indent=2)


def make_blind_run(quiet_capture: dict, evolve_capture: dict, directory: Path) -> None:
    packet = training_packet()
    for capture in (quiet_capture, evolve_capture):
        _check_capture(capture, packet)
    baseline = _quiet_rules(quiet_capture, packet)
    proposal = _evolve_proposal(evolve_capture, packet["history"])
    augmented = baseline
    if proposal["new_rules"]:
        proposal = rule_compaction.reuse_identical(proposal, baseline, packet["history"])
        augmented = quiet.apply_memory_update(baseline, proposal, packet["history"])
    ballots, answers = [], []
    for arm, rules in (("quiet", baseline), ("quiet_plus_evolve", augmented)):
        for case, project, category, expected, context, source, target in HOLDOUT:
            instructions = "审校英语到简体中文的译文，结合上下文，只返回 accept（接受译文）或 flag（应报错）。"
            memory = _prompt(rules) if project == packet["scope"]["project"] else ""
            if memory:
                instructions += "\n" + memory
            messages = [{"role": "system", "content": instructions},
                        {"role": "user", "content": json.dumps({"context": context, "source": source, "target": target},
                                                                ensure_ascii=False)}]
            bid = secrets.token_hex(12)
            ballots.append({"ballot_id": bid, "messages": messages})
            answers.append({"ballot_id": bid, "arm": arm, "case_id": case, "category": category, "expected": expected})
    secrets.SystemRandom().shuffle(ballots)
    evidence_type = "fixture" if "fixture" in {quiet_capture["origin"], evolve_capture["origin"]} else "operator_capture"
    key = {"request_id": packet["request_id"], "quiet_model": quiet_capture["model"], "quiet_ref": quiet_capture["ref"],
           "evolve_ref": evolve_capture["ref"], "job_id": evolve_capture["job_id"],
           "candidate_ids": [c["id"] for c in evolve_capture["candidates"]],
           "evidence_type": evidence_type, "ballots_sha256": _hash(ballots), "ballots": answers}
    # A fresh directory keeps this run separate from any previous scoring key.
    directory.mkdir(mode=0o700)
    try:
        _dump(directory / "ballots.json", ballots)
        _dump(directory / "key.json", key)
    except BaseException:
        for filename in ("ballots.json", "key.json"):
            (directory / filename).unlink(missing_ok=True)
        directory.rmdir()
        raise


def score(directory: Path, observations: dict) -> dict:
    key = _load(directory / "key.json")
    ballots = _load(directory / "ballots.json")
    if _hash(ballots) != key["ballots_sha256"]:
        raise ValueError("ballots changed after blinding")
    evaluator = _text(observations.get("evaluator"), "evaluator")
    if observations.get("origin", "observed") not in ("observed", "fixture"):
        raise ValueError("observation origin must be observed or fixture")
    evidence_type = "fixture" if observations.get("origin") == "fixture" else key["evidence_type"]
    decisions = observations.get("decisions")
    if not isinstance(decisions, dict) or set(decisions) != {b["ballot_id"] for b in ballots}:
        raise ValueError("need exactly one decision for every ballot in this run")
    if any(value not in ("accept", "flag") for value in decisions.values()):
        raise ValueError("decision must be accept or flag")
    arms = {arm: {"tasks": 0, "correct": 0, "repeat_corrections": 0, "boundary_errors": 0,
                  "other_project_errors": 0} for arm in ("quiet", "quiet_plus_evolve")}
    errors = {"repeat": "repeat_corrections", "boundary": "boundary_errors", "other_project": "other_project_errors"}
    for ballot in key["ballots"]:
        metric = arms[ballot["arm"]]
        metric["tasks"] += 1
        if decisions[ballot["ballot_id"]] == ballot["expected"]:
            metric["correct"] += 1
        else:
            metric[errors[ballot["category"]]] += 1
    return {"request_id": key["request_id"], "quiet_model": key["quiet_model"], "quiet_ref": key["quiet_ref"],
            "evolve_ref": key["evolve_ref"], "job_id": key["job_id"], "evidence_type": evidence_type,
            "evaluator": evaluator, "arms": arms,
            "repeat_corrections_avoided": arms["quiet"]["repeat_corrections"] - arms["quiet_plus_evolve"]["repeat_corrections"]}


def _load(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def main(argv=None) -> int:
    cli = argparse.ArgumentParser(description=__doc__)
    commands = cli.add_subparsers(dest="command", required=True)
    commands.add_parser("prepare", help="print the same synthetic training history and the DSH quiet request")
    blind = commands.add_parser("blind", help="import both observed captures and blind held-out tasks")
    blind.add_argument("quiet_capture", type=Path)
    blind.add_argument("evolve_capture", type=Path)
    blind.add_argument("directory", type=Path)
    evaluate = commands.add_parser("score", help="score observed blind decisions for one paired run")
    evaluate.add_argument("directory", type=Path)
    evaluate.add_argument("observations", type=Path)
    args = cli.parse_args(argv)
    try:
        if args.command == "prepare":
            result = training_packet()
        elif args.command == "blind":
            make_blind_run(_load(args.quiet_capture), _load(args.evolve_capture), args.directory)
            result = {"ballots": str(args.directory / "ballots.json"), "private_key": str(args.directory / "key.json")}
        else:
            result = score(args.directory, _load(args.observations))
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        print(f"Replay blocked: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
