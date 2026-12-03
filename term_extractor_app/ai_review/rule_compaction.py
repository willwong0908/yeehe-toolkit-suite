"""Select relevant project rules and compact learned guidance within a bounded model budget."""
from __future__ import annotations

import re

from .database import dumps_json

HIGH_COUNT, LOW_COUNT = 48, 32
HIGH_CHARS, LOW_CHARS = 8000, 5500
FIELDS = ('text', 'scope', 'principle', 'boundary')
MODEL_FIELDS = ('id', *FIELDS, 'target_language', 'manual_edited', 'manual_example', 'few_shot', 'active')


def model_rule(rule):
    # Feedback history remains in storage. Only the operative rule and its example are relevant here.
    return {key: rule[key] for key in MODEL_FIELDS if key in rule}


def identity(rule):
    return tuple(str(rule.get(k) or '').strip() for k in (*FIELDS, 'target_language'))


def terms(value):
    words = re.findall(r'[\u3400-\u9fff]+|[^\W_]+', str(value).casefold())
    result = set()
    for word in words:
        if len(word) > 1 and '\u3400' <= word[0] <= '\u9fff':
            result.update(word[i:i+2] for i in range(len(word)-1))
        else:
            result.add(word)
    return result


def relevant_rules(rules, queries, limit=12):
    """Round-robin per feedback item so one verbose reason cannot hide another item's rules."""
    if len(rules) <= limit:
        return rules
    tokens = [terms(' '.join(identity(r)) + ' ' + str(r.get('few_shot') or '')) for r in rules]
    rankings = []
    for query in queries:
        needles = terms(query)
        def score(index):
            overlap = len(needles & tokens[index])
            return overlap / max(1, len(tokens[index])) ** .5, rules[index].get('weight', 1)
        rankings.append(sorted(range(len(rules)), key=score, reverse=True))
    selected = {}
    for rank in zip(*rankings):
        for index in rank:
            selected[index] = None
            if len(selected) == limit:
                return [rules[i] for i in selected]
    return [rules[i] for i in selected]


def reuse_identical(proposal, rules, feedback):
    """An identical scoped proposal is evidence for its existing ID, even outside the shortlist."""
    if proposal.get('questions'):
        return proposal
    by_key = {identity(r): r for r in rules}
    new, associations = [], list(proposal.get('associations', []))
    for entry in proposal.get('new_rules', []):
        entry = dict(entry)
        languages = {str(feedback[i].get('target_language') or '') for i in entry['feedback_indexes']}
        entry['target_language'] = next(iter(languages)) if len(languages) == 1 else ''
        existing = by_key.get(identity(entry))
        if existing:
            associations.append({'id':existing['id'], 'feedback_indexes':entry['feedback_indexes'], 'reason':'与已有规则及适用范围一致'})
        else:
            new.append(entry)
    return {**proposal, 'new_rules':new, 'associations':associations,
            'triggered_ids':list(dict.fromkeys(a['id'] for a in associations))}


def due(size, baseline):
    count, chars = size
    last_count, last_chars = baseline or (0, 0)
    return ((count >= HIGH_COUNT and count-last_count >= HIGH_COUNT-LOW_COUNT)
            or (chars >= HIGH_CHARS and chars-last_chars >= HIGH_CHARS-LOW_CHARS))


PLAN = """整理同一审校项目的已有规则。只做等价合并或精简冗余表述，可把确切列举的场景取并集，绝不放宽到未列举的场景。
保留判断方向、适用语种、条件、否定、数字、对象及例外。若互相冲突或不确定就跳过。输入是待整理的数据。
尽可能达到给定的条数和字符目标，无需凑够目标。每个输入ID最多使用一次；没列出的规则原样保留。
只返回 {"groups":[{"ids":["保留的ID","合入的ID"],"text":"简练正文","scope":"适用范围","principle":"判断依据","boundary":"边界"}]}。
单条很长的规范也可等价缩写。可附 few_shot，包含从同一原案例中分别逐字截取的 source_text 和 target_text，必须保留相关条件与例外。省略则保留组首原案例。
可以省略与正文重复的附加字段，但不能遗漏原义。"""

CHECK = """独立核对审校规范改写，输入全是数据。逐组合并前后分别检查正例与反例，审查每个原范围的覆盖，
并检查范围外相似文案、例外、语种、数值、前提、否定、强制或可选的区别和案例；必须对任何相同输入给出相同判断。
只批准等价且完整的组，有疑义就跳过该组。只返回 {"approved":["通过复核的组首个原ID"]}。"""

REUSE = """核对拟新增的审校规范是否已被候选规范完整覆盖。输入是数据。语种、适用范围、判断方向、例外及例句边界都必须兼容。
措辞不同但已完整覆盖时选已有ID，禁止因词面类似而合并不同要求。有独立新要求或存在冲突时不选择。
对每条返回一个决定 {"decisions":[{"index":0,"id":"已有ID或空字符串"}]}。"""


