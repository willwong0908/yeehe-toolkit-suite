import test from "node:test"
import assert from "node:assert/strict"
import {spawnSync} from "node:child_process"
import {mkdtempSync, rmSync, readFileSync} from "node:fs"
import {tmpdir} from "node:os"
import {join} from "node:path"
import {fileURLToPath} from "node:url"
import {
  createState, workbook, setMapping, selectResources, effectiveStyle, seedHistory, upgradeStyleState,
  editGuide, trial, applyFeedback, translate,
} from "./model.mjs"

const en="英语", pt="葡萄牙语（巴西）"
const src={column:"C",language:"简体中文"}
const bilingual = s=>setMapping(s,{source:src,targets:[{column:"D",language:en},{column:"E",language:pt}]})

test("guide starts with one editable prompt and skips optimization unless enabled",()=>{
  const fresh=createState()
  assert.equal(fresh.guide.autoOptimize,false)
  assert.equal(fresh.guide.text.split("\n").length,1)
  assert.equal(fresh.guide.lastOptimization,null)
  const unexpectedLookup=()=>assert.fail("an inactive or empty learning run must not query the confirmation library")
  trial(seedHistory(fresh),{lookupConfirmed:unexpectedLookup})
  trial(editGuide(fresh,{autoOptimize:true}),{lookupConfirmed:unexpectedLookup})
  const saved=editGuide(fresh,{text:"用自然、利落的英语。"})
  const demo=seedHistory(saved)
  const pass=translate(trial(demo))
  assert.equal(effectiveStyle(pass.guide),"用自然、利落的英语。")
  assert.equal(pass.guide.lastOptimization,null)
  assert.ok(pass.translationCache.length>demo.translationCache.length)
  assert.equal(workbook.overview.types.reduce((sum,t)=>sum+t.count,0),workbook.overview.total)
})

test("previous cache and confirmed edits update the prompt before translation, once",()=>{
  const base=editGuide(createState(),{autoOptimize:true})
  const empty=trial(base)
  assert.equal(empty.guide.lastOptimization.counts.added,0)
  assert.deepEqual(empty.guide.learned,[])
  const staged=seedHistory(empty)
  assert.deepEqual(staged.guide.learned,[])
  const wrong=trial(selectResources(staged,{tm:["tm-story"]}))
  assert.equal(wrong.guide.lastOptimization.counts.matched,0)
  const s=trial(staged)
  const diff=s.guide.lastOptimization
  assert.equal(diff.counts.supporting,2)
  assert.equal(diff.counts.nonStyle,1)
  assert.equal(diff.counts.unchanged,1)
  assert.equal(diff.counts.added,1)
  assert.equal(diff.styleBefore,base.guide.text)
  assert.match(diff.styleAfter,/英文按钮/)
  assert.doesNotMatch(effectiveStyle(s.guide),/Mistport|Open inventory|第.*行/)
  assert.equal(s.samples[0].target,"Claim festival rewards")
  assert.equal(translate(s).guide.lastOptimization.counts.added,0)
  assert.equal(createState().translationCache.length,0)
})

test("manual corrections take precedence and removed learned guidance stays removed",()=>{
  const s=trial(editGuide(seedHistory(createState()),{autoOptimize:true}))
  const edited=editGuide(s,{text:"英文按钮用 Title Case。"})
  const next=trial(edited)
  assert.equal(effectiveStyle(next.guide),"英文按钮用 Title Case。")
  assert.equal(next.samples[0].target,"Claim Festival Rewards")
  assert.equal(next.guide.learned.length,0)
  assert.equal(translate(editGuide(s,{autoOptimize:false})).guide.learned.length,1)
})

test("migrating drafts preserves authored preferences without treating boilerplate as learned style",()=>{
  const base=createState()
  const old={...base,guide:{text:"第 9 行示例",manualText:false,stats:{},shots:[]}}
  assert.equal(upgradeStyleState(old).guide.text,base.guide.text)
  const manual={...old,guide:{...old.guide,manualText:true,text:"保留我的译文语气"}}
  assert.equal(upgradeStyleState(manual).guide.text,"保留我的译文语气")
  const exported=translate(base)
  assert.equal(upgradeStyleState(old,exported.results).translationCache.length,7)
})

test("the bilingual report preserves existing cells, variables, tags and numbers",()=>{
  const s=translate(bilingual(createState()))
  assert.deepEqual([s.report.total,s.report.translated,s.report.preserved,s.report.attention],[16,15,1,2])
  for(const r of s.results.filter(r=>r.source.includes("{count}")))
    for(const token of ["{count}","<b>","</b>"])assert.ok(r.target.includes(token))
  assert.ok(s.results.filter(r=>r.source.includes("20%")).every(r=>r.target.includes("20%")))
})

