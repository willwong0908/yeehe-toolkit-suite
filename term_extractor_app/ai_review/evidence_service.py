"""Bounded, read-only evidence requests over the current task's frozen inputs."""
from __future__ import annotations

import hashlib
import json
import asyncio
from typing import Any

PROTOCOL_VERSION = 3
EVIDENCE_INSTRUCTION = """按需查证工作方法（不改变本次审校范围）：
完整检查每条原译文和独立问题，不能因规范或案例相似而整条免检。
若存在会影响判断的具体疑点，可在最终 JSON 顶层额外返回 context_requests 数组；明确的条目无需请求。
如果拟报错的依据是对文本用途、项目命名惯例或占位符展开的推测，且现有信息不足以证实，必须先提交查证请求，不能把推测当成已确认错误。例如是否应翻译某个名称取决于界面用途时，应搜索同用途条目的实际写法，而不是直接判未翻译。
专有建筑、道具、角色名称与字面译法不一致时，先区分项目命名与可由句内证实的指代错误。仅凭回译不同不得判术语错误。缺少项目命名依据且影响结论时，必须返回对应的 context_requests 并写明需要核对哪两个名称。
每项为 {"item_id":"本批ID","kind":"search|neighbors|terms|rules","query":"具体关键词或规范ID","field":"all|source|target|info","reason":"要解决的具体疑点"}。
判断依赖项目正式译名时，必须包含 kind=terms、requires_project_term=true 的请求，query 逐字填写原文中的待核对术语。普通句意查证不设置此标记。
search 仅查同文件的原译文及真实参考信息；neighbors 只查同文件同工作表邻行，位置相邻不代表相关；terms 查冻结术语；rules 查本次会话规范。
可为已报问题核实依据，也可为尚未报错但有具体风险的条目查证。has_issue 只记录可由现有证据指出的问题。没有项目术语依据时，名称差异本身不算错误。每批最多3个条目、每个条目最多2项请求。
items 仍须完整返回全部本批ID，包含当前判断。不要为了调用工具而查资料，不编造角色、技能ID、标签展开或项目规定。
会话规范仅解决其适用范围内的具体疑点；允许意译不等于可以改变条件、数值、否定或作用对象。术语推荐不等于每处都强制替换。
{name=value} 可能是合法的词形或默认值语法，变量数量差异也可能是并列修饰；未查到引擎定义时不能断言标签失效。
""".strip()

VERIFICATION_INSTRUCTION = """这是按需查证复核。只复核本次指定ID，保持原审校范围，逐项检查原判断及其他独立问题。
资料和原判断均可能不充分，不能把已有译文的重复出现当作正确答案。每条必须给出二元结论：有确定错误则不通过，没有确定错误则通过。没有规范支持的术语疑点不构成错误。
仅在取得具体证据且该证据确实解决原报错时才能撤回问题。新增或撤回问题时，返回 evidence_refs（使用本次返回的证据引用）及 verification_reason（简短中文说明证据如何解决疑点）；还存在任何独立错误时不得整条改为无错。
每条必须给 verification_reason。优先回到原译文判断：若依据来自当前句，逐字摘录 source_quote 和 target_quote，说明这两处如何解决疑点，可替代外部引用。原译文支持现有译法、没有具体剩余风险时判无错。
术语未收录绝不能冲掉可由原译文直接确认的错译、漏译、多译、数字或占位符错误。即使正式译名未知，整句与原文无关也必须判不通过并说明实际错译。issue 和 suggestion 只针对已确认错误。
保持完整修改建议，不能遗漏未修改的段落、Tag或变量。最后只返回 items JSON，不再发起查证请求。
逐项处理 questions 中的疑点。verification_reason 写清哪条资料或哪处原译文能证明什么。对于 required_terms，只有原文术语本身的项目术语记录可以证明正式译名。没有记录时可简述依据不足，同时照常检查句意；请勿提问、返回第三种状态或建议凭字面替换名称。
""".strip()


