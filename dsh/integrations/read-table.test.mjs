import assert from 'node:assert/strict'
import {copyFile,mkdir,mkdtemp,rm,writeFile} from 'node:fs/promises'
import {registerHooks} from 'node:module'
import {tmpdir} from 'node:os'
import {join} from 'node:path'
import test from 'node:test'
import {skillToolActivation} from '../workbench/skill-tools.mjs'

const hook=registerHooks({resolve(specifier,context,next){
  const stubs={'@deepseek-ai/dsh-tools':'export const defineTool=t=>t','@deepseek-ai/dsh-skill':'export const BUNDLED_SKILL_RANK=1'}
  return Object.hasOwn(stubs,specifier)?{url:'data:text/javascript,'+stubs[specifier],shortCircuit:true}:next(specifier,context)
}})
let apply
try{({apply}=await import('./index.mjs'))}finally{hook.deregister()}

test('read a current chat attachment by ID or original path, preserving workspace boundaries and pagination',async t=>{
  const root=await mkdtemp(join(tmpdir(),'yeehe-read-table-'))
  t.after(()=>rm(root,{recursive:true,force:true}))
  const cwd=join(root,'project'),path=join(root,'cached-file')
  await mkdir(cwd)
  await writeFile(path,Array.from({length:105},(_,i)=>'row-'+i+'\tvalue').join('\n'))
  const attachment={id:'first',name:'source.tsv',path}
  const bySession=new Map([['project',[attachment]]])
  let read, tableTool, diff
  apply({effect(){},provide(){},inject(){},skills:{registerProvider(){}},systemPrompt:{section(){}},
    tools:{register(tool){if(tool.name==='yeehe_read_table'){read=tool.execute;tableTool=tool} if(tool.name==='yeehe_diff')diff=tool.execute}},
    get:()=>({tableAttachments:id=>bySession.get(id)||[]})})
  const run=(args,id='project')=>read(args,{agent:{session:{id,header:{cwd}}}})
  const first=await run({fileId:'first',limit:150})
  assert.equal(first.fileId,'first')
  assert.equal(first.name,'source.tsv')
  assert.equal(first.tables[0].rows.length,100)
  assert.equal(first.tables[0].nextOffset,100)
  assert.deepEqual((await run({file:path,offset:100})).tables[0].rows.at(-1),{row:105,values:['row-104','value']})
  assert.equal((await run({})).tables[0].rows[0].row,1)
  assert.throws(()=>run({fileId:'first'},'other'),/没有可读取/)
  await assert.rejects(run({file:path},'other'),/当前项目文件夹/)
  const local=join(cwd,'local.tsv')
  await writeFile(local,'workspace\tvalue')
  bySession.set('local',[{id:'local-ref',name:'local.tsv',path:local,workspaceFile:true}])
  assert.deepEqual((await run({fileId:'local-ref',view:'preview'},'local')).tables[0].rows[0],{row:1,values:['workspace','value']})
  assert.equal((await run({file:'local.tsv',view:'preview'},'local')).file,'local.tsv')
  await writeFile(join(cwd,'dialogue.csv'),'Ava | Ready\nKai | Wait\n')
  await writeFile(join(cwd,'dialogue.psv'),'ID|Source\n1|Ready\n')
  const preview=async file=>(await run({file,view:'preview'},'local')).tables[0].rows.map(row=>row.values)
  assert.deepEqual(await preview('dialogue.csv'),[['Ava | Ready'],['Kai | Wait']])
  assert.deepEqual(await preview('dialogue.psv'),[['ID','Source'],['1','Ready']])

  bySession.get('project').push({...attachment,id:'second'})
  const choice=await run({fileId:'source.tsv'})
  assert.deepEqual(choice,{state:'select_file',files:[{fileId:'first',name:'source.tsv'},{fileId:'second',name:'source.tsv'}]})
  await writeFile(join(cwd,'long.tsv'),'标题\t'+'字'.repeat(400))
  const legacy=await run({file:'long.tsv'},'local')
  assert.equal(legacy.tables[0].rows[0].values[1],'字'.repeat(400))
  const clipped=await run({file:'long.tsv',view:'preview'},'local')
  assert.equal(clipped.tables[0].rows[0].values[1].length,256)
  assert.equal(clipped.tables[0].nextCellOffset,256)
  const raw=await run({file:'long.tsv',view:'rows'},'local')
  assert.equal(raw.tables[0].rows[0].values[1],'字'.repeat(400))
  assert.match(tableTool.description,/列游标/)
  assert.match(tableTool.parameters.offset.description,/从 0/)
  await copyFile(new URL('../../tests/fixtures/legacy_review.xls',import.meta.url),join(cwd,'legacy.xls'))
  const xls=await run({file:'legacy.xls',limit:1},'local')
  assert.match(xls.xlsNotice,/原始 \.xls/)
  assert.throws(()=>diff({op:'compare',left:'a.xlsx',right:'b.xlsx'},{agent:{session:{id:'local',header:{cwd}}}}),/放进 args/)
})

test('ordinary chats start with native file tools and load business Excel operations from the matching skill', async()=>{
  const listeners={},bindings={}
  const ctx={
    effect(){},provide(){},inject(){},on(name,callback){listeners[name]=callback},
    tools:{register(tool,options){bindings[tool.name]=options.when}},
    get:()=>({}),skills:{registerProvider(){}},systemPrompt:{section(){}},
    yeeheWorkbench:{getProject:id=>id==='review'?{module:'review'}:null},
  }
  ctx.yeeheWorkbench.skillTools=skillToolActivation(ctx)
  apply(ctx)
  const scope=id=>({agent:{session:{id,header:{cwd:tmpdir()}}}})
  const general=scope('chat'),review=scope('review')
  for(const name of ['yeehe_read_table','yeehe_diff','yeehe_search','yeehe_feishu']){
    assert.equal(await bindings[name](general),false,name)
  }
  assert.equal(await bindings.yeehe_read_table(review),true)
  listeners['tools/result']({...general,name:'skill',arguments:{name:'yeehe-diff'}},{isError:false})
  assert.equal(await bindings.yeehe_diff(general),true)
  assert.equal(await bindings.yeehe_search(general),false)
  assert.equal(await bindings.yeehe_diff(review),false)
})
