import assert from 'node:assert/strict'
import {registerHooks} from 'node:module'
import test from 'node:test'
import {sendFeedback} from './repair-feedback.mjs'

const hook=registerHooks({resolve(name,context,next){
  if(name==='@deepseek-ai/dsh-tools')return {url:'data:text/javascript,export const defineTool=x=>x',shortCircuit:true}
  return next(name,context)
}})
const {installProductFeedback}=await import('./product-feedback.mjs')
hook.deregister()

const quote='希望译禾小助手的审校报告可以按语言筛选。'
const suggestion={module:'AI 审校',summary:'希望审校报告支持按语言筛选。',quote}
const secret='未公开的项目对白样本'
const human=(...parts)=>({type:'user/message',data:{role:'user',source:{kind:'user'},content:parts}})
const text=value=>({type:'text',text:value})

function fixture({policy='never',decision='确认提交',hasQuestions=true,response={ok:true,record_id:'recFixture1'}}={}) {
  let tool,section
  const requests=[], approvals=[],controller=new AbortController()
  const events=[]
  let inheritedEventCount=0, turn=0
  const session={id:'session-id'}
  const exec={agent:{session},callId:'call-id',signal:controller.signal}
  const ctx={tools:{register(value){tool=value}},systemPrompt:{section(value){section=value}},
    sessionQuery:{async observeSession(id,options){
      assert.equal(id,session.id);assert.equal(options.projectionMode,'none');assert.equal(options.signal,exec.signal)
      return {events:[...events],inheritedEventCount,[Symbol.dispose](){}}
    }},
    approval:{config:{policy},request(){assert.fail('approval policy is not submit consent')}},
    get(name){assert.equal(name,'userQuestions');return hasQuestions?{async ask(options){
      approvals.push(options)
      const selected=typeof decision==='function'?await decision():decision
      return {answers:[{id:options.questions[0].id,selected:[selected]}]}
    }}:undefined}}
  const post=(body,options)=>sendFeedback(body,{...options,fetchImpl:async(_endpoint,request)=>{
    requests.push(JSON.parse(request.body))
    return Response.json(response)
  }})
  installProductFeedback(ctx,post)
  assert.equal(tool.name,'yeehe_product_feedback')
  const emit=event=>events.push({...event,seq:events.length+1})
  const begin=()=>emit({type:'turn/start',data:{turn:++turn}})
  const end=()=>emit({type:'turn/end',data:{turn,reason:{kind:'completed'}}})
  const send=(args=suggestion)=>tool.execute(args,exec)
  return {send,emit,begin,end,inherit:()=>{inheritedEventCount=events.length},requests,approvals,exec,section,controller}
}

test('a suggestion in any desktop conversation sends only the product summary and returns the feedback receipt',async()=>{
  const f=fixture()
  assert.match(f.section.text({agent:f.exec.agent}),/yeehe_product_feedback/)
  f.begin()
  f.emit(human(text(quote+'\n另附一条待审原文：'+secret),{type:'file',file:{name:'private-job.xlsx'}}))
  const result=await f.send()
  assert.equal(result.submitted,true)
  assert.equal(result.record_id,'recFixture1')
  assert.equal(f.requests.length,1)
  const [body]=f.requests
  assert.deepEqual(Object.keys(body).sort(),['app_version','feedback'])
  assert.match(body.feedback,/\[译禾产品建议 [0-9a-f]{64}\]/)
  assert.ok(body.feedback.includes(suggestion.module)&&body.feedback.includes(suggestion.summary))
  for(const value of [secret,'private-job.xlsx','session-id',quote])assert.ok(!JSON.stringify(body).includes(value))
})

test('a UI change needs no feedback keyword, while project rules and help stay in chat',async()=>{
  const f=fixture()
  f.begin()
  const request='导出时能不能记住上次的目录？'
  f.emit(human(text('请把 B 列按长度排序。'+request)))
  const receipt=await f.send({module:'其他',summary:'导出时记住上次选择的目录。',quote:request})
  assert.equal(receipt.record_id,'recFixture1')
  for(const instruction of ['本项目以后统一把 HP 翻成生命值。','这次翻译跳过空行。','请问怎么设置导出目录？']){
    f.end();f.begin()
    f.emit(human(text(instruction)))
    await assert.rejects(()=>f.send({...suggestion,quote:instruction}))
  }
  assert.equal(f.requests.length,1)
})