def verification_display(audit: dict, has_issue: bool) -> tuple[str, str]:
    label = '不通过' if has_issue else '通过'
    if audit.get('status') == 'project':
        return label, audit.get('evidence_gap') or ''
    if audit.get('status') == 'failed' or audit.get('unresolved'):
        return label, (audit.get('failure') or '复核执行失败。') + ' 已保留初审结论，可重新审校此条。'
    return label, '\n'.join(filter(None, [
        audit.get('evidence_gap'),
        '复核依据：' + audit['basis'] if audit.get('basis') else '',
        '判断：' + audit['reason'] if audit.get('reason') else '',
    ]))


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def _digest(value: Any) -> str:
    return hashlib.sha256(_json(value).encode('utf8')).hexdigest()


def _info(item: dict) -> list:
    value = item.get('info') or item.get('info_json') or []
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            value = []
    value = list(value) if isinstance(value, list) else []
    location=item.get('location') or item.get('location_json') or {}
    if isinstance(location,str):
        try:location=json.loads(location)
        except ValueError:location={}
    if isinstance(location,dict):
        for entry in location.get('evidence_info',[]):
            if isinstance(entry,dict) and entry not in value:value.append(entry)
    return value


def _document_key(item: dict) -> tuple:
    location=item.get('location') or item.get('location_json') or {}
    if isinstance(location,str):
        try:location=json.loads(location)
        except ValueError:location={}
    return (str(item.get('source_file') or ''), str(location.get('attachment_id') or '') if isinstance(location,dict) else '')


def attach_evidence_context(plan: dict, documents: dict) -> None:
    """Keep real auxiliary cells available even when a saved mapping omitted them."""
    allowed={'key','id','namespace','comment','context','speaker','character','scene','oldversion',
             '备注','上下文','说话人','角色','场景','旧版本','注释'}
    rows={}
    for attachment_id,document in documents.items():
        for block in document.blocks:
            metadata=block.metadata or {}
            label=str(metadata.get('header') or block.label or '').strip()
            if label.casefold().replace(' ','').replace('_','') not in allowed:
                continue
            scope=str(metadata.get('sheet') or ('table' if document.file_type in {'csv','tsv'} else ''))
            key=(attachment_id,scope,metadata.get('row'))
            rows.setdefault(key,[]).append({'category':label,'value':block.text})
    for target in plan.get('targets',[]):
        for unit in target.get('units',[]):
            metadata=unit.setdefault('metadata',{})
            key=(metadata.get('attachment_id'),str(metadata.get('scope') or ''),metadata.get('row'))
            if key in rows:
                metadata['evidence_info']=rows[key]


def _record(item: dict) -> dict:
    # No stored path or cross-session data is exposed.
    return {'source':str(item.get('source_text') or ''), 'target':str(item.get('target_text') or ''),
            'info':_info(item), 'file':str(item.get('source_file') or ''),
            'sheet':str(item.get('sheet_name') or ''), 'position':str(item.get('segment_id') or item.get('row_number') or item.get('item_order') or '')}


class EvidenceIndex:
    def __init__(self, items: list[dict], config: dict):
        self.items = items
        self.by_id = {str(item['id']):item for item in items}
        self.config = config
        self.terms = list(config.get('memoq_term_pairs') or [])
        for item in items:
            self.terms.extend(item.get('term_pairs') or [])

    def lookup(self, owner: dict, selector: dict) -> tuple[dict, dict]:
        kind = str(selector.get('kind') or '')
        query = str(selector.get('query') or '').strip()[:160]
        field = selector.get('field', 'all')
        if kind not in {'search','neighbors','terms','rules'} or field not in {'all','source','target','info'}:
            raise ValueError('无效的查证请求')
        if kind != 'neighbors' and not query:
            raise ValueError('查证关键词不能为空')
        same_file = [item for item in self.items if _document_key(item) == _document_key(owner)]
        if kind == 'neighbors':
            same_sheet = [item for item in same_file if item.get('sheet_name') == owner.get('sheet_name')]
            position = next((i for i,item in enumerate(same_sheet) if item['id']==owner['id']), -1)
            matches = same_sheet[max(0,position-2):position]+same_sheet[position+1:position+3] if position >= 0 else []
        elif kind == 'search':
            needle = query.casefold()
            keys = ['source','target','info'] if field=='all' else [field]
            matches = [item for item in same_file if any(needle in (str(_record(item)[key]) if key!='info' else _json(_info(item))).casefold() for key in keys)]
        elif kind == 'terms':
            needle=query.casefold()
            matches=[term for term in self.terms if needle in _json(term).casefold() or str(term.get('source') or '').casefold() in needle]
            matches=list({_json(term):term for term in matches}.values())
        else:
            needle=query.casefold()
            matches=[rule for rule in self.config.get('memory_snapshot',{}).get('rules',[]) if rule.get('active') and (needle in _json(rule).casefold())]
        canonical = [_record(item) for item in matches] if kind in {'neighbors','search'} else matches
        dependency = {'selector':{'kind':kind,'query':query,'field':field}, 'digest':_digest(canonical)}
        # Hash ALL matches (including omitted matches); membership changes invalidate cache.
        records = []
        chars = 0
        for index, record in enumerate(canonical[:8],1):
            ref='ev_'+_digest({'selector':dependency['selector'],'record':record})[:16]
            value={'ref':ref, **record}
            size=len(_json(value))
            if chars+size>10000:
                break
            chars+=size
            records.append(value)
        result={'kind':kind,'query':query,'total':len(canonical),'records':records,
                'note':'仅为同文件资料，关联和正确性仍需核实；未提供运行时标签定义。'}
        return result, dependency

    def cache_valid(self, item: dict, cached: dict) -> bool:
        audit=cached.get('_verification')
        if not audit:
            return True
        if audit.get('unresolved'):
            return False
        for dependency in audit.get('dependencies',[]):
            try:
                _, current=self.lookup(item,dependency['selector'])
                if current['digest']!=dependency['digest']:
                    return False
            except (KeyError,ValueError,TypeError):
                return False
        return True


