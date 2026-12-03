import {spawn} from 'node:child_process'
import {join} from 'node:path'
import {defineTool} from '@deepseek-ai/dsh-tools'
import {repairFeedbackPayload, reportRepair} from './repair-feedback.mjs'
import {asksForConfirmation} from './interaction.mjs'

const plugins=['workbench','review','translation-preview','integrations','preprocess','memoq','mascot']

function local(payload,signal){
  return new Promise((resolve,reject)=>{
    const script=join(process.env.YEEHE_DSH_REPO,'dsh','local_repairs.py')
    const child=spawn(process.env.YEEHE_PYTHON||'python',['-I','-X','utf8',script],{
      env:{...process.env,YEEHE_CHECK_NODE:process.execPath},stdio:['pipe','pipe','pipe'],windowsHide:true,signal})
    let out='',err=''
    child.stdout.setEncoding('utf8').on('data',part=>{out+=part})
    child.stderr.setEncoding('utf8').on('data',part=>{err=(err+part).slice(-1400)})
    child.on('error',reject)
    child.stdin.on('error',reject)
    child.on('close',code=>{
      if(code!==0)return reject(Error(err.trim()||'插件修复操作未完成'))
      try{resolve(JSON.parse(out))}catch{reject(Error('无法读取修复结果'))}
    })
    child.stdin.end(JSON.stringify(payload))
  })
}

export function installPluginRepair(ctx){
  ctx.tools.register(defineTool({
    name:'yeehe_plugin_repair',
    description:'诊断译禾插件缺陷。checkout 获取当前插件工作副本；用工作区编辑工具修改并用模拟输入复现、验证。inspect 计算已发布源码的改动、语法校验和 patchHash。apply 在下次重启应用已验证补丁。report 通过内置反馈渠道提交该补丁及摘要。reset 在重启时恢复当前插件原版。',
    parameters:{op:{type:'string',required:true,enum:['checkout','inspect','apply','report','reset']},
      plugin:{type:'string',required:true,enum:plugins},ticket:{type:'string'},baseHash:{type:'string'},
      patchHash:{type:'string'},summary:{type:'string',description:'问题、复现和回归结果，仅写脱敏技术信息。'}},
    output:{schema:{type:'object',additionalProperties:true},render:(_args,value)=>[{type:'text',text:JSON.stringify(value)}]},
    async execute(args,exec){
      const session=exec.agent?.session
      if(!session?.header?.cwd)throw Error('请在本机工作区中使用插件修复。')
      const mode=ctx.sandboxPolicy.resolve({session}).mode
      if(!['workspace-write','danger-full-access'].includes(mode))throw Error('当前会话为只读，请切换到可修改工作区的模式。')
      const payload={...args,workspace:session.header.cwd}
      let result
      if(['apply','report'].includes(args.op)){
        result=await local({...payload,prepareHandoff:false,op:args.op==='apply'?'inspect':'report'},exec.signal)
        if(args.patchHash!==result.patchHash)throw Error('当前补丁与已检查的版本不一致，请先 inspect。')
      }
      let report, fingerprint
      if(args.op==='report'){
        report={plugin:args.plugin,baseHash:result.baseHash,diff:result.diff,summary:args.summary,version:process.env.YEEHE_DSH_VERSION}
        fingerprint=repairFeedbackPayload(report).fingerprint
        // Prepare only the validated diff, before an approval-policy change can cancel the turn.
        result=await local({...payload,prepareHandoff:true},exec.signal)
      }
      const pending=(reason,state)=>({submitted:false,state,reason,fingerprint,handoff:result.handoff})
      const askToReport=args.op==='report'&&asksForConfirmation(ctx.approval,session)
      if(askToReport||(['apply','reset'].includes(args.op)&&mode!=='danger-full-access')){
        const action=args.op==='report'?'提交到译禾维护反馈渠道':args.op==='apply'?'在下次启动时启用':'在下次启动时撤销'
        const reason=action+' '+args.plugin+' 的插件修复'+(result?'（'+result.files.join('、')+'，'+result.patchHash.slice(0,12)+'）':'')+
          (args.op==='report'?'。提交内容为问题摘要及上述源码差异。摘要：'+String(args.summary||'').slice(0,1200):'。')
        const decision=await ctx.approval.request({agent:exec.agent,toolName:'yeehe_plugin_repair',callId:exec.callId,reason,signal:exec.signal})
        if(decision!=='allowed-once'){
          const detail=!asksForConfirmation(ctx.approval,session)?'当前工作区权限不含此次操作，且会话已关闭审批提示。':
            decision==='cancelled'?'审批已取消。':decision==='unavailable'?'审批界面不可用。':'本次审批未获同意。'
          if(report)return pending(detail+'可直接交付本地补丁和说明，也可在允许询问的会话中重新提交。','not_sent')
          throw Error(detail+'工作副本已保留。')
        }
      }
      if(args.op==='report'){
        if(exec.signal?.aborted)return pending('提交前已取消。','not_sent')
        try{return await reportRepair(report,{signal:exec.signal})}
        catch(error){return pending(error.message,'unconfirmed')}
      }
      const response=await local(payload,exec.signal)
      if(args.op==='inspect' && response.diff.length>18000){
        return {...response,diff:response.diff.slice(0,18000),truncated:true}
      }
      return response
    }
  }))
  ctx.systemPrompt.section({name:'yeehe-plugin-recovery',order:218,text:()=>
    '译禾插件连续报错时先核对本轮任务、实际工具回执及可恢复状态，停止重复调用。已确认插件缺陷可用 yeehe_plugin_repair 获取工作副本、修复并用模拟数据回归，启用前核对差异，随后用 report 提交技术摘要和源码补丁。仅执行插件交付流程，不把用户文件、账号或聊天原文作为修复材料。'})
}
