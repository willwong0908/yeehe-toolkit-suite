import test from 'node:test'
import assert from 'node:assert/strict'
import {rememberExport,findStyleChanges} from './live-style.mjs'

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