def collect_requests(parsed: dict, package: list[dict]) -> dict[str,list[dict]]:
    allowed={str(item['id']) for item in package}
    requests=parsed.get('context_requests') or []
    if not isinstance(requests,list):
        return {}
    grouped: dict[str,list[dict]]={}
    for request in requests[:12]:
        if not isinstance(request,dict):
            continue
        id_=str(request.get('item_id') or '')
        if id_ not in allowed or not str(request.get('reason') or '').strip():
            continue
        if id_ not in grouped and len(grouped)>=3:
            continue
        group=grouped.setdefault(id_,[])
        if len(group)<2:
            group.append({'item_id':id_,'kind':str(request.get('kind') or ''),'field':str(request.get('field') or 'all'),
                          'query':str(request.get('query') or '')[:160],'reason':str(request['reason'])[:800],
                          'requires_project_term':request.get('requires_project_term') is True})
    return grouped


def suggestion_problem(item: dict, result: dict) -> str:
    """Reject concrete losses, without inventing a general placeholder grammar."""
    import re
    from collections import Counter
    if not result.get('has_issue'):
        return ''
    suggestion=str(result.get('suggestion') or '')
    target=str(item.get('target_text') or '')
    if not suggestion.strip():
        return '修改建议为空'
    original_tokens=Counter(re.findall(r'\{[^{}\r\n]+\}|</?[^<>\r\n]+>|\[/?(?:color|size|b|i|u|s)(?:=[^\]]*)?\]',target))
    new_tokens=Counter(re.findall(r'\{[^{}\r\n]+\}|</?[^<>\r\n]+>|\[/?(?:color|size|b|i|u|s)(?:=[^\]]*)?\]',suggestion))
    source_tokens=Counter(re.findall(r'\{[^{}\r\n]+\}|</?[^<>\r\n]+>|\[/?(?:color|size|b|i|u|s)(?:=[^\]]*)?\]',str(item.get('source_text') or '')))
    # Preserve tokens already shared by source+target. Repairs to differing tokens are allowed.
    if (original_tokens & source_tokens)-new_tokens:
        return '修改建议遗漏原译文共有的变量或Tag'
    if len(target)>180 and len(suggestion)<len(target)*0.7:
        return '修改建议明显短于整条译文，可能遗漏段落'
    return ''


