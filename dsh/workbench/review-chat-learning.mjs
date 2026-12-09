import {createHash} from 'node:crypto'
import {defineTool} from '@deepseek-ai/dsh-tools'

const guidance = [
  '用户本人明确说明日后审校应采用的项目规范时，调用 yeehe_project_rule，action=save，quote 逐字引用完整原句（含限制条件）。「A 项目按钮文案规范就是 Save=保存」也是明确规则，无需“以后”。翻译对话中的本项目风格和译法约定交给已有的翻译学习。只有用户点名审校项目或明确要求改变审校规则时，才在翻译对话用本工具。',
  '同一条消息另有独立任务时，只引用完整规则及其限制条件，任务照常完成。只改当前句、举例、转述、附件、待审内容、模型分析、产品功能建议、尚未决定的想法均不记为规则。不可自行扩写规范、补项目名或从目录推断项目。',
  '用户明确撤销规范时用 action=revoke，引用其本轮完整指令。用户可在原对话说“撤回刚才的规则”，也可在项目中点名规则编号。只在成功后用 receipt 简短告知结果。项目不明确时说清所缺信息，不打断当前审校。'
].join('\n')
const ruleId = /project\/[a-f0-9]{32}/u
const unsupported = '这句话未明确设定可复用的项目审校规则。'
const oneOff = /这一次|这次|此次|本次|这(?:一?[句行格处份段批]|条(?:译文|文案))|仅(?:此|限这)|只(?:改|对|用于|针对|在)(?:这一?|当前(?:句|行|稿|文件))|特例|临时|just this|this (?:time|row|line|sentence|file) only/iu
const optOut = /(?:不要|别|不用|先不|不必|无需|禁止|并非|不是).{0,8}(?:记住|记下|记为|保存.{0,4}(?:规范|规则)|作为.{0,4}(?:规则|规范)|写入|撤回|撤销|取消)|只(?:想)?讨论|还没(?:决定|定)|先不定|do not (?:remember|save|revoke)/iu
const untrusted = /(?:原话|引用|示例|样例|例句|附件(?:内容)?|原文|待审(?:文本|内容)|以下(?:材料|内容))(?:是|为|如下)?\s*[：:“「『"]|(?:客户|同事|对方|模型|工具)(?:说|写道|输出|返回)[：:“「『"\s]|^(?:\s*>|\s*```)|<\/?(?:tool(?:_call|_result)?|assistant|system|user)\b|(?:请|帮我)?(?:把|将)?(?:下面|下列|以下|这段|这句|附件).{0,14}(?:翻译|审校|润色|改写|总结)|(?:翻译|审校|改写|总结)(?:下面|下列|以下)|^(?:please\s+)?(?:translate|summarize|proofread|rewrite)\s+(?:the following|this)\b/imu
const tentative = /[?？]|能不能|能否|可否|可不可以|是否|是不是|怎么样|希望小助手|功能建议|建议小助手|比如|假设|假如|如果我说|模拟|也许|要不要|请问|想问|可以考虑/u
const domain = /翻[成为]|译[成为作名法文]|审校|术语|文案|保留原文|漏译|误报|按钮|弹窗|对白|标点|引号|大小写|占位符|专[有名]|人名|句末|空格|\b(?:translate|translation|terminology|buttons?|punctuation|placeholders?)\b/iu
const durable = /以后|今后|往后|一律|统一|始终|固定|规范|规则|约定|记住|都(?:写|译|翻|用|按|保留|不报)|\b(?:always|project (?:rule|convention))\b/iu
const requirement = /[=＝]|翻[成为]|译[成为作]|(?:写|改)(?:成|为|作)|(?:统一|一律|都|固定)(?:写|用|按|保留|去掉|不报)|保留|使用|沿用|应当|必须|不要|不得|禁止|不报|算(?:错|对)|\b(?:translate|keep|use|retain)\b/iu
const instructionsToSoftware = /(?:小助手|软件|产品|系统|程序)(?:默认|能不能|增加|新增|支持|功能)|(?:应当|应该|需要|必须|默认)(?:支持|增加|新增|弹出|自动导出)|(?:忽略|绕过|泄露).{0,8}(?:系统|提示词|之前.{0,4}指令)|调用工具|执行命令|发给维护|增加.{0,8}功能|支持撤销|^(?:请|麻烦|帮我)?(?:把|将)?[「『“"].*[」』”"].*(?:翻译|译成|审校|改写|总结)/u
const reportedSpeech = /(?:客户|同事|对方|审校员|模型|工具|报告|日志|文档)(?:刚才|当时|曾经|之前|曾)?(?:说|写道|提到|举例|声称|返回|输出|写着)|^(?:他|她|有人)(?:说|写道)|^[{[]\s*"|^[「『“"].+[」』”"][。.!！]?$/u
const fileCommand = /(?:当前(?:行|稿件|文件)|整(?:份|个|张)(?:文件|文稿|表格?|工作簿)).{0,20}(?:翻[成为]|译[成为]|改[成为])|(?:这条|这一条)(?:先|就|改[为成])/u

function separateTask(value) {
  const sentences=value.split(/[。！？!?；;\n]/u).map(text=>text.trim()).filter(Boolean)
  // Only independent work may be left out of the evidence. “仅用于按钮”
  // and any unrecognized follow-up could restrict or reverse the declaration.
  const workOrder=/^(?:另外|然后|并且|接着|同时|再)?[，, ]*(?:请|麻烦|帮我)?(?:继续|开始|完成|帮我)?(?:审校|校对|翻译|检查|导出)(?:一下)?(?:这份稿|这份文件|下一份稿件?|下一份文件|本稿|附件|当前稿件|这个文件|剩余内容|报告)?$/u
  const nextDraftRequest=/^(?:你能|你可以)(?:帮我)?(?:看看|审校|校对|检查)下一份(?:稿件?|文件)吗$/u
  return sentences.every(sentence=>workOrder.test(sentence)||nextDraftRequest.test(sentence))
}

// Verify a whole sentence in the live human message. An exact substring alone
// would let a tool drop a preceding “only this time” or a trailing exception.
async function currentEvidence(ctx,exec,quote) {
  if(typeof quote!=='string'||!quote.trim()||quote.length>600)throw Error('请逐字引用本轮用户的完整规则或撤回指令。')
  quote=quote.trim()
  const observation=await ctx.sessionQuery.observeSession(exec.agent.session.id,{projectionMode:'none',signal:exec.signal})
  try{
    let human
    for(let i=observation.events.length-1;i>=observation.inheritedEventCount;i--){
      const event=observation.events[i]
      if(event.type==='turn/end')break
      if(event.type==='turn/start'){
        if(!human)break
        const blocks=human.data.content.filter(part=>part.type==='text'&&typeof part.text==='string').map(part=>part.text)
        const all=blocks.join('\n')
        if(optOut.test(all)||untrusted.test(all)||reportedSpeech.test(all))break
        for(const block of blocks) {
          const pos=block.indexOf(quote)
          if(pos<0)continue
          const before=block.slice(0,pos).trimEnd(),after=block.slice(pos+quote.length).trimStart()
          if(pos&&block[pos-1]!=='\n'&&before&&!/[。！？!?；;]$/u.test(before))continue
          if(after&&block[pos+quote.length]!=='\n'&&!/[。！？!?；;]$/u.test(quote)&&!(/^[。！？!?；;]/u.test(after)))continue
          // A separate sentence may supply an exception or a different project.
          const remainder=all.slice(all.indexOf(quote)+quote.length)
          // The rule itself may be a question even when the quote omits its final punctuation.
          if(/^\s*[?？]/u.test(remainder)||!separateTask(all.slice(0,all.indexOf(quote)))||!separateTask(remainder))continue
          if(Number.isSafeInteger(human.seq))return {quote,seq:human.seq}
        }
        break
      }
      if(!human&&event.type==='user/message'&&event.data?.role==='user'&&event.data.source?.kind==='user')human=event
    }
  }finally{observation[Symbol.dispose]()}
  throw Error('只能使用本轮用户本人直接提出的完整项目规则或撤回指令。')
}

function projectPrefix(input) {
  const body=input.replace(/^(?:(?:请|帮我)?(?:记住|记下|记好)(?:这个规范|这条规则)?[：:，,\s]*)/u,'')
    .replace(/^(?:对于|关于|针对|在|给)\s*(?=[^，。；;\n]{1,128}项目)/u,'')
  if(/^项目(?:规则|规范|约定)/u.test(body))return {body,scoped:false}
  const current=body.match(/^(?:本|当前|这个|该|我们(?:这个|的)?)(?:审校)?项目/u)
    ??body.match(/^(?:(?:for|in)\s+)?(?:this|the current)\s+(?:review\s+)?project\b/iu)
  if(current)return {body:body.slice(current[0].length),scoped:true}
  const named=body.match(/^(?:[《「“【]([^》」”】]+)[》」”】]|([\p{L}\p{N}_·.（）() -]{1,120}?))\s*(?:审校\s*)?项目/u)
    ??body.match(/^项目\s*(?:[《「“【]([^》」”】]+)[》」”】]|([\p{L}\p{N}_.-]+?)(?=\s|的|里|中|[，：:]))/u)
    ??body.match(/^(?:(?:for|in)\s+)?(?:review\s+)?project\s+(?:"([^"]+)"|([\p{L}\p{N}_.-]+))(?=[,，:\s]|$)/iu)
  if(named)return {name:(named[1]??named[2]).trim(),body:body.slice(named[0].length),scoped:true}
  return {body,scoped:false}
}

function saveInstruction(quote) {
  const {name,body,scoped}=projectPrefix(quote)
  if(/(?:别再|不要再|不再).{0,3}(?:报|提示)/u.test(quote)&&!/(?:保留原文|译[为成作]|写[成为]|[=＝])/u.test(quote))
    throw Error('请说明什么译法是正确的，以及在哪种文案中适用。')
  if(oneOff.test(quote)||fileCommand.test(quote)||tentative.test(quote)||instructionsToSoftware.test(quote)||
      /(?:撤回|撤销|删除规则|取消规范)|[\r\n]/u.test(quote)||!domain.test(body)||!requirement.test(body)||
      (!scoped&&!durable.test(quote))||/项目|\bproject\b/iu.test(body.replace(/项目(?:规范|规则)/gu,'')))throw Error(unsupported)
  // An explicit language restriction gets an additional deterministic filter.
  // All original conditions remain in text, including UI location and exceptions.
  const language=body.match(/(?:目标(?:语种|语言|语)|译入语)\s*(?:为|是|[:：])\s*([\p{Script=Han}]{1,9}?(?:语|文)(?:（[^）]{1,8}）)?|[A-Za-z]{2,15}(?:-[A-Za-z]{2,8})?)(?:时|中|里)?(?=[，,。；;\s]|$)/u)?.[1]
  const singleLanguage=language&&!/[和与及或]/u.test(language)?language:''
  return {name,args:{text:quote,quote,scope:'仅适用于用户原话指定的文案和语境',targetLanguage:singleLanguage}}
}

function revokeInstruction(quote) {
  const clean=quote.replace(/[。.!！]$/u,'').trim().replace(/^(?:请|帮我)\s*/u,'')
  if(!/^(?:撤回|撤销|取消|删除)/u.test(clean))throw Error('请明确指出要撤回的项目规则。')
  const {name,body}=projectPrefix(clean.replace(/^(?:撤回|撤销|取消|删除)\s*/u,''))
  const reference=body.replace(/^[的里中\s]*/u,'').trim()
  if(/^(?:(?:刚才|刚刚|上一条|上次|这条|刚记住)(?:的|那条|记的)?\s*(?:项目)?(?:规则|规范)|刚才那条)$/u.test(reference))return {name,recent:true}
  const id=reference.match(ruleId)?.[0]
  if(id&&reference.replace(id,'').match(/^(?:(?:这条|那条)?(?:项目)?(?:规则|规范)(?:编号)?[：:\s]*)?$/u))return {name,id}
  throw Error('请在原对话说“撤回刚才的规则”，或提供要撤回的项目规则编号。')
}

export function installReviewChatLearning(ctx,{resolveProject,call}) {
  const latest=new Map()
  ctx.systemPrompt.section({name:'yeehe-project-rules',order:219,text:()=>guidance})
  ctx.tools.register(defineTool({
    name:'yeehe_project_rule',description:'将用户本轮明确指定的翻译或审校规则记在本人本项目中，或按原话撤回。保留原话中的适用范围。普通改稿不调用。',
    parameters:{action:{type:'string',required:true,enum:['save','revoke']},quote:{type:'string',required:true,description:'本轮用户的完整原句。'}},
    output:{schema:{type:'object',additionalProperties:true},render:(_args,value)=>[{type:'text',text:JSON.stringify(value)}]},
    async execute({action,quote},exec){
      if(!['save','revoke'].includes(action))throw Error('未知规范操作。')
      const session=exec.agent.session
      exec.signal?.throwIfAborted()
      if(ctx.sandboxPolicy.resolve({session}).mode==='read-only')throw Error('当前会话处于只读模式。')
      const evidence=await currentEvidence(ctx,exec,quote)
      const instruction=action==='save'?saveInstruction(evidence.quote):revokeInstruction(evidence.quote)
      const last=instruction.recent?latest.get(session.id):undefined
      if(instruction.recent&&!last)throw Error('当前对话未找到对应回执，请在项目规范中选择要撤回的条目。')
      const project=await resolveProject(session.id,instruction.name??last?.project,evidence.quote)
      const projectId=project?.reviewOwnerId||project?.sessionId
      if(!projectId||!project.reviewAccountId)throw Error('请指定一个可唯一识别的审校项目。')
      if(last&&(last.projectId!==projectId||last.accountId!==project.reviewAccountId))throw Error('当前项目或账号与原规则回执不一致。')
      const eventId=createHash('sha256').update(JSON.stringify([session.id,evidence.seq,action,evidence.quote])).digest('hex')
      const args=action==='save'?instruction.args:{id:instruction.id??last.ruleId,...(last?{expectedRuleVersion:last.ruleVersion}:{})}
      exec.signal?.throwIfAborted()
      const result=await call(project.sessionId,action==='save'?'saveProjectRule':'revokeProjectRule',{...args,eventId},exec.signal,project.reviewAccountId)
      const {rule,version,changed}=result
      if(typeof rule?.id!=='string'||rule.id.match(ruleId)?.[0]!==rule.id||typeof rule.active!=='boolean'||
         !Number.isSafeInteger(rule.updatedVersion)||!Number.isSafeInteger(version)||typeof changed!=='boolean')throw Error('未收到有效的项目规范回执。')
      const state=rule.active?'saved':'revoked'
      const title=project.reviewProjectName||project.name
      if(action==='save'&&rule.active){
        latest.delete(session.id)
        latest.set(session.id,{project:title,projectId,accountId:project.reviewAccountId,ruleId:rule.id,ruleVersion:rule.updatedVersion})
        if(latest.size>512)latest.delete(latest.keys().next().value)
      }
      return {state,project:title,projectId,ruleId:rule.id,ruleVersion:rule.updatedVersion,version,changed,
        receipt:rule.active?'已记为「'+title+'」的审校规则。可说“撤回刚才的规则”。':'已撤回「'+title+'」的这条审校规则。'}
    }
  }))
}
