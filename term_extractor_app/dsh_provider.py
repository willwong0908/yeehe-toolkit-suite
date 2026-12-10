"""Transport for desktop-selected DSH profiles used by the detached legacy workers."""
from dataclasses import dataclass
from time import monotonic
from uuid import uuid4
import logging

import httpx

from .models import LLMRequest, LLMResponse, ProviderSettings


@dataclass
class DshProviderSettings(ProviderSettings):
    protocol: str = "openai-completions"
    review_run_id: str | None = None
    max_output_tokens: int | None = None
    max_tokens_field: str | None = None
    output_policy: str | None = None

    @classmethod
    def from_identity(cls, identity):
        required = {"key", "model", "baseURL", "protocol"}
        # Before route support only the official personal DeepSeek key was
        # accepted, and old callers supplied exactly key/model.
        if identity.get("key") and identity.get("model") and not any(k in identity for k in ("provider","baseURL","protocol")):
            identity = {**identity, "baseURL":"https://api.deepseek.com", "protocol":"openai-completions"}
        if not all(identity.get(k) for k in required) or identity["protocol"] not in ("openai-completions","anthropic-messages"):
            raise ValueError("模型服务地址、协议、凭据或模型名称缺失")
        return cls(api_key=identity["key"], model=identity["model"], base_url=identity["baseURL"], protocol=identity["protocol"],
                   max_output_tokens=identity.get("maxTokens"), max_tokens_field=identity.get("maxTokensField"), output_policy=identity.get("outputPolicy"))


async def request_completion(client, settings, messages, *, json_output=False, trace_headers=None):
    base = settings.base_url.rstrip("/")
    if not base or not settings.api_key or not settings.model:
        raise ValueError("模型服务地址、模型名称或凭据不完整")
    budget = settings.max_output_tokens
    if budget is not None and (type(budget) is not int or budget <= 0):
        raise ValueError("模型输出额度应为正整数")
    if settings.protocol == "openai-completions":
        payload = {"model": settings.model, "messages": messages, "stream": False}
        if settings.output_policy == "upstream":
            payload["_yeehe_output_policy"] = "upstream"
            budget = None
        budget_field = settings.max_tokens_field or "max_completion_tokens"
        if budget_field not in ("max_tokens", "max_completion_tokens"):
            raise ValueError("模型输出额度字段无效")
        if budget is not None:
            payload[budget_field] = budget
        if json_output:
            payload["response_format"] = {"type": "json_object"}
        def headers():
            result = {"Authorization": "Bearer " + settings.api_key}
            if trace_headers:
                result.update(trace_headers())
            return result
        # Some chat-compatible endpoints only support JSON by prompt, or the
        # older output-budget field. Only retry a rejected request and retain
        # the model's budget under the spelling that its endpoint accepts.
        while True:
            response = await client.post(base + "/chat/completions", json=payload, headers=headers())
            if response.status_code not in (400, 422):
                break
            error = response.text.lower()
            if "response_format" in payload and "response_format" in error:
                payload.pop("response_format")
            elif (not settings.max_tokens_field and "max_completion_tokens" in payload
                  and "max_completion_tokens" in error
                  and any(marker in error for marker in ("unsupported", "not supported", "unrecognized", "unknown", "not permitted"))):
                payload["max_tokens"] = payload.pop("max_completion_tokens")
            else:
                break
        response.raise_for_status()
        return response.json()
    if settings.protocol != "anthropic-messages":
        raise ValueError("当前模型协议不支持批处理")
    system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
    if budget is None:
        raise ValueError("当前 Messages 模型尚未提供最大输出额度，请在模型配置中补充已核实的值")
    payload = {"model": settings.model, "max_tokens": budget,
               "messages": [m for m in messages if m["role"] != "system"]}
    if system:
        payload["system"] = system
    root = base if base.endswith("/v1") else base + "/v1"
    response = await client.post(root + "/messages", json=payload,
                                 headers={"x-api-key": settings.api_key, "anthropic-version": "2023-06-01"})
    response.raise_for_status()
    data = response.json()
    content = "".join(block["text"] for block in data["content"] if block.get("type") == "text")
    usage = data.get("usage", {})
    counts = {}
    if type(usage.get("input_tokens")) is int and type(usage.get("output_tokens")) is int:
        input_tokens = usage["input_tokens"] + usage.get("cache_read_input_tokens", 0) + usage.get("cache_creation_input_tokens", 0)
        counts = {"prompt_tokens": input_tokens, "completion_tokens": usage["output_tokens"],
                  "total_tokens": input_tokens + usage["output_tokens"]}
    stop = data.get("stop_reason")
    return {"choices": [{"message": {"content": content},
                         "finish_reason": {"end_turn":"stop", "stop_sequence":"stop", "max_tokens":"length"}.get(stop, stop)}],
            "usage": counts}


