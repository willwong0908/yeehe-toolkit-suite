import asyncio
import json
from unittest.mock import Mock

import httpx
import pytest

from term_extractor_app.ai_review import review_service as review
from term_extractor_app.ai_review.evidence_service import EVIDENCE_INSTRUCTION
from term_extractor_app.ai_review.prompt_service import DEFAULT_SYSTEM_PROMPT, DEFAULT_USER_PROMPT, uses_standard_receipt
from term_extractor_app.models import LLMRequest, ProviderSettings
from term_extractor_app.providers import OpenAICompatibleAdapter, stream_usage_options


rows = [
    {"id":"db-a", "source_text":"打开", "target_text":"Open"},
    {"id":"db-b", "source_text":"关闭", "target_text":"Open", "location":{"target_language":"fr"}},
]
cfg = {"compact_receipt":True, "source_language":"zh", "target_language":"en",
       "user_prompt":DEFAULT_USER_PROMPT, "evidence_enabled":True}


def test_initial_receipt_recovers_row_and_evidence_ids():
    packet = review._build_request_payload(rows, cfg)
    assert [r["id"] for r in packet["items"]] == [1, 2]
    assert "language" not in packet["items"][0] and packet["items"][1]["language"]["target"] == "fr"
    problem = dict(id=2,has_issue=True,issue_type="错译",issue="开关相反",suggestion="Fermer")
    receipt = {"items":[problem,1],"context_requests":[{"item_id":"2","kind":"neighbors","reason":"核对场景"}]}
    expanded = review._expand_compact_receipt(receipt, rows)
    review._validate_response_items(expanded, rows, cfg)
    assert expanded["items"] == [{**problem,"id":"db-b"},dict(id="db-a",has_issue=False,issue_type="",issue="",suggestion="")]
    assert expanded["context_requests"][0]["item_id"] == "db-b"
    assert not uses_standard_receipt(DEFAULT_USER_PROMPT + "\n附加自定义要求")


@pytest.mark.parametrize("items", [[1], [1,1], [True,2], [0,2], ["1",2], [1,{}], [1,3]])
def test_incomplete_or_ambiguous_reply_never_passes(items):
    with pytest.raises(review.ReviewTaskError):
        receipt = review._expand_compact_receipt({"items":items}, rows)
        review._validate_response_items(receipt, rows, cfg)


def test_usage_only_final_stream_chunk():
    usage = {"prompt_tokens":50,"completion_tokens":11,"prompt_cache_hit_tokens":10,
             "completion_tokens_details":{"reasoning_tokens":3}}
    def handle(request):
        assert json.loads(request.content)["stream_options"] == {"include_usage":True}
        events = [{"choices":[{"delta":{"content":"{}"}}]}, {"choices":[],"usage":usage}]
        return httpx.Response(200,text="".join("data: "+json.dumps(e)+"\n\n" for e in events)+"data: [DONE]\n\n")
    async def run():
        adapter = OpenAICompatibleAdapter("DeepSeek",ProviderSettings(base_url="https://api.deepseek.com",model="test"))
        await adapter.client.aclose()
        adapter.client = httpx.AsyncClient(transport=httpx.MockTransport(handle))
        try:
            req = LLMRequest(task_id="t",task_type="candidate_review_batch",prompt="test",
                             metadata={"stream_phase_callback":Mock()})
            reply = await adapter.send_prompt(req)
            assert reply.success and reply.response_metadata["usage"] == usage
        finally:
            await adapter.close()
    asyncio.run(run())
    assert stream_usage_options("https://other.example/api") == {}

@pytest.mark.parametrize(("stage","expected"), [
    ({}, (3000,30)),
    ({"batch_request_char_limit":20000}, (3000,30)),
    ({"batch_request_char_limit":1500,"max_items_per_request":20,"packaging_defaults_version":2}, (3000,30)),
    ({"batch_request_char_limit":1800,"max_items_per_request":12,"packaging_defaults_version":2}, (1800,12)),
    ({"batch_request_char_limit":1500,"max_items_per_request":20,"packaging_defaults_version":3}, (1500,20)),
])
def test_settings_upgrade_preserves_individual_batch_limits(stage,expected):
    from term_extractor_app.storage import SettingsStore, build_default_settings
    settings = build_default_settings()
    settings.input_defaults["ai_review_stage_settings"] = stage.copy()
    # Merge is an in-memory transformation, independent of the user's settings file.
    merged = SettingsStore._merge_missing_defaults(None,settings)
    actual = merged.input_defaults["ai_review_stage_settings"]
    assert (actual["batch_request_char_limit"],actual["max_items_per_request"]) == expected


def test_compact_receipt_keeps_evidence_schema_and_review_boundaries():
    config = {**cfg, "system_prompt": DEFAULT_SYSTEM_PROMPT}
    system = review._effective_system_prompt(config)
    request = review._build_user_prompt(config, json.dumps(review._build_request_payload(rows, config)),
                                        has_info=False)
    assert EVIDENCE_INSTRUCTION in system
    assert 'requires_project_term=true' in system
    assert '通过项直接写数字编号' in request
    assert 'item_id 使用同一批的编号' in request
