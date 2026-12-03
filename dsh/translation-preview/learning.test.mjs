import test from "node:test"
import assert from "node:assert/strict"
import {
  DEFAULT_STYLE_PROMPT, allowsLearnedRule, cacheTranslations, demoConfirmedEntries,
  demoPreviousTranslations, learnBeforeTranslation,
} from "./guide-rules.mjs"

function fresh() {
  return {guide:{text:DEFAULT_STYLE_PROMPT,autoOptimize:true,learned:[],dismissedLearningIds:[]},
    mapping:{source:{language:"简体中文"}},selection:{tm:["tm-event"]}}
}
const cached=()=>cacheTranslations(fresh(),demoPreviousTranslations(),{runId:"previous-sample"})
const tryLearn=(s,entries=demoConfirmedEntries())=>learnBeforeTranslation(s,entries)

test("seed only on request; disabled optimization has no side effects",()=>{
  const s=fresh();s.guide.autoOptimize=false
  assert.equal(tryLearn(s),s)
  const baseline=tryLearn(fresh())
  assert.equal(baseline.guide.lastOptimization.counts.cached,0)
  assert.deepEqual(baseline.guide.learned,[])
  assert.equal(baseline.translationCache,undefined)
})

test("two independent confirmed changes produce one scoped rule and a read-only audit trail",()=>{
  const s=cached(), after=tryLearn(s)
  assert.equal(s.guide.learned.length,0)
  assert.equal(after.guide.text,s.guide.text)
  const {counts,evidence,added}=after.guide.lastOptimization
  assert.deepEqual([counts.cached,counts.matched,counts.supporting,counts.unchanged,counts.nonStyle,counts.added],[4,4,2,1,1,1])
  assert.equal(evidence[0].before,"Open Inventory")
  assert.equal(evidence[0].after,"Open inventory")
  assert.deepEqual(added,after.guide.learned.map(x=>x.id))
  assert.equal(after.guide.learned[0].kind,"界面按钮")
  assert.equal(after.guide.learned[0].language,"英语")
  assert.equal(after.guide.learned[0].evidence.length,2)
  const again=tryLearn(after)
  assert.equal(again.guide.lastOptimization.counts.added,0)
  assert.equal(again.guide.lastOptimization.counts.alreadyProcessed,4)
  assert.deepEqual(again.guide.learned,after.guide.learned)
})

test("unconfirmed records and other libraries or languages can be revisited after confirmation",()=>{
  const entries=demoConfirmedEntries().map((r,i)=>i===0?{...r,confirmed:false}:i===1?{...r,library:"unused"}:{...r,language:"葡萄牙语（巴西）"})
  const first=tryLearn(cached(),entries)
  assert.equal(first.guide.lastOptimization.counts.unmatched,4)
  assert.equal(first.comparedTranslationPairs.length,0)
  assert.equal(tryLearn(first).guide.learned.length,1)
})

test("matching rejects ambiguous rows and changed or missing context",()=>{
  const historical=demoPreviousTranslations(), confirmed=demoConfirmedEntries()
  const s=cacheTranslations(fresh(),[...historical,historical[0]])
  const entries=[...confirmed.map((r,i)=>i===1?{...r,context:"不同用途"}:i===2?{...r,context:""}:r),confirmed[3]]
  const a=tryLearn(s,entries)
  assert.equal(a.guide.lastOptimization.counts.ambiguous,4)
  assert.equal(a.guide.lastOptimization.counts.matched,0)
  const duplicateKinds=cacheTranslations(fresh(),[historical[0],{...historical[0],kind:"标语"}])
  assert.equal(tryLearn(duplicateKinds,[confirmed[0]]).guide.lastOptimization.counts.ambiguous,2)
})

test("preserved cells never become assistant history and retranslation keeps the first actual wording",()=>{
  const rows=demoPreviousTranslations()
  const s=cacheTranslations(fresh(),[{...rows[0],status:"preserved"},rows[1]],{runId:"1"})
  assert.equal(s.translationCache.length,1)
  const again=cacheTranslations(s,[{...rows[1],target:"Collect bonuses"}],{runId:"2"})
  assert.equal(again.translationCache.length,1)
  assert.equal(again.translationCache[0].target,"Claim Daily Rewards")
  assert.equal(again.translationCache[0].runId,"1")
  assert.deepEqual(again.translationCache[0].versions.map(v=>v.target),["Claim Daily Rewards","Collect bonuses"])
  assert.equal(cacheTranslations(again,[{...rows[1],target:"Collect bonuses"}],{runId:"2"}),again)
})

test("one-off wording, entity, tag, number and single-command corrections are not project style",()=>{
  const before=["Open Mistport","Open <b>Inventory</b>","Open 2 Rewards","Open Inventory","Open Settings","Open Settings"]
  const after=["Open mistport","Open <i>Inventory</i>","Open 3 Rewards","Open inventory","Open settings","View settings"]
  const outputs=before.map((target,i)=>({...demoPreviousTranslations()[0],source:"测试行"+i,target}))
  const confirmations=outputs.map((r,i)=>({...r,library:"tm-event",confirmed:true,target:after[i]}))
  const a=tryLearn(cacheTranslations(fresh(),outputs),confirmations)
  assert.equal(a.guide.lastOptimization.counts.added,0)
  assert.equal(a.guide.lastOptimization.counts.nonStyle,4)
  assert.equal(a.guide.lastOptimization.counts.insufficient,2)
  const s=cached(), first=tryLearn(s,[demoConfirmedEntries()[0]])
  assert.equal(first.guide.lastOptimization.counts.insufficient,1)
  assert.equal(tryLearn(first).guide.lastOptimization.counts.added,1)
})

test("confirmation must postdate the assistant version and refer to an unambiguous export",()=>{
  const history=demoPreviousTranslations(), [row]=demoConfirmedEntries()
  const s=cacheTranslations(fresh(),[history[0]])
  const early=tryLearn(s,[{...row,confirmedAt:"2026-11-19T06:00:00Z"}])
  assert.match(early.guide.lastOptimization.evidence[0].reason,/早于/)
  const wrong=tryLearn(s,[{...row,sourceRunId:"another-project-export"}])
  assert.equal(wrong.guide.lastOptimization.counts.ambiguous,1)
  const withLater=cacheTranslations(s,[{...history[0],target:"Open inventory"}],{
    runId:"later",translatedAt:"2026-11-21T03:00:00Z"})
  const ambiguous=tryLearn(withLater,[{...row,sourceRunId:""}])
  assert.match(ambiguous.guide.lastOptimization.evidence[0].reason,/多版/)
  const exact=tryLearn(withLater,[{...row,sourceRunId:"later"}])
  assert.equal(exact.guide.lastOptimization.counts.unchanged,1)
  assert.equal(exact.guide.lastOptimization.evidence[0].before,"Open inventory")
  assert.equal(exact.guide.lastOptimization.evidence[0].runId,"later")
  const earlierConfirmation=tryLearn(withLater,[{...row,sourceRunId:"",confirmedAt:"2026-11-20T08:00:00Z"}])
  assert.equal(earlierConfirmation.guide.lastOptimization.evidence[0].runId,"previous-sample")
})
test("manual preferences, duplicated guidance and dismissed proposals override automatic learning",()=>{
  const s=cached(), learned=tryLearn(s).guide.learned[0]
  for (const text of ["英文按钮采用 Title Case。","使用标题式大小写。","英文按钮用 PascalCase。"]) {
    const blocked=tryLearn({...s,guide:{...s.guide,text}})
    assert.equal(blocked.guide.lastOptimization.counts.conflict,2)
    assert.equal(blocked.guide.learned.length,0)
    assert.equal(allowsLearnedRule(blocked.guide,learned),false)
  }
  assert.equal(tryLearn({...s,guide:{...s.guide,text:"按钮不要使用 Title Case。"}}).guide.learned.length,1)
  assert.equal(tryLearn({...s,guide:{...s.guide,text:"活动标题用 Title Case，变量名使用 PascalCase。"}}).guide.learned.length,1)
  const exists=tryLearn({...s,guide:{...s.guide,text:"按钮使用句首大写。"}})
  assert.equal(exists.guide.learned.length,0)
  const removed=tryLearn({...s,guide:{...s.guide,dismissedLearningIds:[learned.id]}})
  assert.equal(removed.guide.lastOptimization.counts.dismissed,2)
  assert.equal(removed.guide.learned.length,0)
  assert.equal(allowsLearnedRule(removed.guide,learned),false)
})
