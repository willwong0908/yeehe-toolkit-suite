import test from 'node:test'
import assert from 'node:assert/strict'
import {sampleDrafts,SAMPLE_LIMIT,CHAR_LIMIT} from './style-jobs.mjs'
import {rememberExport,findStyleChanges,exportedWordDrafts,unambiguousDrafts} from './live-style.mjs'

test('read confirmed changes only for cells written by the agent and the same selected library',async()=>{
  const library={id:'memory',name:'PT'},direction=['zho-CN','eng']
  const row=(source,excelRow)=>({evidence:{source,tm:[{...library,hits:[]}]},direction,errors:[],translation:'Before',
    sheet:'UI',excelRow,sourceCol:1,targetCol:2,coordinate:'B'+excelRow})
  const history=rememberExport([], [row('按钮一',2),row('按钮二',3)],['UI!B3'],'input.xlsx')
  assert.equal(history.length,1)
  const lookup=async({texts})=>({errors:[],rows:texts.map(source=>({source,tm:[{...library,library:'PT',hits:[{entry:17,exact:true,target:'After'}]}]}))})
  const found=await findStyleChanges(history,[library],0,lookup)
  assert.deepEqual(found.evidence.map(r=>[r.before,r.after]),[['Before','After']])
  history[0].before[0].hits=[[17,'After']]
  assert.equal((await findStyleChanges(history,[library],0,lookup)).evidence.length,0)
  assert.equal((await findStyleChanges(history,[{id:'different'}],0,lookup)).evidence.length,0)
})

test('sample Word drafts using saved TM evidence, real OOXML identities and the common bounds',()=>{
  const direction=['zho-CN','eng'],ref={name:'fixture.docx',attachmentId:'local'}
  const reference={direction,tmIds:['tm'],errors:[],evidence:{tm:[{hits:[]}]}}
  const row=(id,source,translation=source+' en')=>({segmentId:'word/document.xml#'+id,source,translation,reference})
  const records=[row(1,'任意原文','one'),row(2,'任意原文','two'),row(3,'跳过','跳过'),
    {...row(4,'没有依据'),reference:{...reference,errors:['offline']}},
    ...Array.from({length:70},(_,i)=>row(i+5,'示例原文'+i,'some translated content '.repeat(5)+i))]
  const drafts=[...exportedWordDrafts(records,ref)]
  assert.ok(drafts.every(r=>r.segmentId&&r.sheet==='word/document.xml'&&r.before[0].id==='tm'))
  assert.notEqual(drafts[0].cell,drafts[1].cell)
  assert.deepEqual(unambiguousDrafts(drafts.slice(0,2),records,()=>assert.fail('unexpected lookup')),[])
  assert.equal(drafts.some(r=>r.source==='没有依据'||r.source==='跳过'),false)
  const samples=sampleDrafts(drafts)
  assert.ok(samples.length>0&&samples.length<=SAMPLE_LIMIT)
  assert.ok(samples.reduce((n,r)=>n+r.source.length+r.target.length,0)<=CHAR_LIMIT)
})
