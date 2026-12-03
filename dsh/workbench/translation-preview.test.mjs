import assert from 'node:assert/strict'
import {registerHooks} from 'node:module'
import test from 'node:test'
import {join} from 'node:path'
import {tmpdir} from 'node:os'
import {existsSync,mkdtempSync,rmSync} from 'node:fs'

test('native chat forwards human input once per turn and ignores DSH user-role context', async t => {
  const previous = process.env.YEEHE_TRANSLATION_PREVIEW
  process.env.YEEHE_TRANSLATION_PREVIEW = '1'
  t.after(() => {
    if (previous === undefined) delete process.env.YEEHE_TRANSLATION_PREVIEW
    else process.env.YEEHE_TRANSLATION_PREVIEW = previous
  })
  const hook = registerHooks({resolve(specifier,context,next) {
    if (specifier === '@deepseek-ai/dsh-llm') return {url:'data:text/javascript,export class LlmAdapter {}',shortCircuit:true}
    return next(specifier,context)
  }})
  t.after(() => hook.deregister())
  const {installPreviewModel} = await import('./translation-preview.mjs')
  const calls = []
  let stream
  installPreviewModel({
    llm:{registerAdapter(routes,adapter) { stream=options=>adapter.stream(options) }},
    on() { throw Error('preview must not intercept other models') },
    get() { return {
      isPreview:id=>id==='sample',
      feedback:async (id,text)=>{calls.push(text);return {reply:'收到'}},
    } },
  })
  const user = (kind,text) => ({role:'user',source:{kind},content:[{type:'text',text}]})
  const assistant = {role:'assistant',source:{kind:'model'},content:[{type:'text',text:'上一轮'}]}
  // Native Desktop records all four as user/message events, in this order.
  const prompt = user('user','按钮更短，对白口语一点')
  const context = [
    user('runtime-context','<system-reminder>Workspace path</system-reminder>'),
    user('skill-catalog','<system-reminder>Available skills</system-reminder>'),
    user('time-context','Time sampled while preparing turn 1, step 1: ...'),
  ]
  const messages = [user('user','旧要求'),assistant,prompt,...context]
  async function run(messages,purpose) {
    const chunks=[]
    for await(const chunk of stream({sessionId:'sample',messages,purpose}))chunks.push(chunk)
    assert.equal(chunks.at(-1).reason.kind,'stop')
    return chunks.find(c=>c.type==='text-delta').text
  }
  assert.equal(await run(messages),'收到')
  assert.equal(await run([...messages,assistant,...context]),'可以在聊天框中输入想调整的翻译风格。')
  const multipart=user('user','短一些')
  multipart.content.push({type:'file',file:{name:'模拟.xlsx'}},{type:'text',text:'保留称呼'})
  assert.equal(await run([...messages,assistant,multipart,user('user','只改对白'),...context]),'收到')
  assert.equal(await run(messages,'session-title'),'AI 翻译样板')
  assert.deepEqual(calls,['按钮更短，对白口语一点','短一些\n保留称呼\n只改对白'])
})

test('the translation rail creates isolated project folders and restores separate native sessions',async t=>{
  const base=mkdtempSync(join(tmpdir(),'translation-rail-'))
  t.after(()=>rmSync(base,{recursive:true,force:true}))
  const initial=join(base,'项目','雾港灯会')
  const vars={DSH_HOME:join(base,'home'),YEEHE_TRANSLATION_PREVIEW:'1',YEEHE_TRANSLATION_PREVIEW_PROJECT:initial}
  for(const [k,value] of Object.entries(vars)){
    const previous=process.env[k]
    process.env[k]=value
    t.after(()=>{if(previous===undefined)delete process.env[k];else process.env[k]=previous})
  }
  const hook=registerHooks({resolve(specifier,context,next){
    if(specifier==='@deepseek-ai/dsh-llm')return {url:'data:text/javascript,export class LlmAdapter {}',shortCircuit:true}
    return next(specifier,context)
  }})
  t.after(()=>hook.deregister())
  const {bindPreview,createPreviewFolder,isPreviewDirectory,previewProject,previewProjects}=await import('./translation-preview.mjs?rail')
  const cwdById=new Map([['灯会',initial],['无关',base]])
  const host={sessions:{get:id=>({header:{cwd:cwdById.get(id)}})}}
  await bindPreview(host,'灯会')
  const side=createPreviewFolder('试译项目')
  assert.equal(existsSync(side.cwd),true)
  assert.equal(isPreviewDirectory(side.cwd),true)
  assert.equal(isPreviewDirectory(base),false)
  for(const name of ['../越界','a/b','.','con','雾港灯会'])assert.throws(()=>createPreviewFolder(name))
  cwdById.set('B',side.cwd)
  assert.equal(await bindPreview(host,'B'),'B')
  assert.equal(await bindPreview(host,'B'),'B')
  await assert.rejects(()=>bindPreview(host,'无关'))
  assert.equal(previewProject().sessionId,'灯会')
  assert.deepEqual(new Set(previewProjects().map(p=>p.sessionId)),new Set(['灯会','B']))
})
