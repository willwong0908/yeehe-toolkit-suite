"""Regression coverage for the regexes actually exported and retained in project libraries."""
import json
import re

import pytest

import classic
from term_extractor_app import nontrans as tags
from term_extractor_app.models import NonTransElement, NonTransRegexRow


def test_shipped_and_fallback_recognize_the_same_spans():
    shipped = {r.rule_id: r for r in tags.load_builtin_nontrans_rules(tags.PACKAGED_NONTRANS_LIBRARY_FILE)}
    fallback = {r["rule_id"]:r["pattern"] for r in tags.DEFAULT_NONTRANS_BUILTIN_RULES}
    for rule_id in tags._PREVIOUS_BUILTIN_SIGNATURES:
        assert shipped[rule_id].pattern == fallback[rule_id]
    rows = tags.expand_nontrans_regex_rows(list(shipped.values()))
    checks = [
        ("At 42% capacity, 35% off, 7% discounts and 9 % more.", []),
        ("Formats: % d, %05d, %2$08.2f, %s, %% and %UserName%.", ["% d","%05d","%2$08.2f","%s","%%","%UserName%"]),
        ("%d%% and %s%d and %X%%Y%.", ["%d","%%","%s","%d","%X%","%Y%"]),
        ("GUI [Resume], [Save], [Settings]; [b]go[/b] [BTN_A] [icon:hp].", ["[b]","[/b]","[BTN_A]","[icon:hp]"]),
        ("Email dev-team@foo.example, call @actor, then @actor again.", ["@actor","@actor"]),
        ("""<link test='Level > 4' key="a > b">Go</link><img desc="X > Y" />""",
         ["<link test='Level > 4' key=\"a > b\">","</link>",'<img desc="X > Y" />']),
        ('<link title="broken > text', []),
        ('<color="A > B">go</color>', ['<color="A > B">','</color>']),
    ]
    for text, expected in checks:
        assert [m.text for m in tags.protect_nontrans_text(text,rows).matches] == expected
    assert tags.classify_nontrans_element('<link title="x > y">') == "html"


def test_generated_rule_must_cover_positives_and_leave_prose_editable():
    item = NonTransElement("1","[b]","bracket")
    def generated(pattern):
        data = {"rules":[{"covered_ids":["1"],"pattern":pattern,"element_type":"bracket"}]}
        return tags.parse_missing_regex_generation_response(json.dumps(data),{"1":item})
    broad = generated(r"\[[A-Za-z]+\]")
    assert not broad["resolved"] and "普通正文" in str(broad["item_issues"]["1"])
    assert not generated(r"\[i\]")["resolved"]
    assert generated(r"\[(?:b|i|u)\]")["resolved"]


def test_learning_and_legacy_project_use_the_same_guard(tmp_path):
    library = classic.project_library(tmp_path)
    rules = json.loads(library.read_text(encoding="utf8"))["rules"]
    old_percent = r"%(?:[A-Za-z_][A-Za-z0-9_]*%|(?:\d+\$)?[#0\- +']*(?:\d+)?(?:\.\d+)?[A-Za-z])"
    percent = next(r for r in rules if r["rule_id"] == "builtin_percent_var")
    percent.update(pattern=old_percent,empty_pattern=old_percent,examples=["%d"],enabled=False)
    custom = next(r for r in rules if r["rule_id"] == "builtin_bracket")
    custom.update(pattern=r"\[qh\]",empty_pattern=r"\[qh\]")
    broad = r"\[[A-Za-z]+\]"
    rules.append(dict(rule_id="project-old",name="旧泛化规则",source="project",element_type="bracket",
                      pattern=broad,examples=["[b]"],enabled=True))
    library.write_text(json.dumps({"rules":rules}),encoding="utf8")
    loaded = {r.rule_id:r for r in tags.load_builtin_nontrans_rules(library)}
    assert not loaded["project-old"].enabled and loaded["project-old"].conflict_notes
    assert loaded["builtin_percent_var"].pattern == tags.PERCENT_VAR
    assert not loaded["builtin_percent_var"].enabled and loaded["builtin_percent_var"].examples == ["%d"]
    assert loaded["builtin_bracket"].pattern == r"\[qh\]"
    bad = NonTransRegexRow("","","泛化",broad,"empty","bracket",examples=["[b]"])
    with pytest.raises(ValueError,match="反例"):
        classic.learn_rows(library,[bad],explain_rejection=True)
    safe = NonTransRegexRow("","","格式标签",r"\[kbd:\d+\]","empty","bracket",examples=["[kbd:8]"])
    assert classic.learn_rows(library,[bad,safe]) == 1
    assert classic.learn_rows(library,[safe]) == 0
    assert re.fullmatch(safe.regex,"[kbd:92]")
