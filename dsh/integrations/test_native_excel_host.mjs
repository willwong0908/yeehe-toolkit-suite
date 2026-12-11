// Offline integration contract for the official DSH host. The caller supplies
// a disposable workspace containing A.xlsx/B.xlsx and a separate DSH profile.
import assert from 'node:assert/strict'
import {randomUUID} from 'node:crypto'
import {readFile,stat} from 'node:fs/promises'
import {join} from 'node:path'

export async function verifyNativeExcel(ctx,workspace,bindProject,onCall=()=>{}){
  const model=ctx.agentDefaultModel.currentSelection()
  const signal=new AbortController().signal
  const sets=[]
  async function conversation(module){
    const id=randomUUID()
    const {agent}=await ctx.agents.create({sessionId:id,meta:{cwd:workspace},agentOptions:model})
    if(module)await bindProject(id,module)
    let toolSet=await ctx.tools.resolve({agent,selection:model,signal})
    sets.push(toolSet)
    const names=ctx.tools.schemas(agent,toolSet).map(i=>i.name).filter(n=>n.startsWith('yeehe_')).sort()
    const scopedTools=names.filter(name=>['yeehe_diff','yeehe_search','yeehe_memoq','yeehe_feishu'].includes(name))
    assert.deepEqual(scopedTools,module?['yeehe_'+module]:[])
    assert.equal(names.includes('yeehe_read_table'),module==='diff')
    if(!module){
      assert.deepEqual(names,[],'a fresh general chat starts with native tools')
      for(const name of ['yeehe-diff','yeehe-search']){
        const {results}=await ctx.tools.execute({agent,toolSet,signal,calls:[{
          type:'tool-call',id:randomUUID(),name:'skill',arguments:JSON.stringify({name}),
        }]})
        assert.ok(!(results[0].result||results[0]).isError)
      }
      toolSet=await ctx.tools.resolve({agent,selection:model,signal})
      sets.push(toolSet)
    }
    async function call(module,op,args,failure){
      onCall(module,op)
      const {results}=await ctx.tools.execute({agent,toolSet,signal,calls:[{
        type:'tool-call',id:randomUUID(),name:'yeehe_'+module,arguments:JSON.stringify({op,args}),
      }]})
      const result=results[0].result||results[0]
      if(failure){assert.match(JSON.stringify(result),failure);return}
      if(result.output)return result.output
      return JSON.parse(result.content[0].text)
    }
    return {id,agent,call}
  }
  try{
    const first=await conversation(),second=await conversation()
    const scoped=await conversation('diff')
    const compare={left:'A.xlsx',right:'B.xlsx',mode:'field_match',reference:'键',fields:['文本'],unmatched:true}
    await first.call('diff','compare',{...compare,workspace:'..'},/不支持的参数/)
    await first.call('diff','headers',{left:'../outside.xlsx',right:'B.xlsx'},/当前项目文件夹/)
    const diff=await first.call('diff','compare',compare)
    const page=await first.call('diff','page',{resultId:diff.resultId,query:'冰盾',limit:1})
    assert.equal(page.records[0].value_b,'冰盾')
    assert.equal(page.matched_count,1)
    const exported=await first.call('diff','export',{resultId:diff.resultId,query:'冰盾'})
    assert.ok((await stat(join(workspace,exported.outputFile))).size>0)
    const hits=await first.call('search','search',{folder:'.',query:'冰盾',limit:1})
    assert.deepEqual(hits.items.map(r=>[r.path,r.cell]),[['B.xlsx','B2']])
    const merged=await first.call('search','merge',{folder:'.',headers:['键','文本'],keepFormat:true})
    assert.equal(merged.rowCount,4)
    assert.ok((await stat(join(workspace,merged.outputFile))).size>0)
    assert.equal((await first.call('search','status',{})).outputFile,merged.outputFile)
    assert.deepEqual(await second.call('search','status',{}),{})
    for(const reader of [second,scoped]){
      await reader.call('diff','page',{resultId:diff.resultId},/请先|当前会话|本项目|结果不存在/)
    }
    first.agent.session.append('sandbox/mode',{mode:'read-only'})
    await first.call('search','merge',{folder:'.',headers:['键']},/只读/)
    await first.call('diff','export',{resultId:diff.resultId},/只读/)
    const stillReadable=await first.call('diff','page',{resultId:diff.resultId,query:'冰盾'})
    assert.equal(stillReadable.matched_count,1)
    first.agent.session.append('sandbox/mode',{mode:'workspace-write'})
    const before=await readFile(join(workspace,'B.xlsx'))
    let selection='取消',asks=0
    const off=ctx.on('user-questions/request',async question=>{
      asks++
      assert.ok(question.questions[0].question.includes('B'))
      return {answers:[{id:'approve',selected:[selection]}]}
    },{prepend:true})
    try {
      const mark={resultId:diff.resultId,side:'B',color:'#ffaa00',query:'冰盾'}
      assert.equal((await first.call('diff','highlight',mark)).status,'cancelled')
      assert.ok(before.equals(await readFile(join(workspace,'B.xlsx'))))
      selection='确认执行'
      assert.equal((await first.call('diff','highlight',mark)).changed,1)
      assert.equal(asks,2)
    } finally {off()}
    assert.equal(ctx.yeeheWorkbench.getProject(first.id),null)
    assert.equal(ctx.yeeheWorkbench.getProject(second.id),null)
    return {diff:exported.outputFile,merge:merged.outputFile,searchCell:hits.items[0].cell}
  } finally {for(const set of sets)set.dispose()}
}
