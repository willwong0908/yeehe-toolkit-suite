import assert from 'node:assert/strict'
import { mkdtemp, mkdir, rm, writeFile, access, readdir } from 'node:fs/promises'
import { registerHooks } from 'node:module'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import {DatabaseSync} from 'node:sqlite'
import test from 'node:test'
import {skillToolActivation} from '../workbench/skill-tools.mjs'

// Substitute only the desktop SDK exports. Registered tools still use the real Python worker.
const stubs = {
  '@deepseek-ai/dsh-tools': 'export const defineTool = value => value',
  '@deepseek-ai/dsh-credentials': 'export const credentialRef = value => value',
  '@deepseek-ai/dsh-skill': 'export const BUNDLED_SKILL_RANK = 1',
}
const hook = registerHooks({resolve(specifier, context, next) {
  return Object.hasOwn(stubs, specifier)
    ? {url:'data:text/javascript,' + encodeURIComponent(stubs[specifier]), shortCircuit:true}
    : next(specifier, context)
}})
const {apply} = await import('./index.mjs')
const {legacyRoute} = await import('../workbench/legacy-route.mjs')
hook.deregister()

test('detached workers inherit the resolved cap and the selected provider wire field', async()=>{
  const profile={baseURL:'https://fixture.invalid/v1',api:'openai-completions',apiKeyEnv:'LOCAL_ONLY',maxTokens:12000,
    models:[{id:'fixture',maxTokens:4096,compat:{maxTokensField:'max_tokens'}}]}
  const ctx={llm:{listConfigurableProviders:()=>[{provider:'local',settingsNs:'fixture',settingsPath:[]}]},
    settings:{describe:()=>[{ns:'fixture',value:profile}]},credentials:{resolve:async()=>({value:'fixture'})}}
  const route={provider:'local',model:'fixture'}
  const inherited=await legacyRoute(ctx,route)
  assert.equal(inherited.maxTokens,4096)
  assert.equal(inherited.maxTokensField,'max_tokens')
  assert.equal((await legacyRoute(ctx,{...route,maxTokens:2048})).maxTokens,2048)
})