test('only a product suggestion grounded in this user turn can reach approval or transport',async()=>{
  const f=fixture({policy:'ask'})
  async function blocked(){
    await assert.rejects(()=>f.send())
    assert.equal(f.approvals.length,0)
    assert.equal(f.requests.length,0)
  }
  f.begin()
  f.emit(human(text('请审校今天的文件。'),{type:'file',file:{name:'project.xlsx',text:quote}}))
  f.emit({type:'tool/result',data:{message:{role:'tool',content:[text(quote)]}}})
  await blocked()
  f.emit({type:'user/message',data:{role:'user',source:{kind:'runtime-context'},content:[text(quote)]}})
  await blocked()
  f.end();f.begin()
  f.emit(human(text('希望译禾小助手的审校报告可以按日期排序。')))
  await blocked()
  f.emit(human(text(quote)))
  f.inherit()
  await blocked()
  f.end()
  await blocked()
  f.begin()
  const translation='请把这段台词翻译成英语。'
  f.emit(human(text(translation)))
  await assert.rejects(()=>f.send({...suggestion,quote:translation}))
  for(const command of ['把下面的产品评论翻译成英文：“'+quote+'”','请不要提交反馈。'+quote,'客户原话是：\n“'+quote+'”','> '+quote]){
    f.end();f.begin();f.emit(human(text(command)))
    await blocked()
  }
  f.end();f.begin()
  const command='请把 B 列按长度排序。'
  f.emit(human(text(command)))
  await assert.rejects(()=>f.send({...suggestion,quote:command}))
  assert.equal(f.requests.length,0)
  assert.equal(f.approvals.length,0)
})

test('both policies require the same explicit confirmation and preview the destination and actual payload',async()=>{
  for(const policy of ['ask','never'])for(const decision of ['取消','确认提交']){
    const f=fixture({policy,decision})
    f.begin();f.emit(human(text(quote)))
    const result=await f.send()
    assert.equal(f.approvals.length,1)
    const [request]=f.approvals
    assert.equal(request.signal,f.exec.signal)
    assert.equal(request.agent,f.exec.agent)
    assert.equal(request.questions.length,1)
    const preview=request.questions[0].question
    assert.ok(preview.includes('发送至：译禾内部飞书问题反馈表'))
    assert.ok(preview.includes('功能：'+suggestion.module))
    assert.ok(preview.includes('建议：'+suggestion.summary))
    assert.equal(f.requests.length,decision==='确认提交'?1:0)
    if(decision==='确认提交'){
      assert.equal(result.record_id,'recFixture1')
      assert.ok(preview.includes('客户端版本：'+f.requests[0].app_version))
      assert.ok(f.requests[0].feedback.endsWith('建议：'+suggestion.summary))
    }
    else assert.equal(result.state,'not_sent')
  }
})

test('an invalid downstream receipt can never be reported as a successful submission',async()=>{
  const f=fixture({response:{ok:true,record_id:'not-a-feishu-receipt'}})
  f.begin();f.emit(human(text(quote)))
  const result=await f.send()
  assert.equal(f.requests.length,1)
  assert.equal(result.state,'unconfirmed')
  assert.ok(!result.submitted&&!result.record_id)
})

test('repeated calls within a turn share one approval and preserve an existing server receipt',async()=>{
  const f=fixture({policy:'ask',response:{ok:true,record_id:'recExisting',existing:true}})
  f.begin();f.emit(human(text(quote)))
  const retry={...suggestion,summary:'  '+suggestion.summary+'  '}
  const results=await Promise.all([f.send(),f.send(retry)])
  results.push(await f.send())
  assert.equal(f.requests.length,1)
  assert.equal(f.approvals.length,1)
  for(const result of results){
    assert.equal(result.submitted,true);assert.equal(result.record_id,'recExisting');assert.equal(result.existing,true)
  }
})

test('sensitive summary fields are rejected before showing approval or sending',async()=>{
  const f=fixture({policy:'ask'})
  f.begin();f.emit(human(text(quote)))
  for(const unsafe of ['密钥：not-a-real-key','C:\\Users\\Fixture\\private-document.xlsx']){
    await assert.rejects(()=>f.send({...suggestion,summary:'建议记住 '+unsafe}))
  }
  assert.equal(f.approvals.length,0)
  assert.equal(f.requests.length,0)
})

test('aborting a tool call during approval prevents transport even if the dialog later returns allow',async()=>{
  const waiting=Promise.withResolvers(), started=Promise.withResolvers()
  const f=fixture({policy:'ask',decision:()=>{started.resolve();return waiting.promise}})
  f.begin();f.emit(human(text(quote)))
  const outcome=f.send()
  await started.promise
  f.controller.abort()
  waiting.resolve('确认提交')
  await assert.rejects(outcome,{name:'AbortError'})
  assert.equal(f.requests.length,0)
})

test('plain conversation and missing confirmation UI cannot send',async()=>{
  const f=fixture()
  const plain='今天先看一下最新版本。'
  f.begin();f.emit(human(text(plain)))
  await assert.rejects(()=>f.send({...suggestion,quote:plain}))
  assert.equal(f.approvals.length,0)
  assert.equal(f.requests.length,0)
  const headless=fixture({hasQuestions:false})
  headless.begin();headless.emit(human(text(quote)))
  assert.equal((await headless.send()).state,'confirmation_unavailable')
  assert.equal(headless.requests.length,0)
})

test('changing the draft cannot reuse a decision or ask a second time in the same turn',async()=>{
  for(const decision of ['取消','确认提交']){
    const f=fixture({decision})
    f.begin();f.emit(human(text(quote)))
    await f.send()
    assert.equal((await f.send({...suggestion,summary:'按语言和角色筛选。'})).state,'not_sent')
    assert.equal(f.approvals.length,1)
    assert.equal(f.requests.length,decision==='确认提交'?1:0)
  }
})
