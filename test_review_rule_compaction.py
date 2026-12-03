from term_extractor_app.ai_review import rule_compaction as compact
from term_extractor_app.ai_review.learning_service import _prompt_chars


def test_watermarks_count_examples_and_allow_headroom_by_either_dimension():
    assert not compact.due((47,7999),None)
    assert compact.due((48,100),None)
    assert compact.due((2,8000),None)
    assert not compact.due((48,8000),(47,7970))
    assert not compact.due((63,8500),(48,7970))
    assert compact.due((64,7970),(48,7970))
    assert compact.due((48,10470),(48,7970))
    assert compact.due((48,5500),(32,5500))
    assert compact.due((32,8000),(32,5500))
    long_example={'id':'one','text':'短正文','active':True,
                  'few_shot':{'source_text':'很长的案例'*1700,'target_text':'long example'}}
    assert compact.due((1,_prompt_chars([long_example])),None)


def test_compression_protects_manual_scope_and_rejected_groups():
    rules=[dict(id='en',text='英语奖励按钮用 Claim',scope='仅奖励页',target_language='英语',active=True),
           dict(id='jp',text='日语奖励按钮用 Claim',scope='仅奖励页',target_language='日语',active=True),
           dict(id='locked',text='购买按钮用 Buy',manual_edited=True,active=True),
           dict(id='example',text='保留指定示例',manual_example=True,active=True),
           dict(id='candidate',text='英语奖励按钮用 Claim',target_language='英语',active=False)]
    def ask(policy, payload):
        if policy==compact.CHECK:
            assert len(payload['changes'])==1
            return {'approved':[]}
        assert {r['id'] for r in payload['rules']}=={'en','jp','candidate'}
        return {'groups':[{'ids':['en','locked'],'text':'所有按钮用 Claim'},
                          {'ids':['en','jp'],'text':'用 Claim'},
                          {'ids':['en','candidate'],'text':'用 Claim'},
                          {'ids':['en'],'text':'用 Claim'}]}
    assert compact.compact(rules,_prompt_chars,ask)==rules


def test_retrieval_uses_inactive_project_rules_and_does_not_mutate_them():
    rules=[dict(id=str(i),text='金币'+str(i),active=True,weight=10) for i in range(40)]
    rules.append(dict(id='old',text='赛季结算页领奖按钮接受 Collect',active=False,weight=0))
    selected=compact.relevant_rules(rules,['按钮领取奖励能写 Collect 吗？'])
    assert len(selected)==12 and selected[0]['id']=='old' and not rules[-1]['active']


def test_one_long_rule_can_drop_below_lower_line_with_a_grounded_excerpt():
    example={'source_text':'等待。'*2000+'请领取奖励','target_text':'Wait. '*1000+'Claim your reward'}
    rule={'id':'long','active':True,'text':'领奖提示保留祈使句。','few_shot':example}
    def run(source,target):
        def ask(policy,data):
            if policy==compact.CHECK:
                return {'approved':['long']}
            return {'groups':[{'ids':['long'],'text':rule['text'],'few_shot':{'source_text':source,'target_text':target}}]}
        return compact.compact([rule],_prompt_chars,ask)
    assert _prompt_chars([rule])>=compact.HIGH_CHARS
    reduced=run('请领取奖励','Claim your reward')
    assert _prompt_chars(reduced)<compact.LOW_CHARS
    assert reduced[0]['few_shot']=={'source_text':'请领取奖励','target_text':'Claim your reward'}
    assert run('请领取奖励','Collect the bonus')==[rule]