test('registered tools use the project directory, accept scope revisions and export only after confirmation', async t => {
  const fixturePath = await mkdtemp(join(tmpdir(), 'yeehe-preprocess-test-'))
  const fixture = {path: fixturePath, remove: () => rm(fixturePath, {recursive: true, force: true})}
  const root = fixture.path
  t.after(() => fixture.remove())
  const cwd = join(root, 'project')
  await mkdir(cwd)
  await writeFile(join(cwd, 'texts.csv'), 'ID,原文\n1,星之门\n2,星之门\n')
  const oldLocal = process.env.LOCALAPPDATA
  process.env.LOCALAPPDATA = join(root, 'data')
  t.after(() => { if (oldLocal === undefined) delete process.env.LOCALAPPDATA; else process.env.LOCALAPPDATA = oldLocal })
  const registered = new Map(), visibility=new Map(), questions = [], progress=[]
  let accept = false, sessionEvent, cleanup, toolResult, shared=true
  const ctx = {
    effect() {}, on(event,fn) {if(event==='session/event')sessionEvent=fn;if(event==='dispose')cleanup=fn;if(event==='tools/result')toolResult=fn}, inject() {},
    tools:{register(tool,{when}) { registered.set(tool.name, tool);visibility.set(tool.name,when) }},
    skills:{registerProvider() {}},
    sandboxPolicy:{resolve:() => ({mode:'workspace-write'})},
    yeeheWorkbench:{getProject:id=>id==='offline-test'?{module:'preprocess'}:undefined,taskDelivery:()=>({update:(...args)=>progress.push(args),finish(){}}),requireKey:async()=>{},requireProject:async () => ({cwd}), recordTask() {}, legacyRoute:route=>legacyRoute(ctx,route),
      projectModel:async (id,module) => {
        assert.equal(id,'offline-test')
        assert.equal(module,'preprocess')
        return {provider:'deepseek-official',model:'deepseek-flash'}
      }},
    credentials:{describe:async () => ({configured:true}), resolve:async () => ({value:'unused-test-value'})},
    llm:{resolveCallConfig:async route=>route, listConfigurableProviders:() => [{provider:'deepseek-official', settingsNs:'model', settingsPath:[]}]},
    settings:{describe:() => [{ns:'model', value:{baseURL:'http://127.0.0.1:1'}}]},
    get:key=>key==='skills'?ctx.skills:key==='yeeheTableReader'?(shared?{}:undefined):({ask:async ({questions:[question]}) => {
      questions.push(question.question)
      return {answers:[{id:'scope', selected:[accept ? '按此范围提取' : '继续调整'], custom:accept ? '' : '只提取地点名'}]}
    }}),
  }
  ctx.yeeheWorkbench.skillTools=skillToolActivation(ctx)
  apply(ctx)
  const exec = {agent:{session:{id:'offline-test', header:{cwd}}}}
  const visible=op=>visibility.get('yeehe_preprocess_'+op)(exec)
  const cold=['inspect_source','read_rows','commit','finish','tag_library','tag_learn','classic_resume','history']
  for(const op of cold)assert.equal(await visible(op),false,op)
  for(const op of ['preview','confirm','batch','advance','review_step','classic_start','classic_status','classic_stop','status'])assert.equal(await visible(op),true,op)
  const inherited={agent:{session:{id:'offline-test',requestHeader:()=>({tools:[{name:'yeehe_preprocess_commit'}]})}}}
  assert.equal(await visibility.get('yeehe_preprocess_commit')(inherited),true)
  shared=false
  for(const op of cold)assert.equal(await visible(op),true,op)
  shared=true
  toolResult({...exec,name:'skill',arguments:{name:'yeehe-preprocess'}},{isError:false})
  for(const op of cold)assert.equal(await visible(op),true,op)
  const run = (op, args = {}) => registered.get('yeehe_preprocess_' + op).execute(args, exec)
  const revised = await run('classic_start', {mode:'term', files:[{path:'texts.csv',layouts:{table:{headerRow:1,dataStartRow:2,columns:['B']}}}], scope:'专名'})
  assert.equal(revised.status, 'scope_revision_requested')
  assert.match(questions[0], /texts\.csv · CSV · B 列/)
  assert.match(questions[0], /术语导出前自动复核已提取术语/)
  assert.equal((await run('classic_status')).status, 'empty')

  ctx.sandboxPolicy.resolve=()=>({mode:'read-only'})
  assert.deepEqual((await run('inspect_source',{includeHeaders:true})).files[0].headers,['ID','原文'])
  assert.equal((await run('classic_status')).status,'empty')
  assert.equal((await run('history')).items.length,0)
  assert.equal((await run('classic_stop')).status,'empty')
  await assert.rejects(run('preview',{file:'texts.csv',column:'B',headerRow:1,dataStartRow:2}),/工作区写入/)
  ctx.sandboxPolicy.resolve=()=>({mode:'workspace-write'})
  const physical=await run('read_rows',{file:'texts.csv',limit:1})
  assert.deepEqual(physical.rows,[{row:1,values:['ID','原文']}])
  const preview = await run('preview', {file:'texts.csv',sheet:'table',column:'B',headerRow:1,dataStartRow:2})
  const task = {taskId:preview.taskId}
  const proposal = await run('confirm', {...task, scope:'专名'})
  assert.equal(proposal.feedback, '只提取地点名')
  assert.equal((await run('status', task)).status, 'preview')
  accept = true
  const accepted = await run('confirm', {...task, scope:'只提取地点名'})
  assert.equal(accepted.sourceCount, 2)
  assert.equal(accepted.total, 1)
  const {rows} = await run('batch', task)
  const report = await run('advance', {...task, offset:0, terms:[{row:rows[0].row, term:'星之门'}]})
  assert.equal(report.status, 'reviewing')
  assert.equal(report.review.mode, 'full')
  assert.match(questions.at(-1), /导出前自动复核已提取术语/)
  assert.equal(report.review.checked, 0)
  assert.equal(report.review.planned, 1)
  assert.ok(progress.some(([stage,done,total])=>stage==='正在复核交付内容'&&done===0&&total===1))
  assert.ok(registered.has('yeehe_preprocess_review_step'))
  assert.equal((await run('finish', task)).outputFile, undefined)
  await assert.rejects(access(join(cwd, '译禾输出')))
  const store=join(process.env.LOCALAPPDATA,'YeeheToolkit','DshPreprocess')
  const [folder]=await readdir(store)
  const cache=new DatabaseSync(join(store,folder,'classic.sqlite'))
  try{
    cache.prepare('INSERT OR REPLACE INTO active(id,value) VALUES(1,?)').run(JSON.stringify({
      job:'active-job',status:'running',started:Date.now()/1000,
    }))
    await run('classic_status')
    const stopped=()=>JSON.parse(cache.prepare('SELECT value FROM active WHERE id=1').get().value).stop
    await sessionEvent({id:'different-project'},{type:'model/selection'})
    await sessionEvent(exec.agent.session,{type:'turn/end',data:{reason:{kind:'completed'}}})
    assert.equal(stopped(),undefined)
    ctx.sandboxPolicy.resolve=()=>({mode:'read-only'})
    await sessionEvent(exec.agent.session,{type:'sandbox/mode'})
    assert.equal(stopped(),true)
  }finally{cache.close();cleanup()}
})