class DshBatchAdapter:
    def __init__(self, provider, settings):
        self.provider = provider
        self.settings = settings
        self.client = httpx.AsyncClient(timeout=settings.timeout_seconds, trust_env=not settings.disable_system_proxy)

    async def send_prompt(self, request, attempt=1):
        started = monotonic()
        messages = request.messages or [{"role": "user", "content": request.prompt}]
        fields = {}
        try:
            trace = None
            batch_no = request.metadata.get("package_index")
            if self.settings.review_run_id and isinstance(batch_no, int) and batch_no > 0:
                packet = uuid4().hex
                def trace():
                    header = f"review/{self.settings.review_run_id}/{batch_no}/{packet}/{uuid4().hex}"
                    logging.getLogger(__name__).info("auto_batch %s", header)
                    return {"X-Yeehe-Batch":header}
            data = await request_completion(self.client, self.settings, messages,
                json_output=request.task_type.endswith("_batch"), trace_headers=trace)
            choice = data["choices"][0]
            text = choice["message"]["content"]
            usage = {"usage": data.get("usage") or {}}
            if choice.get("finish_reason") == "length" and hasattr(self, "recover_review_rows"):
                fields.update(success=False, error="回复达到长度上限", error_type="truncated",
                              content=text if isinstance(text, str) else "", response_metadata=usage)
            elif choice.get("finish_reason") != "stop" or not isinstance(text, str) or not text.strip():
                raise ValueError("回复不完整")
            else:
                fields.update(success=True, content=text, response_metadata=usage)
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            retryable = status in (408,429) or status >= 500
            metadata = {}
            detached = hasattr(self, "recover_review_rows")
            if detached and status == 429:
                wait = exc.response.headers.get("Retry-After")
                if wait is not None:
                    # Preserve an unparsable or very long server-mandated wait
                    # by leaving the task for resume instead of retrying early.
                    metadata["retry_after_seconds"] = int(wait) if wait.isascii() and wait.isdigit() and len(wait) < 10 else None
                try:
                    error = exc.response.json().get("error")
                except (ValueError, AttributeError):
                    error = None
                if isinstance(error, dict) and any(error.get(k) in ("insufficient_quota","account_quota_exceeded","billing_hard_limit_reached")
                                                   for k in ("code","type")):
                    retryable = False
            fields.update(success=False, content="", error=f"模型调用失败（HTTP {status}）",
                          error_type=f"http_{status}", retryable=retryable, response_metadata=metadata)
        except httpx.TransportError as exc:
            if hasattr(self, "recover_review_rows"):
                fields.update(success=False, content="", error="模型回执未确认，未自动重发", error_type="unconfirmed")
            elif isinstance(exc, httpx.TimeoutException):
                fields.update(success=False, content="", error="等待模型回复超时", error_type="timeout", retryable=True)
            else:
                fields.update(success=False, content="", error="模型连接失败", retryable=True)
        except (httpx.HTTPError, KeyError, IndexError, TypeError, ValueError):
            if hasattr(self, "recover_review_rows"):
                fields.update(success=False, content="", error="模型回执未确认，未自动重发", error_type="unconfirmed")
            else:
                fields.update(success=False, content="", error="模型连接失败或回复不完整", retryable=True)
        return LLMResponse(request.task_id, request.task_type, provider=self.provider, model=self.settings.model,
                           attempts=attempt, latency_ms=int((monotonic()-started)*1000), **fields)

    async def close(self):
        await self.client.aclose()

    async def test_connection(self):
        return await self.send_prompt(LLMRequest("connection-test", "test", "Reply OK"))

    async def list_models(self):
        # Model discovery belongs to the native DSH menu. The worker is bound to
        # the resolved route, including deployments that disable remote discovery.
        return True, "", [self.settings.model]