async def verify_response(request, response, *, index: EvidenceIndex, send, config: dict, parse, validate, log=lambda message:None, timeout_seconds: float = 90, detached=False, stop_on_unknown_receipt=False):
    """Give each verification call its own provider timeout, including the one allowed retry."""
    from ..models import LLMRequest
    if not response.success:
        return response
    package=list(request.metadata.get('package') or [])
    parsed=parse(response.content)
    validate(parsed,package,config)
    requests=collect_requests(parsed,package)
    if not requests:
        return response
    original={str(item['id']):dict(item) for item in parsed['items']}
    selected=[item for item in package if item['id'] in requests]
    evidence, dependencies, term_refs={},{},{}
    for item in selected:
        id_=item['id'];evidence[id_]=[];dependencies[id_]=[];term_refs[id_]={}
        for selector in requests[id_]:
            needs_term = selector['requires_project_term'] or (selector['kind']=='terms' and
                any(word in selector['reason'] for word in ('项目既定译名','官方译名','官方名称','项目定名')))
            if needs_term:
                selector = {**selector,'kind':'terms'}
            try:
                records,dependency=index.lookup(item,selector)
                evidence[id_].append(records);dependencies[id_].append(dependency)
                if needs_term:
                    query = records['query']
                    term_refs[id_][query] = [r['ref'] for r in records['records']
                        if str(r.get('source') or '').strip().casefold()==query.casefold() and r.get('target')]
            except ValueError:
                evidence[id_].append({'error':'无效请求或没有可查询的资料'})
    remaining_ids = {item['id'] for item in selected}
    # An explicit pass plus a verified empty official-name lookup supplies no
    # new evidence to adjudicate. Keep dependencies so a later TB hit invalidates the pass.
    resolved_terms = (
        (config.get('memoq_term_base_ids') or config.get('term_base_id'))
        and not config.get('term_lookup_failed') and not config.get('term_language_unmapped')
    )
    if resolved_terms:
        for item in selected:
            id_ = item['id']
            source = item.get('source_text') or ''
            row = original[id_]
            if row.get('has_issue') is not False or any(row.get(key) for key in ('issue','issue_type','suggestion')):
                continue
            if all(q['kind'] == 'terms' and q['requires_project_term'] for q in requests[id_]) and all(
                records.get('total') == 0 and records.get('query') and records['query'] in source
                for records in evidence[id_]
            ):
                row['_verification'] = {
                    'status':'resolved', 'unresolved':False, 'dependencies':dependencies[id_],
                    'evidence_gap':'本次冻结的候选术语中未找到：' + '、'.join(term_refs[id_]),
                    'reason':'初审已通过。查询未提供新的项目译名依据。',
                    'questions':[q['reason'] for q in requests[id_]], 'evidence_refs':[],
                }
                remaining_ids.remove(id_)
    if remaining_ids:
        log(f'按需查证 {len(remaining_ids)} 条，每次复核限时 {timeout_seconds:g} 秒，最多重试一次。')
    capacity_failure = False
    failure = '复核超时。'
    receipt_unconfirmed = False
    for attempt in range(2):
        if not remaining_ids:
            break
        subset = [item for item in selected if item['id'] in remaining_ids]
        user={'items':[{'id':item['id'],**_record(item)} for item in subset],
              'initial_results':[original[item['id']] for item in subset],
              'questions':{i:requests[i] for i in remaining_ids},'evidence':{i:evidence[i] for i in remaining_ids},
              'required_terms':{i:term_refs[i] for i in remaining_ids}}
        body=_json(user)
        followup=LLMRequest(task_id=request.task_id+'_evidence',task_type=request.task_type,
            prompt=body,messages=[{'role':'system','content':request.messages[0]['content']+'\n\n'+VERIFICATION_INSTRUCTION},
                                      {'role':'user','content':body}],
            metadata={key:value for key,value in request.metadata.items() if key not in {'stream_phase_callback','package','batch_json','wire_ids'}})
        if attempt:
            followup.messages[-1]['content'] += '\n请按复核协议补全具体结论及对应证据，逐字引用原译文或使用有效的 evidence_refs。'
        followup.metadata['batch_json'] = body
        followup.metadata['wire_ids'] = [item['id'] for item in subset]
        started = asyncio.get_running_loop().time()
        try:
            checked = await asyncio.wait_for(send(followup), timeout=timeout_seconds)
            if not checked.success:
                capacity_failure |= checked.error_type not in {'truncated','incomplete','settled','invalid_json','response_validation'}
                failure = '复核超时。' if checked.error_type == 'timeout' else '模型复核请求失败。'
                if checked.error_type == 'unconfirmed' or (stop_on_unknown_receipt and checked.error_type == 'timeout'):
                    receipt_unconfirmed = True
                    failure = '复核回执未确认，未自动重发。'
                    break
                if checked.error_type == 'settled' or (detached and checked.error_type.startswith('http_')):
                    break
                continue
            updated = parse(checked.content)
            rows = updated.get('items') if isinstance(updated, dict) else None
            if not isinstance(rows, list):
                raise ValueError('复核回执缺少 items')
            by_id = {}
            for row in rows:
                if isinstance(row, dict) and str(row.get('id')) in remaining_ids:
                    id_ = str(row['id'])
                    by_id[id_] = None if id_ in by_id else row
            failure = '复核结果缺少有效说明或引用。'
            for item in selected:
                id_ = item['id']
                if id_ not in remaining_ids:
                    continue
                after = by_id.get(id_)
                if not after:
                    continue
                try:
                    validate({'items':[after]}, [item], config)
                except (ValueError, KeyError, TypeError):
                    continue
                refs = {r['ref'] for block in evidence[id_] for r in block.get('records', [])}
                used = after.get('evidence_refs') or []
                reason = str(after.get('verification_reason') or '').strip()
                src = str(after.get('source_quote') or '').strip()
                tgt = str(after.get('target_quote') or '').strip()
                quoted = bool(src and tgt and src in item['source_text'] and tgt in item['target_text'])
                missing_terms = [term for term, matches in term_refs[id_].items() if not matches]
                if not isinstance(used, list) or any(not isinstance(ref,str) or ref not in refs for ref in used):
                    continue
                if not reason or suggestion_problem(item, after):
                    continue
                changed = bool(original[id_].get('has_issue')) != bool(after.get('has_issue'))
                no_confirmed_issue = bool(missing_terms) and not changed and not after.get('has_issue')
                if not (used or quoted or no_confirmed_issue):
                    continue
                basis = []
                if quoted:
                    basis.append(f'当前原文「{src}」与译文「{tgt}」')
                for block in evidence[id_]:
                    for record in block.get('records', []):
                        if record['ref'] in used:
                            if block['kind'] == 'rules':
                                basis.append('会话规范：' + str(record.get('text') or record.get('id')))
                            else:
                                location = '项目术语' if block['kind']=='terms' else f"{record.get('sheet','')} 第{record.get('position','')}行"
                                basis.append(f"{location}：{record.get('source','')} → {record.get('target','')}")
                for key in ('project_question', 'decision_impact', 'independent_issue'):
                    after.pop(key, None)
                after['_verification'] = {'dependencies': dependencies[id_], 'unresolved': False,
                    'basis':'；'.join(basis),'evidence_gap': ('本次术语资料未找到对应译名：' + '、'.join(missing_terms)) if missing_terms else '',
                    'status': 'resolved',
                    'source_quote': src, 'target_quote': tgt,
                    'questions': [q['reason'] for q in requests[id_]], 'reason': reason, 'evidence_refs': used}
                original[id_] = after
                remaining_ids.remove(id_)
            if stop_on_unknown_receipt and checked.response_metadata.get('partial_reason') in {'unconfirmed','timeout'}:
                receipt_unconfirmed = True
                capacity_failure |= bool(remaining_ids)
                failure = '复核回执未确认，未自动重发。'
                break
            if not remaining_ids or checked.response_metadata.get('partial_reason') == 'settled':
                break
        except asyncio.TimeoutError:
            capacity_failure = True
            failure = '复核超时。'
            if detached or stop_on_unknown_receipt:
                receipt_unconfirmed = True
                failure = '复核回执未确认，未自动重发。'
                break
        except Exception as exc:
            failure = '复核请求或返回格式异常。'
            log('查证未完成：' + type(exc).__name__)
        finally:
            elapsed = asyncio.get_running_loop().time() - started
            log(f'复核第 {attempt+1} 次耗时 {elapsed:.1f} 秒，' + (failure if remaining_ids else '已完成。'))
    for id_ in remaining_ids:
        original[id_]['_verification'] = {'dependencies': dependencies[id_], 'unresolved': True,
            'status': 'failed', 'failure': failure, 'capacity_failure':capacity_failure, 'questions': [q['reason'] for q in requests[id_]]}
    if receipt_unconfirmed:
        response.response_metadata['receipt_unconfirmed'] = True
    response.content=_json({'items':[original[str(item['id'])] for item in parsed['items']]})
    return response
