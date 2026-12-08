import {createHash} from 'node:crypto'
import {defineTool} from '@deepseek-ai/dsh-tools'
import {containsSensitiveFeedback,sendFeedback} from './repair-feedback.mjs'

const toolName='yeehe_product_feedback'
const modules=['通用对话','AI 翻译','AI 审校','文件预处理','Diff 对比','跨 Excel 检索与合并','飞书文件传输','memoQ','设置','其他']
const guidance=[
  '在小助手的任何对话中，用户本人明确希望改变小助手的功能或默认行为时，可调用 yeehe_product_feedback 预览待发送内容，不要求用户在聊天中说“提交反馈”；只有用户在卡片中确认才会发送。例如“导出时能不能记住上次的目录”“希望点忽略后能撤销”。',
  '按用户讨论的功能选择模块，忠实概括原话，不补写用户没提出的需求。只写产品行为，省略文稿、客户或项目名称、文件名、账号和凭据。quote 取自本轮用户亲自提出建议的原话，仅供本机核对。',
  '本次任务指令、项目翻译规范、用法咨询、单纯报错，以及引述、附件或工具结果里的建议都不提交。用户要求只讨论或不反馈时照办。只有确实分不清是本次要求还是产品改进时才问一句。',
  '收到 submitted=true 时简短回复实际 record_id；existing=true 时告诉用户该建议已有记录。取消或客户端无法确认时说明未提交，不在本轮另换摘要再次请求；回执未确认时如实说明，也不承诺修复或创建 PR。',
].join('\n')

