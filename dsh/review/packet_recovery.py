"""Row-level recovery for routed DSH review packets."""
import asyncio
import json
from collections import Counter, deque

from term_extractor_app.ai_review import review_service as review
from term_extractor_app.ai_review.evidence_service import collect_requests, verify_response
from term_extractor_app.models import LLMResponse


FAILURES = {
    "truncated": "模型回复达到长度上限。",
    "incomplete": "未收到可校验的完整条目。",
    "timeout": "等待模型回复超时。",
    "settled": "此批已经计费，未收到完整结果。",
}


def accepted_rows(reply, package, config):
    """Map packet-local IDs before filtering. A missing or duplicate verdict is never a pass."""
    wire_items = reply.get("items")
    questions = reply.get("context_requests", [])
    if not isinstance(wire_items, list) or not isinstance(questions, list):
        return [], []
    compact = config.get("compact_receipt")
    by_wire = {str(i if compact else item["id"]): item for i, item in enumerate(package, 1)}

    def key(row):
        value = row.get("id") if isinstance(row, dict) else row
        return str(value) if type(value) in (str, int) else None

    counts = Counter(key(row) for row in wire_items)
    accepted = {}
    for row in wire_items:
        token = key(row)
        original = by_wire.get(token)
        if not original or counts[token] != 1:
            continue
        if compact and type(row) is int:
            row = dict(has_issue=False, issue="", issue_type="", suggestion="")
        if not isinstance(row, dict):
            continue
        verdict = {**row, "id":original["id"]}
        # Verification metadata belongs only to the local evidence worker.
        verdict.pop("_verification", None)
        try:
            review._validate_response_items({"items":[verdict]}, [original], config)
        except review.ReviewTaskError:
            continue
        accepted[original["id"]] = verdict

    mapped_questions = []
    for question in questions:
        if not isinstance(question, dict):
            continue
        original = by_wire.get(str(question.get("item_id")))
        if original and original["id"] in accepted:
            mapped_questions.append({**question, "item_id":original["id"]})
    return list(accepted.values()), mapped_questions


async def recover_review_rows(request, config, evidence_index, *, send, build_request, save, log, timeout):
    """Each root packet owns one scheduler slot. Children run in order and retry only missing rows."""
    package_index = request.metadata["package_index"]
    queue = deque([(request, True)])
    errors = {}
    pressure = False
    while queue:
        call, allow_split = queue.popleft()
        package = call.metadata["package"]
        try:
            response = await asyncio.wait_for(send(call), timeout)
        except asyncio.TimeoutError:
            response = LLMResponse(call.task_id, call.task_type, "", "", "", int(timeout*1000),
                                   1, False, FAILURES["timeout"], "timeout")
        reason = response.error_type
        rows, questions = [], []
        if response.success:
            try:
                reply = review._parse_json_object(response.content)
                if isinstance(reply, dict):
                    rows, questions = accepted_rows(reply, package, config)
            except (ValueError, TypeError):
                pass
            reason = response.response_metadata.get("partial_reason") or "incomplete"

        by_id = {item["id"]:item for item in package}
        received = {row["id"] for row in rows}
        missing = [item for item in package if item["id"] not in received]
        verification = collect_requests({"context_requests":questions}, package) if config.get("evidence_enabled") else {}
        ready = [row for row in rows if row["id"] not in verification]
        if ready:
            save([by_id[row["id"]] for row in ready], ready)
        if verification:
            pending = [row for row in rows if row["id"] in verification]
            selected = [by_id[row["id"]] for row in pending]
            evidence_call = build_request(package_index, selected)
            response.content = json.dumps({"items":pending, "context_requests":questions}, ensure_ascii=False)
            checked = await verify_response(
                evidence_call, response, index=evidence_index, send=send, config=config,
                parse=review._parse_json_object, validate=review._validate_response_items, log=log,
                timeout_seconds=timeout,
            )
            confirmed = []
            for row in review._parse_json_object(checked.content)["items"]:
                audit = row.get("_verification") or {}
                if audit.get("status") != "resolved":
                    pressure |= bool(audit.get("capacity_failure"))
                    errors[row["id"]] = audit.get("failure") or "未完成证据复核。"
                else:
                    confirmed.append(row)
            if confirmed:
                save([by_id[row["id"]] for row in confirmed], confirmed)

        if not missing:
            continue
        message = FAILURES.get(reason) or response.error or FAILURES["incomplete"]
        pressure |= reason not in {"truncated", "incomplete", "settled", "invalid_json"}
        # A single item cannot be split. After accepting a valid prefix we may
        # still retry one missing singleton, since it is a smaller request.
        if allow_split and len(package) > 1 and reason in {"truncated", "incomplete", "timeout", "invalid_json"}:
            half = (len(missing) + 1) // 2
            for start in range(0, len(missing), half):
                queue.append((build_request(package_index, missing[start:start+half]), False))
            log(f"第 {package_index} 包已收到 {len(rows)}/{len(package)} 条有效判定，仅补审剩余 {len(missing)} 条。")
        else:
            errors.update((item["id"], message) for item in missing)
            log(f"第 {package_index} 包有 {len(missing)} 条未完成。{message}")

    return LLMResponse(request.task_id, request.task_type, "", "", "", 0, 1, not errors,
                       "部分条目未完成。" if errors else "",
                       "review_backpressure" if pressure else "review_row_content",
                       response_metadata={"review_row_errors":errors, "capacity_failure":pressure})
