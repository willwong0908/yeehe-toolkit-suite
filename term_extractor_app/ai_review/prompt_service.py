from __future__ import annotations

import hashlib
import uuid
from typing import Any

from .database import get_connection, utc_now


DEFAULT_TEMPLATE_NAME = "\u901a\u7528\u5ba1\u6821"
DEFAULT_SYSTEM_PROMPT = """你是一名专业的多语言游戏翻译质量审校员。请严格对照原文与译文，全面识别翻译质量问题，确保译文准确、自然、完整，符合游戏语境及目标语言的表达习惯。

审校要求：

1. **准确性与完整性**：逐项核对原文中的关键信息，检查译文是否存在错译、漏译、无依据增译、语义偏差或逻辑关系错误。特别注意否定、条件、数量、程度、范围、指代、因果关系及游戏机制等容易被忽略的细节。即使译文整体通顺，也不能忽略局部错误。

2) **语言正确性**：检查错别字、拼写、语法、词语搭配、表达歧义及明显不自然的表达，同时检查术语、标点、Tag、变量和必要格式是否存在错误。

3. **合理本地化**：接受准确传达原意的意译、口语化及本地化调整，不要求逐字对应。但不得遗漏、改变原文含义，或添加缺乏依据的信息。

只输出符合要求的JSON。"""
DEFAULT_USER_PROMPT = (
    "\u8bf7\u5ba1\u6821\u4ee5\u4e0b JSON \u6761\u76ee\uff0c\u8fd4\u56de\u4e25\u683c JSON\uff0c"
    "\u4e0d\u8981\u8f93\u51fa\u989d\u5916\u89e3\u91ca\u3002\n\n"
    "\u8981\u6c42\uff1a\n"
    "1. \u8fd4\u56de\u683c\u5f0f\u5fc5\u987b\u662f {\"items\":[...]}\u3002\n"
    "2. \u6bcf\u4e2a\u6761\u76ee\u5fc5\u987b\u5305\u542b id\u3001has_issue\u3001issue_type\u3001issue\u3001suggestion\u3002\n"
    "3. \u5982\u679c\u6ca1\u6709\u95ee\u9898\uff0chas_issue \u4e3a false\uff0cissue_type\u3001issue\u3001suggestion \u8fd4\u56de\u7a7a\u5b57\u7b26\u4e32\u3002\n"
    "4. 如果有问题，issue_type 根据实际发现的错误自行归纳简洁、准确的中文分类。"
    "分类包括但不限于：错字、语法错误、漏译、多译、错译、术语错误、标点错误、格式错误、Tag错误等。\n"
    "5. \u5982\u679c\u6709\u95ee\u9898\uff0csuggestion \u5fc5\u987b\u53ea\u586b\u5199\u5b8c\u6574\u4fee\u6539\u540e\u7684\u8bd1\u6587\u53e5\u5b50\uff0c\u4e0d\u8981\u89e3\u91ca\uff0c\u4e0d\u8981\u5199\u4fee\u6539\u7406\u7531\uff0c\u4e0d\u8981\u53ea\u5199\u7247\u6bb5\u3002\n"
    "6. \u5982\u679c\u6761\u76ee\u5305\u542b info \u5b57\u6bb5\uff0c\u8bf7\u628a info \u4f5c\u4e3a\u53c2\u8003\u4fe1\u606f\uff1b"
    "info \u4e2d category \u662f\u4fe1\u606f\u7c7b\u522b\uff0cvalue \u662f\u4fe1\u606f\u5185\u5bb9\u3002\n"
    "7. \u5982\u679c\u6761\u76ee\u4e0d\u5305\u542b info \u5b57\u6bb5\uff0c\u4e0d\u8981\u5047\u8bbe\u5b58\u5728\u53c2\u8003\u4fe1\u606f\u3002\n\n"
    "{term_review}\n\n"
    "\u5f85\u5ba1\u6821 JSON\uff1a\n"
    "{text}"
)
# SHA-256 of each shipped (system + NUL + user) pair. Compare the entire pair
# so editing either prompt protects both from automatic replacement.
LEGACY_DEFAULT_PROMPT_SIGNATURES = frozenset({
    "fe179ffcb64297dbfa5e9723e280e69e083ea6ccdfce5ef38a21b89762759fe8",  # 2.2.1-2.2.9
    "c075c204d0687071cd606d383a9e03e7729efcb113f2a8f1d75680a452e51339",  # 2.1.3-2.2.0
    "19e2cd9cf9dae83518d5c45c712735e05d93809378c1751295e4b3ff7ec2029e",  # 2.1.1
    "af47c1c14e744527d875666791b89f79fa982eceb7b59d576ff4bedc7bb8013d",  # Initial default
})


def uses_standard_receipt(template: str) -> bool:
    normalized = template.replace("\r\n", "\n").replace("{term_review}\n\n", "")
    # v2.2.9's built-in template is still present in projects with edited system prompts.
    return normalized == DEFAULT_USER_PROMPT.replace("{term_review}\n\n", "") or hashlib.sha256(normalized.encode()).hexdigest() == (
        "3a5be06ac7406fe2a1565da9ba85693a0485682717214a7f37b143bec159a293"
    )


def _prompt_pair_signature(system_prompt: str, user_prompt: str) -> str:
    # Browsers can save Windows line endings; other whitespace remains exact.
    normalized = [text.replace("\r\n", "\n").replace("\r", "\n") for text in (system_prompt, user_prompt)]
    return hashlib.sha256("\0".join(normalized).encode("utf-8")).hexdigest()


