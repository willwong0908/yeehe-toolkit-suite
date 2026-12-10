"""Verified endpoint-specific capacities. Unknown routes retain upstream defaults."""
import json
from pathlib import Path

VERIFIED = json.loads(Path(__file__).with_name("model-capabilities.json").read_text("utf-8"))
FIELDS = ("context_window", "max_output_tokens", "max_input_tokens")

def declared(info):
    provider = info.get("top_provider") or {}
    names = {
        "context_window": ("context_window", "context_length", "contextWindow"),
        "max_output_tokens": ("max_output_tokens", "max_completion_tokens", "max_output_length", "outputTokenLimit"),
        "max_input_tokens": ("max_input_tokens", "inputTokenLimit"),
    }
    return {field:min(values) for field, aliases in names.items()
            if (values := [row[k] for row in (info, provider) if isinstance(row,dict) for k in aliases
                           if type(row.get(k)) is int and row[k] > 0])}

def capacity(base, model, overrides=None, advertised=None):
    base = base.rstrip("/")
    configured = (overrides or {}).get(base, {}).get(model, {})
    alias = configured.get("alias_of")
    documented = VERIFIED.get(base, {}).get(alias or model, {})
    if alias and not documented:
        raise ValueError("模型别名必须指向该线路已核实的模型")
    # An endpoint/operator may impose smaller limits than the publisher.
    result = {}
    for field in FIELDS:
        values = [row[field] for row in (documented, configured, advertised or {})
                  if type(row.get(field)) is int and row[field] > 0]
        if values:
            result[field] = min(values)
    return result

def auto_capacity(routing, overrides=None):
    cfg = routing.settings()
    from .auto_routing import PROVIDERS
    routes = [(PROVIDERS[p][1], cfg[p]) for p in ("ark","deepseek") if routing.key(p)]
    if not routes:
        return {"pass_through":True}
    # Publish the selected primary. A fallback resolves its own capacity when used.
    base, model = routes[0]
    result = capacity(base,model,overrides)
    if all(k in result for k in FIELDS[:2]):
        return result
    candidates = [info for base,_ in routes for info in VERIFIED.get(base,{}).values()]
    return {**result,"pass_through":True,
            "context_reference":max(info["context_window"] for info in candidates if info.get("context_window")),
            "output_reference":max(info["max_output_tokens"] for info in candidates if info.get("max_output_tokens"))}


def fit_output(body, limits):
    data = dict(body)
    requested = {k:data[k] for k in ("max_tokens","max_completion_tokens") if data.get(k) is not None}
    if any(type(v) is not int or v < 1 for v in requested.values()) or len(set(requested.values())) > 1:
        raise ValueError("输出额度需为一个正整数")
    maximum = limits.get("max_output_tokens")
    if requested and maximum and next(iter(requested.values())) > maximum:
        raise ValueError("请求输出额度超过当前线路核实的最大输出")
    value = next(iter(requested.values()), maximum)
    window = limits.get("context_window")
    if window and value:
        # UTF-8 bytes give a conservative upper bound for text BPE inputs.
        # Image tokenization belongs to the native multimodal adapter.
        def text_only(value):
            if isinstance(value, dict):
                if value.get("type") in ("image_url", "input_image"):
                    return {}
                return {k:text_only(v) for k,v in value.items()}
            if isinstance(value, list):
                return [text_only(v) for v in value]
            return value
        text = json.dumps(text_only({k:v for k,v in data.items() if k not in requested}),
                          ensure_ascii=False, separators=(",",":"))
        available = window - len(text.encode("utf-8")) - min(4096, window//16)
        if available <= 0:
            raise ValueError("输入超过当前线路的上下文容量，请先压缩或分批")
        value = min(value, available)
    if value:
        for field in requested:
            data[field] = value
        if not requested:
            data["max_tokens"] = value
    return data
