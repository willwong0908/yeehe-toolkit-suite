"""Reusable schemas for empty localization tables in a Feishu group."""

FIELD_TYPES = {"text": 1, "number": 2, "select": 3, "date": 5, "checkbox": 7, "attachment": 17}

BUG_TYPES = [
    "拼写错误 / Spelling", "语法错误 / Grammar", "标点或文本格式 / Punctuation or formatting",
    "术语不一致 / Terminology", "错译 / Mistranslation", "可读性低 / Readability",
    "翻译缺失 / Missing translation", "乱码 / Garbled text", "字体或字形 / Font or glyph",
    "画面问题 / Visual issue", "文化或政治敏感 / Cultural sensitivity",
    "文字超框或截断 / Overflow or truncation", "功能问题 / Functional issue",
    "界面排版 / UI layout", "代码露出 / Exposed code", "文本优化 / Text improvement",
]

LANGUAGES = [
    "English", "French", "German", "Japanese", "Korean", "Simplified Chinese",
    "Traditional Chinese", "Spanish (Spain)", "Spanish (Latin America)",
    "Portuguese (Brazil)", "Portuguese (Portugal)", "Italian", "Polish",
    "Ukrainian", "Russian", "Vietnamese", "Indonesian", "Thai", "Malay",
    "Filipino", "Hindi", "All languages",
]


def template_fields(template):
    if template == "querysheet":
        return [{"name": name, "type": "checkbox" if name == "是否解决" else "text"}
                for name in ("Key / strID", "原文", "译文", "问题", "回答", "是否解决", "追加问题", "追加回答")]
    if template == "buglist":
        return [
            *({"name": name, "type": "text"} for name in ("ID", "Source Text", "Translation", "Revised Translation")),
            {"name": "Type", "type": "select", "options": BUG_TYPES.copy()},
            {"name": "Screenshot", "type": "attachment"},
            {"name": "Can Fix via Langpack", "type": "select", "options": ["Yes", "No", "To confirm"]},
            {"name": "Language", "type": "select", "options": LANGUAGES.copy()},
            {"name": "Notes", "type": "text"},
        ]
    raise ValueError("未知建表模板")


def api_field(field):
    result = {"field_name": field["name"], "type": FIELD_TYPES[field["type"]]}
    if field["type"] == "select":
        result["property"] = {"options": [{"name": value} for value in field["options"]]}
    return result