def ensure_default_prompt_template() -> None:
    with get_connection() as conn:
        row = conn.execute(
            "SELECT id, system_prompt, user_prompt FROM prompt_templates WHERE is_default = 1 LIMIT 1"
        ).fetchone()
        if row:
            if _prompt_pair_signature(row["system_prompt"], row["user_prompt"]) in LEGACY_DEFAULT_PROMPT_SIGNATURES:
                conn.execute(
                    """
                    UPDATE prompt_templates
                    SET system_prompt = ?, user_prompt = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (DEFAULT_SYSTEM_PROMPT, DEFAULT_USER_PROMPT, utc_now(), row["id"]),
                )
            return
        now = utc_now()
        conn.execute(
            """
            INSERT INTO prompt_templates (
                id, name, system_prompt, user_prompt, is_default, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, 1, ?, ?)
            """,
            (uuid.uuid4().hex, DEFAULT_TEMPLATE_NAME, DEFAULT_SYSTEM_PROMPT, DEFAULT_USER_PROMPT, now, now),
        )


def reset_default_prompt_template() -> dict[str, Any]:
    now = utc_now()
    with get_connection() as conn:
        row = conn.execute("SELECT id FROM prompt_templates WHERE is_default = 1 LIMIT 1").fetchone()
        if row:
            template_id = row["id"]
            conn.execute(
                """
                UPDATE prompt_templates
                SET name = ?, system_prompt = ?, user_prompt = ?, updated_at = ?
                WHERE id = ?
                """,
                (DEFAULT_TEMPLATE_NAME, DEFAULT_SYSTEM_PROMPT, DEFAULT_USER_PROMPT, now, template_id),
            )
        else:
            template_id = uuid.uuid4().hex
            conn.execute(
                """
                INSERT INTO prompt_templates (
                    id, name, system_prompt, user_prompt, is_default, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, 1, ?, ?)
                """,
                (template_id, DEFAULT_TEMPLATE_NAME, DEFAULT_SYSTEM_PROMPT, DEFAULT_USER_PROMPT, now, now),
            )
    return get_prompt_template(template_id)


def list_prompt_templates() -> list[dict[str, Any]]:
    ensure_default_prompt_template()
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT * FROM prompt_templates
            ORDER BY is_default DESC, updated_at DESC
            """
        ).fetchall()
    return [_template_to_dict(row) for row in rows]


def get_prompt_template(template_id: str | None = None) -> dict[str, Any]:
    ensure_default_prompt_template()
    with get_connection() as conn:
        if template_id:
            row = conn.execute("SELECT * FROM prompt_templates WHERE id = ?", (template_id,)).fetchone()
        else:
            row = conn.execute("SELECT * FROM prompt_templates WHERE is_default = 1 LIMIT 1").fetchone()
    if not row:
        raise ValueError("提示词模板不存在")
    return _template_to_dict(row)


def save_prompt_template(
    *,
    template_id: str | None,
    name: str,
    system_prompt: str,
    user_prompt: str,
    forbidden_words_text: str = "",
) -> dict[str, Any]:
    if "{text}" not in user_prompt:
        raise ValueError("用户提示词必须包含 {text} 占位符")
    now = utc_now()
    with get_connection() as conn:
        if template_id:
            row = conn.execute("SELECT is_default FROM prompt_templates WHERE id = ?", (template_id,)).fetchone()
            if not row:
                raise ValueError("提示词模板不存在")
            conn.execute(
                """
                UPDATE prompt_templates
                SET name = ?, system_prompt = ?, user_prompt = ?, forbidden_words_text = ?, updated_at = ?
                WHERE id = ?
                """,
                (name, system_prompt, user_prompt, str(forbidden_words_text or ""), now, template_id),
            )
            saved_id = template_id
        else:
            saved_id = uuid.uuid4().hex
            conn.execute(
                """
                INSERT INTO prompt_templates (
                    id, name, system_prompt, user_prompt, forbidden_words_text, is_default, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, 0, ?, ?)
                """,
                (saved_id, name, system_prompt, user_prompt, str(forbidden_words_text or ""), now, now),
            )
    return get_prompt_template(saved_id)


def delete_prompt_template(template_id: str) -> dict[str, Any]:
    """Delete a custom template and rebind every affected conversation safely."""
    ensure_default_prompt_template()
    with get_connection() as conn:
        row = conn.execute("SELECT is_default FROM prompt_templates WHERE id = ?", (template_id,)).fetchone()
        if not row:
            raise ValueError("提示词模板不存在")
        if row["is_default"]:
            raise ValueError("默认提示词模板不能删除，请使用恢复默认")
        default_row = conn.execute("SELECT id FROM prompt_templates WHERE is_default = 1 LIMIT 1").fetchone()
        if not default_row:
            raise ValueError("默认提示词模板不存在")
        default_id = str(default_row["id"])
        conn.execute("DELETE FROM prompt_templates WHERE id = ?", (template_id,))
        # A session stores only the selected id. Rebind it in the same
        # transaction so the composer never displays a fallback name while its
        # saved id still points to a deleted template.
        conn.execute(
            "UPDATE review_sessions SET prompt_template_id = ?, updated_at = ? WHERE prompt_template_id = ?",
            (default_id, utc_now(), template_id),
        )
    return get_prompt_template(default_id)


def _template_to_dict(row: Any) -> dict[str, Any]:
    return {
        "id": row["id"],
        "name": row["name"],
        "system_prompt": row["system_prompt"],
        "user_prompt": row["user_prompt"],
        "forbidden_words_text": row["forbidden_words_text"] if "forbidden_words_text" in row.keys() else "",
        "is_default": bool(row["is_default"]),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }
