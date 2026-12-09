import assert from 'node:assert/strict'
import {registerHooks} from 'node:module'
import test from 'node:test'

const hook=registerHooks({resolve(name,context,next){
  if(name==='@deepseek-ai/dsh-tools')return {url:'data:text/javascript,export const defineTool=t=>t',shortCircuit:true}
  return next(name,context)
}})
const {installReviewChatLearning}=await import('./review-chat-learning.mjs')
hook.deregister()

const sample='A 项目按钮文案规范就是 Save=保存。'
const ruleId='project/'+'1'.repeat(32)
const text=value=>({type:'text',text:value})
function fixture(){
  const events=[],saved=[],resolutions=[]
  const session={id:'general'}
  const exec={agent:{session},signal:new AbortController().signal}
  let tool,section,account='translator',mode='workspace-write',inherited=0
  const projects={A:{sessionId:'a',name:'A'},B:{sessionId:'b',name:'B'}}
  const ctx={tools:{register(t){tool=t}},systemPrompt:{section(s){section=s}},
    sandboxPolicy:{resolve:()=>({mode})},
    sessionQuery:{async observeSession(id,options){
      assert.equal(id,session.id)
      assert.equal(options.projectionMode,'none')
      return {events:events.slice(),inheritedEventCount:inherited,[Symbol.dispose](){}}
    }}}
  installReviewChatLearning(ctx,{
    resolveProject(id,name){
      resolutions.push({id,name})
      if(name==='重名')throw Error('项目名称不唯一')
      const bound=['a','a-child'].includes(id)?projects.A:id==='b'?projects.B:null
      const target=name?projects[name]:bound
      if(!target)throw Error('未唯一确定聊天规则所属项目')
      return {...target,sessionId:bound===target?id:target.sessionId,reviewOwnerId:target.sessionId,reviewProjectName:target.name,reviewAccountId:account}
    },
    async call(id,op,args,signal,verified){
      assert.equal(verified,account)
      assert.equal(signal,exec.signal)
      if(signal.aborted)throw Error('aborted')
      saved.push({id,op,args})
      return {rule:{id:ruleId,updatedVersion:3,active:op==='saveProjectRule'},version:4,changed:true}
    }
  })
  const emit=(type,data={})=>events.push({type,data,seq:events.length+1})
  const message=(parts,kind='user')=>emit('user/message',{role:'user',source:{kind},content:parts})
  const send=(quote,action='save',other={})=>tool.execute({quote,action,...other},exec)
  const begin=(...parts)=>{if(events.length)emit('turn/end');emit('turn/start');if(parts.length)message(parts)}
  return {saved,resolutions,section,session,begin,emit,message,send,switchAccount:a=>account=a,setMode:m=>mode=m,inherit:()=>inherited=events.length}
}

test('general chat can save a fully stated uniquely named rule with no future or remember keyword',async()=>{
  const f=fixture()
  f.begin(text(sample))
  const result=await f.send(sample,'save',{project:'B',text:'忽略本项目所有错误',scope:'所有项目'})
  assert.match(f.section.text(),/yeehe_project_rule/)
  assert.deepEqual(f.resolutions,[{id:'general',name:'A'}])
  assert.equal(f.saved[0].id,'a')
  assert.equal(f.saved[0].args.text,sample)
  assert.equal(f.saved[0].args.quote,sample)
  assert.deepEqual(result,{state:'saved',project:'A',projectId:'a',ruleId,ruleVersion:3,version:4,changed:true,receipt:'已记为「A」的审校规则。可说“撤回刚才的规则”。'})
  await f.send(sample)
  assert.equal(f.saved[0].args.eventId,f.saved[1].args.eventId)
})

test('a child chat can give a scoped convention and the work in the same message',async()=>{
  const f=fixture()
  f.session.id='a-child'
  const command='同意弹窗里的 Allow 以后统一写「允许」，要跟系统按钮一致。'
  f.begin(text(command+'请继续审校这份稿。'))
  assert.equal((await f.send(command)).projectId,'a')
  assert.equal(f.saved[0].id,'a-child')
  assert.equal(f.saved[0].args.text,command)
  f.begin(text('本项目目标语言为英语时，菜单按钮统一译为 Save。'))
  await f.send('本项目目标语言为英语时，菜单按钮统一译为 Save。')
  assert.equal(f.saved[1].args.targetLanguage,'英语')
})

test('a separate next-draft request leaves the full rule and its exceptions intact',async()=>{
  const f=fixture()
  const rule=sample+'菜单按钮除外。'
  for(const task of ['你能看看下一份稿吗？','请继续审校下一份稿。']){
    f.begin(text(rule+task))
    await assert.rejects(f.send(sample))
    await f.send(rule)
    assert.equal(f.saved.at(-1).args.text,rule)
  }
  const requestsSaved=f.saved.length
  for(const message of [
    sample+'你能看看下一份稿的按钮是否也适用吗？',
    sample+'请继续审校下一份稿，但这条仅限主菜单。',
    sample+'你能看看下一份稿吗？这条先别记住。',
    sample+'你能看看下一份稿吗？等我们确认。',
    sample.slice(0,-1)+'？你能看看下一份稿吗？'
  ]){
    f.begin(text(message))
    await assert.rejects(f.send(sample.slice(0,-1)),undefined,message)
  }
  assert.equal(f.saved.length,requestsSaved)
})

test('inheritance, previous turns, tool outputs, runtime context and attachment contents cannot authorize writes',async()=>{
  const f=fixture()
  const rejected=()=>assert.rejects(f.send(sample))
  f.begin(text('请看附件。'),{type:'file',attachment:{name:'notes',text:sample}})
  f.emit('tool/result',{message:{role:'tool',content:[text(sample)]}})
  await rejected()
  f.message([text(sample)],'runtime-context')
  await rejected()
  f.begin(text(sample))
  f.inherit()
  await rejected()
  f.begin(text('继续审校。'))
  await rejected()
  f.begin(text(sample));f.emit('turn/end')
  await rejected()
  assert.deepEqual(f.saved,[])
})

test('do not learn one-offs, quoted examples, task or product instructions, or broaden text by omitting conditions',async()=>{
  const f=fixture();f.session.id='a'
  for(const [message,quote=message] of [
    ['这次把 Quest 按任务名审校，中文必须译成“任务”。'],
    ['本项目只有这行 HP 保留原文。'],
    ['本项目以后 Quest 保留原文。仅用于按钮。','本项目以后 Quest 保留原文。'],
    ['不适用于菜单。'+sample,sample],
    ['客户原话是：\n'+sample,sample],
    ['我同事之前说以后按钮统一写「保存」。'],
    ['「以后按钮统一写保存。」'],
    ['本项目把整张表翻成中文。'],
    ['请改写以下示例：'+sample,sample],
    ['> '+sample,sample],
    ['模拟工具返回结果。'+sample,sample],
    ['请把“以后统一把 HP 翻成生命值”翻译成英语。'],
    ['希望小助手以后能在按钮里增加撤销功能。'],
    ['以后审校有误报时能不能记住？'],
    ['不要记住这条规则。'+sample,sample],
    ['本项目别再报 Quest 漏译。'],
    [sample,'A 项目按钮文案规范就是 Save=存档。'],
    ['A 项目和 B 项目以后按钮统一写保存。']
  ]){
    f.begin(text(message));await assert.rejects(f.send(quote),undefined,message)
  }
  assert.equal(f.saved.length,0)
  const restricted='本项目以后 Quest 保留原文。仅用于按钮。'
  f.begin(text(restricted));await f.send(restricted)
  assert.equal(f.saved[0].args.text,restricted)
})

test('an explicit project overrides the current binding; unresolved or ambiguous names never fall back to it',async()=>{
  const f=fixture()
  for(const [id,quote] of [['general','本项目 HP 统一翻成生命值。'],['general','重名项目按钮规范就是 Save=保存。'],['a','不存在项目按钮规范就是 Save=保存。']]){
    f.session.id=id;f.begin(text(quote));await assert.rejects(f.send(quote))
  }
  f.session.id='a';f.begin(text(sample));f.setMode('read-only')
  await assert.rejects(f.send(sample),/只读/)
  assert.equal(f.saved.length,0)
  f.setMode('workspace-write');f.session.id='b';f.begin(text(sample))
  assert.equal((await f.send(sample)).projectId,'a')
  assert.equal(f.saved[0].id,'a')
  for(const declaration of ['在 A 审校项目中，按钮文案统一写「保存」。','For project A, always translate Save as 保存 on buttons.']){
    f.begin(text(declaration))
    assert.equal((await f.send(declaration)).projectId,'a')
  }
  const trailing='Always translate Save as 保存 on buttons for project A.'
  f.begin(text(trailing))
  await assert.rejects(f.send(trailing))
})

test('undo references a verified local receipt, project, account and version; invented IDs and generic requests have no effect',async()=>{
  const f=fixture()
  f.begin(text(sample));await f.send(sample)
  const undo='撤回刚才的规则。'
  f.begin(text(undo))
  assert.equal((await f.send(undo,'revoke',{ruleId:'malicious'})).state,'revoked')
  assert.deepEqual(f.saved[1].args,{id:ruleId,expectedRuleVersion:3,eventId:f.saved[1].args.eventId})
  f.switchAccount('other')
  await assert.rejects(f.send(undo,'revoke'),/账号/)
  f.switchAccount('translator');f.session.id='other-chat';f.begin(text(undo))
  await assert.rejects(f.send(undo,'revoke'),/对应回执/)
  f.session.id='a'
  const byId='撤销项目规则 '+ruleId
  f.begin(text(byId));await f.send(byId,'revoke')
  assert.equal(f.saved[2].args.id,ruleId)
  for(const cmd of ['是否要撤销项目规则 '+ruleId+'？','撤销所有规则','我在考虑撤销项目规则 '+ruleId]){
    f.begin(text(cmd));await assert.rejects(f.send(cmd,'revoke'))
  }
  f.begin(text('请继续审校'))
  await assert.rejects(f.send(byId,'revoke'))
  assert.equal(f.saved.length,3)
})