test("trial, conversational revision, report references and preserved results remain consistent",()=>{
  const baseline=trial(createState())
  assert.equal(baseline.samples.length,3)
  assert.deepEqual(baseline.results,[])
  const revised=applyFeedback(baseline,"按钮短一点，对白更口语。")
  assert.equal(revised.samples.filter(r=>r.changed).length,2)
  for(const row of revised.samples) assert.equal(row.previousTarget,baseline.samples.find(x=>x.row===row.row).target)
  const full=translate(revised)
  for(const row of revised.samples) assert.equal(row.target,full.results.find(r=>r.row===row.row).target)
  assert.equal(full.report.preserved,1)
  assert.equal(full.report.translated,7)
  assert.equal(full.report.attention,1)
  assert.equal(full.results.find(r=>r.row===2).target,"Mistport Lantern Festival")
  assert.match(full.results.find(r=>r.row===8).note,/实体印章/)
  assert.ok(full.results.find(r=>r.row===5).refs.some(x=>x.includes("术语库")))
  assert.deepEqual(full.results,full.report.rows)
  const unknown=applyFeedback(full,"使用莎士比亚十四行诗韵律")
  assert.match(unknown.feedbackReply,/待接入翻译引擎/)
})

test("mapping and selection protect source, duplicates and existing translations",()=>{
  const base=createState()
  assert.throws(()=>setMapping(base,{source:src,targets:[]}))
  assert.throws(()=>setMapping(base,{source:src,targets:[{column:"D",language:en},{column:"D",language:pt}]}))
  assert.throws(()=>setMapping(base,{source:src,targets:[{column:"C",language:pt}]}))
  assert.throws(()=>selectResources(base,{tm:["invalid"]}))
  const swapped=setMapping(base,{source:src,targets:[{column:"D",language:"pt-BR"}]})
  const old=translate(swapped).results.find(r=>r.row===2)
  assert.equal(old.target,"Mistport Lantern Festival")
  assert.match(old.note,/确认目标列/)
  const noTm=trial(selectResources(editGuide(seedHistory(base),{autoOptimize:true}),{tm:[],tb:[]}))
  assert.equal(noTm.guide.lastOptimization.counts.matched,0)
  assert.deepEqual(noTm.guide.learned,[])
})

const pyPath=fileURLToPath(new URL("./workbook.py",import.meta.url))
const run=(args,body)=>spawnSync(process.env.PYTHON||"python",[pyPath,...args],{
  encoding:"utf8",input:body?JSON.stringify(body):undefined,env:{...process.env,PYTHONUTF8:"1"},
})
test("a generated Excel can be inspected, filled, reopened and left intact on failed export",()=>{
  const dir=mkdtempSync(join(tmpdir(),"yh-translation-test-"))
  const copy=join(dir,"模拟输入.xlsx"),again=join(dir,"再次生成.xlsx"),out=join(dir,"译文.xlsx")
  try {
    const sample=run(["sample","--output",copy],{workbook})
    assert.equal(sample.status,0,sample.stderr)
    const repeat=run(["sample","--output",again],{workbook})
    assert.equal(repeat.status,0,repeat.stderr)
    assert.deepEqual(readFileSync(again),readFileSync(copy))
    const readSample=run(["inspect","--input",copy])
    assert.equal(readSample.status,0,readSample.stderr)
    const input=JSON.parse(readSample.stdout)
    assert.equal(input.sheet,workbook.sheet)
    assert.deepEqual(input.headers,workbook.columns.map(x=>x.label))
    assert.deepEqual(input.rows,workbook.rows.map(x=>Object.values(x.cells)))
    const model=translate(applyFeedback(trial(bilingual(createState())),"对白更口语"))
    const exp=run(["export","--output",out],{workbook,results:model.results})
    assert.equal(exp.status,0,exp.stderr)
    const readResult=run(["inspect","--input",out])
    assert.equal(readResult.status,0,readResult.stderr)
    const written=JSON.parse(readResult.stdout)
    const expected=input.rows.map(r=>[...r])
    for(const r of model.results) expected[r.row-2][r.column==="D"?3:4]=r.target
    assert.deepEqual(written.rows,expected)
    const previous=readFileSync(out)
    const invalid=run(["export","--output",out],{workbook,results:[{row:2,column:"C",target:"覆盖",status:"translated"}]})
    assert.notEqual(invalid.status,0)
    assert.deepEqual(readFileSync(out),previous)
    assert.deepEqual(readFileSync(copy),readFileSync(again))
  } finally { rmSync(dir,{recursive:true,force:true}) }
})