test('a shared filename is not silently replaced by the chat attachment', async t => {
  const fixturePath = await mkdtemp(join(tmpdir(), 'yeehe-preprocess-clash-'))
  const fixture = {path: fixturePath, remove: () => rm(fixturePath, {recursive: true, force: true})}
  const root = fixture.path
  t.after(() => fixture.remove())
  const cwd = join(root, 'project')
  await mkdir(cwd)
  await writeFile(join(cwd, 'texts.csv'), 'ID,原文\n1,工作区\n')
  const chat = join(root, 'chat.csv')
  await writeFile(chat, 'ID,原文\n1,聊天\n')
  const only = join(root, 'only.csv')
  await writeFile(only, 'ID,原文\n1,仅聊天\n')
  const oldLocal = process.env.LOCALAPPDATA
  process.env.LOCALAPPDATA = join(root, 'data')
  t.after(() => { if (oldLocal === undefined) delete process.env.LOCALAPPDATA; else process.env.LOCALAPPDATA = oldLocal })
  const registered = new Map()
  const files = [
    {id:'chat-texts', name:'texts.csv', path:chat},
    {id:'chat-only', name:'only.csv', path:only},
  ]
  const ctx = {
    effect(){}, on(){}, inject(){},
    tools:{register(tool){registered.set(tool.name, tool)}},
    skills:{registerProvider(){}},
    sandboxPolicy:{resolve:()=>({mode:'workspace-write'})},
    yeeheWorkbench:{
      getProject:()=>({module:'preprocess', cwd, resources:{}}),
      requireProject:async()=>({cwd, resources:{}}),
      requireKey:async()=>{}, recordTask(){}, taskDelivery:()=>null,
      legacyRoute:route=>legacyRoute(ctx, route),
      projectModel:async()=>({provider:'deepseek-official', model:'deepseek-flash'}),
    },
    credentials:{describe:async()=>({configured:true}), resolve:async()=>({value:'unused-test-value'})},
    llm:{resolveCallConfig:async route=>route, listConfigurableProviders:()=>[{provider:'deepseek-official', settingsNs:'model', settingsPath:[]}]},
    settings:{describe:()=>[{ns:'model', value:{baseURL:'http://127.0.0.1:1'}}]},
    get:key=>key==='yeeheTranslationPreview'?{preprocessAttachments:()=>files}:{},
  }
  apply(ctx)
  const exec = {agent:{session:{id:'offline-test', header:{cwd}}}}
  const run = (op, args={}) => registered.get('yeehe_preprocess_'+op).execute(args, exec)
  await assert.rejects(run('read_rows', {file:'texts.csv', limit:1}), /同时对应/)
  const read = await run('read_rows', {file:'only.csv', limit:5})
  assert.equal(read.rows[1].values[1], '仅聊天')
})