const optOut=/(?:不要|别|不用|无需|先不|不必|禁止).{0,8}(?:反馈|上报|提交|登记|记录建议|发给维护)|(?:这条|这个建议)先别发|只(?:想)?讨论|\b(?:do not|don't) (?:file|submit|report)\b/iu
const quotedTask=/^(?:请|帮我|麻烦)?\s*(?:(?:把|将|给我).{0,50})?(?:翻译|译成|审校|润色|改写|总结|校对)(?:成|为|下[面列]|以[下这]|这|[：:]|一下)|^(?:please\s+)?(?:translate|proofread|rewrite|summarize)\b/iu
const attribution=/(?:原话|原文|引用|示例|样例|例句)(?:是|为|如下)?\s*[：:“「『"]|(?:客户|同事|对方)(?:说|写道)\s*[：:“「『"]/u
const oneOff=/^(?:(?:请|帮我)\s*)?(?:(?:这次|本次)(?:翻译|审校|译文|任务|导出|处理)|(?:本项目|这个项目)(?:以后|统一|翻译|审校|译文|里|中|的术语))/u
const fileTask=/^(?:请|帮我|麻烦)?(?:把|将|给)\s*(?:第?\s*[A-Z\d]+\s*[列行页]|这(?:段|句|份|篇|个文件)|本表)/iu
const helpQuestion=/^(?:请问|想知道|我想问一下)?\s*(?:如何|怎么(?:用|操作|设置|打开)|在哪[里儿](?:设置|打开|可以))/u

const suggestionIntent=/(?:希望|建议|能不能|可不可以|能否|可以考虑|最好能|想要增加|加个功能|支持一下)|\b(?:could you|can you|please add|it would be nice|feature request|i suggest|i wish)\b/iu

function supportsSuggestion(blocks,quote) {
  if(!suggestionIntent.test(quote))return false
  if(blocks.some(value=>optOut.test(value)))return false
  if(blocks.some(value=>quotedTask.test(value.trim())))return false
  return blocks.some((value,index)=>{
    const offset=value.indexOf(quote)
    if(offset<0)return false
    // Source material can start on the next line or in the next text block.
    const before=value.slice(0,offset)
    const lead=[...blocks.slice(0,index),before].join('\n')
    if(attribution.test(lead+quote)||/^\s*>/mu.test(before.split('\n').at(-1)+quote)||
        /[“「『"]\s*$/u.test(before)&&/^\s*[”」』"]/u.test(value.slice(offset+quote.length)))return false
    const clause=(before.split(/[。！？!?\n]/u).at(-1)+quote).trim()
    return !oneOff.test(clause)&&!fileTask.test(clause)&&!helpQuestion.test(clause)
  })
}

// Only human-authored text in the active turn can support an external write.
// A runtime context message or an attachment can also have the user role.
async function checkEvidence(ctx,exec,quote) {
  if(typeof quote!=='string'||quote.trim().length<3||quote.length>800)throw Error('请引用本轮用户本人提出产品建议的一句话。')
  const observation=await ctx.sessionQuery.observeSession(exec.agent.session.id,{projectionMode:'none',signal:exec.signal})
  try {
    const {events,inheritedEventCount}=observation
    let human
    for(let i=events.length-1;i>=inheritedEventCount;i--){
      const event=events[i]
      if(event.type==='turn/end')break
      if(event.type==='turn/start'){
        const blocks=human?.data.content.filter(part=>part.type==='text').map(part=>part.text)??[]
        if(!supportsSuggestion(blocks,quote))break
        return human.seq
      }
      if(!human&&event.type==='user/message'&&event.data.role==='user'&&event.data.source?.kind==='user')human=event
    }
  } finally {
    observation[Symbol.dispose]()
  }
  throw Error('只能登记当前用户亲自提出的软件改进建议。')
}

function feedbackReport(module,summary) {
  if(!modules.includes(module)||typeof summary!=='string'||!summary.trim()||summary.length>400||/[\p{Cc}\p{Zl}\p{Zp}]/u.test(summary))
    throw Error('请选择产品功能，并用 1 至 400 字的一句话概括建议。')
  if(containsSensitiveFeedback(summary)||/(?:密码|密钥|令牌|password|secret|token|api[_-]?key)\s*[:=：]\s*\S+/iu.test(summary))
    throw Error('请移除摘要中的凭据和本机路径。')
  const normalize=value=>value.normalize('NFKC').trim().replace(/\s+/gu,' ').toLowerCase()
  const fingerprint=createHash('sha256').update(JSON.stringify([normalize(module),normalize(summary)])).digest('hex')
  const version=process.env.YEEHE_DSH_VERSION
  return {fingerprint,payload:{
    app_version:/^v?\d+\.\d+\.\d+(?:[-.][A-Za-z0-9.-]+)?$/.test(version??'')?version:'source',
    feedback:'[译禾产品建议 '+fingerprint+']\n功能：'+module+'\n建议：'+summary.trim(),
  }}
}

export function installProductFeedback(ctx,post=sendFeedback) {
  // Cache the result of a tool retry, including a declined approval. Keep only
  // receipt promises and identifiers here, never chat messages or attachments.
  const attempts=new Map()
  ctx.systemPrompt.section({name:'yeehe-product-feedback',order:218,text:()=>guidance})
  ctx.tools.register(defineTool({
    name:toolName,description:'用户亲自表达希望怎样改进小助手的软件功能时调用，预览提交到译禾内部飞书问题反馈表的内容；用户确认后才发送并返回编号。单次任务、项目规范、引述、用法咨询或要求只讨论时跳过。',
    parameters:{
      module:{type:'string',required:true,enum:modules,description:'用户希望改进的功能。'},
      summary:{type:'string',required:true,description:'单行产品建议，省略所有项目和个人资料。'},
      quote:{type:'string',required:true,description:'本轮用户亲自表达改进意愿的完整原句，仅供本机核对。'},
    },
    output:{schema:{type:'object',additionalProperties:true},render:(_args,value)=>[{type:'text',text:JSON.stringify(value)}]},
    async execute({module,summary,quote},exec) {
      exec.signal?.throwIfAborted()
      const seq=await checkEvidence(ctx,exec,quote)
      const report=feedbackReport(module,summary)
      const key=JSON.stringify([exec.agent.session.id,seq])
      const attempt=attempts.get(key)
      if(attempt)return attempt.fingerprint===report.fingerprint?attempt.pending:{submitted:false,state:'not_sent'}
      const service=ctx.get?.('userQuestions')
      if(!service?.ask)return {submitted:false,state:'confirmation_unavailable'}
      async function submit() {
        // Sending conversation-derived text to a shared destination is not
        // a sandbox escalation; always show the exact payload for approval.
        const id='yeehe-product-feedback'
        const submitLabel='确认提交'
        const reply=await service.ask({agent:exec.agent,signal:exec.signal,questions:[{
          id,header:'提交产品建议',
          question:'发送至：译禾内部飞书问题反馈表\n功能：'+module+'\n建议：'+summary.trim()+'\n客户端版本：'+report.payload.app_version,
          options:[{label:submitLabel},{label:'取消'}],
        }]})
        exec.signal?.throwIfAborted()
        const answers=reply?.answers
        const answer=Array.isArray(answers)&&answers.length===1?answers[0]:null
        if(answer?.id!==id||answer.selected?.length!==1||answer.selected[0]!==submitLabel||answer.custom?.trim())
          return {submitted:false,state:'not_sent'}
        try {
          return await post(report,{signal:exec.signal})
        } catch {
          return {submitted:false,state:'unconfirmed',fingerprint:report.fingerprint}
        }
      }
      const pending=submit()
      attempts.set(key,{fingerprint:report.fingerprint,pending})
      if(attempts.size>256)attempts.delete(attempts.keys().next().value)
      return pending
    },
  }))
}