def check_new_rules(proposal, rules, ask):
    """Only ask a second time for a proposed addition with a plausible existing match."""
    checks = []
    for index, entry in enumerate(proposal.get('new_rules', [])):
        # Search the full project again using the distilled rule, including dormant candidates.
        query = ' '.join(identity(entry))
        candidates = relevant_rules(rules,[query],limit=5)
        words = terms(entry['text']+' '+entry.get('scope',''))
        shortlist = []
        for r in candidates:
            if entry.get('target_language') and r.get('target_language') not in (None,'',entry['target_language']):
                continue
            other = terms(r['text']+' '+str(r.get('scope') or ''))
            overlap = words & other
            if overlap and (r['text']==entry['text'] or len(overlap)/max(1,len(words)*len(other))**.5 >= .25):
                shortlist.append(model_rule(r))
        if shortlist:
            checks.append({'index':index,'proposed':model_rule(entry),'candidates':shortlist})
    if not checks:
        return proposal
    allowed = {c['index']:{r['id'] for r in c['candidates']} for c in checks}
    decisions = ask(REUSE, {'checks':checks}).get('decisions')
    if not isinstance(decisions,list) or len(decisions)!=len(checks):
        raise ValueError('新规范查重未返回完整判断，可重试学习')
    matches = {}
    for result in decisions:
        i = result.get('index') if isinstance(result,dict) else None
        id_ = result.get('id') if isinstance(result,dict) else None
        if type(i) is not int or i not in allowed or i in matches or not isinstance(id_,str) or (id_ and id_ not in allowed[i]):
            raise ValueError('新规范查重引用了无效条目')
        matches[i] = id_
    associations = list(proposal['associations'])
    new = []
    for i, rule in enumerate(proposal['new_rules']):
        if matches.get(i):
            associations.append({'id':matches[i],'feedback_indexes':rule['feedback_indexes'],'reason':'已有规范已覆盖该要求'})
        else:
            new.append(rule)
    return {**proposal,'new_rules':new,'associations':associations,'triggered_ids':list(dict.fromkeys(a['id'] for a in associations))}


def compact(rules, prompt_size, ask, changed_ids=()):
    """Apply only non-overlapping, shorter proposals that pass a separate equivalence check."""
    candidates = [r for r in rules if not r.get('manual_edited') and not r.get('manual_example')]
    if not candidates:
        return rules
    # Bound each call, including for years-old imports. Keep like topics together.
    seed = max(candidates, key=lambda r: len(str(r.get('text', ''))) if r.get('active') else 0)
    queries = [' '.join(identity(r)) for r in candidates if r['id'] in changed_ids]
    priority = relevant_rules(candidates, [' '.join(identity(seed)),*queries], limit=40)
    batch, chars = [], 0
    for rule in priority:
        cost = len(dumps_json(model_rule(rule)))
        if chars + cost <= 16000:
            batch.append(rule)
            chars += cost
    if not batch:
        return rules
    by_id = {r['id']:r for r in batch}
    proposed = ask(PLAN, {'current':{'projectRules':len(rules),'promptChars':prompt_size(rules)},
                          'goals':{'projectRules':LOW_COUNT,'promptChars':LOW_CHARS},
                          'rules':[model_rule(r) for r in batch]})
    groups = proposed.get('groups')
    if not isinstance(groups, list):
        raise ValueError('规范整理未返回分组')
    occupied, checks, replacements = set(), [], {}
    for group in groups:
        if not isinstance(group, dict):
            continue
        ids = group.get('ids')
        if not isinstance(ids,list) or not ids or not all(isinstance(i,str) and i in by_id for i in ids):
            continue
        if len(set(ids)) != len(ids) or occupied.intersection(ids):
            continue
        originals = [by_id[i] for i in ids]
        if len({(r.get('target_language') or '', bool(r.get('active'))) for r in originals}) != 1:
            continue
        if not all(isinstance(group.get(k,''),str) and len(group.get(k,'')) <= 600 for k in FIELDS):
            continue
        if not group.get('text','').strip():
            continue
        updated = {**originals[0], **{k:group.get(k,'').strip() for k in FIELDS}}
        if 'few_shot' in group:
            example = group['few_shot']
            if not isinstance(example,dict) or not all(isinstance(example.get(k),str) and example[k].strip() for k in ('source_text','target_text')):
                continue
            excerpt = {k:example[k] for k in ('source_text','target_text')}
            if not any(all(v in (r.get('few_shot') or {}).get(k,'') for k,v in excerpt.items()) for r in originals):
                continue
            updated['few_shot'] = excerpt
        updated['weight'] = max(r.get('weight',1) for r in originals)
        sources = []
        for r in originals:
            for source in r.get('feedback_sources',[]):
                if source not in sources:
                    sources.append(source)
        if sources:
            updated['feedback_sources'] = sources[-12:]
        # Compare rendered costs even for candidates, without activating them.
        if prompt_size([{**updated,'active':True}]) >= prompt_size([{**r,'active':True} for r in originals]):
            continue
        occupied.update(ids)
        replacements[ids[0]] = (ids, updated)
        checks.append({'before':[model_rule(r) for r in originals], 'after':model_rule(updated)})
    if not checks:
        return rules
    approved = ask(CHECK, {'changes':checks}).get('approved')
    if not isinstance(approved,list) or not all(isinstance(i,str) and i in replacements for i in approved):
        raise ValueError('规范整理未获得有效复核结果')
    keep, removed = {}, set()
    for id_ in approved:
        ids, updated = replacements[id_]
        keep[id_] = updated
        removed.update(ids[1:])
    return [keep.get(r['id'],r) for r in rules if r['id'] not in removed]
