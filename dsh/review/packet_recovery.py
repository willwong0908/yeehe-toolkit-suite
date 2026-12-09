"""Row-level recovery for routed DSH review packets."""
import asyncio
import json
import re
from collections import Counter, deque

from term_extractor_app.ai_review import review_service as review
from term_extractor_app.ai_review.evidence_service import collect_requests, verify_response
from term_extractor_app.models import LLMResponse


FAILURES = {
    "truncated": "模型回复达到长度上限。",
    "incomplete": "未收到可校验的完整条目。",
    "timeout": "等待模型回复超时。",
    "settled": "此批已经计费，未收到完整结果。",
    "unconfirmed": "模型回执未确认，未自动重发。",
}


def truncated_items(text, require_context):
    """Read only delimited JSON items. An unfinished evidence trailer cannot authorize a pass."""
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, count=1, flags=re.I)
    try:
        obj = json.loads(text.removesuffix("```").strip())
    except ValueError:
        obj = None
    if isinstance(obj, dict) and isinstance(obj.get("items"), list):
        if not require_context or isinstance(obj.get("context_requests"), list):
            return obj
        return None

    decoder = json.JSONDecoder()
    header = re.match(r'^\{\s*"context_requests"\s*:\s*', text)
    questions = []
    if header:
        try:
            questions, offset = decoder.raw_decode(text, header.end())
        except ValueError:
            return None
        if not isinstance(questions, list) or any(not isinstance(q, dict) for q in questions):
            return None
        start = re.compile(r'\s*,\s*"items"\s*:\s*\[\s*').match(text, offset)
    elif not require_context:
        start = re.match(r'^\{\s*"items"\s*:\s*\[\s*', text)
    else:
        return None
    if not start:
        return None
    rows = []
    index = start.end()
    delimiter = re.compile(r'\s*([,\]])\s*')
    while index < len(text):
        try:
            row, end = decoder.raw_decode(text, index)
        except ValueError:
            break
        boundary = delimiter.match(text, end)
        if not boundary:
            break
        rows.append(row)
        if boundary.group(1) == "]":
            break
        index = boundary.end()
    return {"items":rows, "context_requests":questions}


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


async def recover_review_rows(request, config, evidence_index, *, send, build_request, save, log, timeout, detached=False):
    """Each root packet owns one scheduler slot. Children run in order and retry only missing rows."""
    package_index = request.metadata["package_index"]
    queue = deque([(request, True)])
    errors = {}
    pressure = False

    async def send_packet(call):
        response = await send(call)
        # A detached provider can explicitly reject a request before returning
        # any output. Allow one retry for that HTTP failure. Never replay a
        # received partial result or a request whose receipt was lost.
        if detached and response.retryable and response.error_type == "http_429":
            delay = response.response_metadata.get("retry_after_seconds", 1)
            if delay is not None and delay < timeout:
                await asyncio.sleep(delay)
                response = await send(call)
        if response.error_type == "truncated" and response.content:
            # The legacy HTTP worker can receive a normal response cut at its
            # output limit. Evidence follow-ups have no new context requests.
            reply = truncated_items(response.content, bool(config.get("evidence_enabled") and "package" in call.metadata))
            if reply is not None:
                response.success = True
                response.content = json.dumps(reply, ensure_ascii=False)
                response.response_metadata["partial_reason"] = "truncated"
        return response

    while queue:
        call, allow_split = queue.popleft()
        package = call.metadata["package"]
        try:
            response = await asyncio.wait_for(send_packet(call), timeout)
        except asyncio.TimeoutError:
            reason = "unconfirmed"
            response = LLMResponse(call.task_id, call.task_type, "", "", "", int(timeout*1000),
                                   1, False, FAILURES[reason], reason)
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
        # A partial payload is not proof of settlement. Preserve rows that
        # need no further calls, but do not dispatch evidence or sibling work.
        ready = [row for row in rows if row["id"] not in verification]
        if ready:
            save([by_id[row["id"]] for row in ready], ready)
        if reason in {"unconfirmed", "timeout"}:
            unresolved = [item["id"] for item in missing] + list(verification)
            unresolved.extend(item["id"] for queued, _ in queue for item in queued.metadata["package"])
            errors.update((id_, FAILURES["unconfirmed"]) for id_ in unresolved)
            pressure |= bool(unresolved)
            if unresolved:
                log(f"第 {package_index} 包有 {len(unresolved)} 条待处理。{FAILURES['unconfirmed']}")
            break
        if verification:
            pending = [row for row in rows if row["id"] in verification]
            selected = [by_id[row["id"]] for row in pending]
            evidence_call = build_request(package_index, selected)
            response.content = json.dumps({"items":pending, "context_requests":questions}, ensure_ascii=False)
            checked = await verify_response(
                evidence_call, response, index=evidence_index, send=send_packet, config=config,
                parse=review._parse_json_object, validate=review._validate_response_items, log=log,
                timeout_seconds=timeout, detached=detached, stop_on_unknown_receipt=True,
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
            if checked.response_metadata.get("receipt_unconfirmed"):
                unresolved = [item["id"] for item in missing]
                unresolved.extend(item["id"] for queued, _ in queue for item in queued.metadata["package"])
                errors.update((id_, FAILURES["unconfirmed"]) for id_ in unresolved)
                pressure |= bool(unresolved)
                break

        if not missing:
            continue
        message = FAILURES.get(reason) or response.error or FAILURES["incomplete"]
        pressure |= reason not in {"truncated", "incomplete", "settled", "invalid_json"}
        # A single item cannot be split. After accepting a valid prefix we may
        # still retry one missing singleton, since it is a smaller request.
        if allow_split and len(package) > 1 and reason in {"truncated", "incomplete", "invalid_json"}:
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
