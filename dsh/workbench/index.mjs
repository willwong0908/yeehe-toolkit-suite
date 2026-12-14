import {saveDelivery,deliveryFiles,getProject, requireProject, projectAction, beginRemoval, endRemoval, saveExecutionModel} from './projects.mjs'
import {batchTracing,batchFailureReason} from './batch-trace.mjs'
import {recoverBatch} from './batch-recovery.mjs'
import {requestExecutionJson,validateExecutionSelection} from './execution-model.mjs'
import {createManagedModels,gatewayHoldCodes,managedProvider,gatewayRequest,managedModelOrigin} from './managed-models.mjs'
import {legacyRoute} from './legacy-route.mjs'
import {companyAccount} from './company-account.mjs'
import {installModelScopes,pinProjectModel,projectModel} from './scoped-models.mjs'
import {taskMonitor,taskDelivery} from './task-delivery.mjs'
import {createActivity} from './activity.mjs'
import {installOfficePreviewRetention} from './office-preview-retention.mjs'
import {sidebarInstalls} from './sidebar-installs.mjs'
import {installHelp} from './help.mjs'
import {skillToolActivation} from './skill-tools.mjs'
import {sendFeedback} from './repair-feedback.mjs'
import {installIncidents} from './plugin-incidents.mjs'
import {installPluginRepair} from './plugin-repair.mjs'
import {installProductFeedback} from './product-feedback.mjs'
import {confirmAction} from './interaction.mjs'
import {createHash} from 'node:crypto'
import {mkdir} from 'node:fs/promises'
import {dirname,join} from 'node:path'
import {bindPreview,createPreviewFolder,installPreviewModel,isPreviewDirectory,previewProject,previewProjects} from './translation-preview.mjs'
const languageOptions=["简体中文","繁体中文","英语","日语","韩语","法语","德语","西班牙语","葡萄牙语","葡萄牙语（巴西）","葡萄牙语（葡萄牙）","意大利语","俄语","阿拉伯语","泰语","越南语","印尼语","土耳其语","波兰语","荷兰语","瑞典语","挪威语","丹麦语","芬兰语","捷克语","匈牙利语","罗马尼亚语","希腊语","希伯来语","乌克兰语"]
export {getProject, requireProject}
export const name = 'yeehe-workbench'
export const inject = ['llm','settings','credentials','agents','tools','systemPrompt','sessionProjections','sessionQuery','approval','sandboxPolicy']
export function apply(ctx) {
  installOfficePreviewRetention(ctx)
  const skillTools=skillToolActivation(ctx)
  const maintenance=skillTools('yeehe-desktop-maintenance',[
    'yeehe_plugin_incident','yeehe_plugin_repair','yeehe_product_feedback','yeehe_sidebar_plugin',
  ])
  let receiveSlots
  ctx.inject(['profileContext','pluginManager'], scope => {
    const receive = sidebarInstalls(scope,maintenance)
    receiveSlots = receive
    scope.effect(() => () => { if (receiveSlots === receive) receiveSlots = undefined })
  })
  const traced = batchTracing(ctx)
  const account=companyAccount(ctx.credentials)
  async function postFeedback(url,options) {
    const token=await account.read()
    if(!token)throw Error('请先登录公司账号。')
    return gatewayRequest(url,{...options,headers:{...options.headers,Authorization:'Bearer '+token}})
  }
  const submit=(report,options)=>sendFeedback(report,{...options,fetchImpl:postFeedback})
  installIncidents(ctx,submit,maintenance)
  const registerHelp = installHelp(ctx,skillTools('yeehe-desktop-help',['yeehe_help']))
  installProductFeedback(ctx,submit,maintenance)
  registerHelp('产品建议', '在通用对话或项目对话中直接说出希望小助手怎么改。',
    '例如「希望审校报告支持按问题类型排序」。小助手将功能名称和建议摘要提交到维护团队的反馈清单。发送前会显示飞书反馈表和实际摘要，确认后才提交，与会话审批模式无关。在对话中查看反馈记录编号。', {inGeneralChat:true})
  ctx.inject(['sandboxPolicy','approval'],host=>installPluginRepair(host,maintenance,postFeedback))
  const monitor=taskMonitor(ctx)
  const activity=createActivity()
  ctx.on('dispose',activity.dispose)
  installPreviewModel(ctx)
  ctx.inject(['sessionController','agentDefaultModel'],host=>{
    host.effect(()=>installModelScopes(host.sessionController,host.agentDefaultModel),'分区模型选择')
  })
  ctx.on('agent/created',({agent})=>{
    const project=getProject(agent.id)
    if(project) pinProjectModel(ctx,agent,project.module)
  },{global:true})
  const auth=process.env.YEEHE_TRANSLATION_PREVIEW==='1'?async()=>({configured:true}):account.auth
  async function requireAccount() {
    if (!(await auth()).configured) throw Error('请先登录公司账号。')
  }
  const managed=createManagedModels({readSession:account.read})
  function modelPurpose(module){
    if(module==='translate')return 'translation'
    if(module==='review')return 'review'
    throw Error('当前分区不支持托管模型。')
  }
  const cleaners=new Map(), removing=new Set()
  const registerCleaner=(module,cleaner)=>{
    if(cleaners.has(module))throw Error('重复注册项目清理器：'+module)
    cleaners.set(module,cleaner)
    return ()=>{if(cleaners.get(module)===cleaner)cleaners.delete(module)}
  }
  async function remove(host,args) {
    const {sessionId:id,module}=args
    if(removing.has(id))throw Error('正在删除项目，请稍候。')
    const cleaner=cleaners.get(module)
    if(module!=='translate'&&!cleaner)throw Error('此功能尚未就绪，请重试。')
    removing.add(id)
    let acquired=false, changesStarted=false
    try{
      const p=beginRemoval(id,module);acquired=true
      if(ctx.agents.get(id)?.status==='running'||await cleaner?.isBusy(p))throw Error('项目中仍有工作在运行，请结束后删除。')
      // The official archive admission verifies activity again under its own lock.
      await host.workspaceController.archiveSession({sessionId:id,stopActivity:false})
      changesStarted=true
      if(cleaner)await cleaner.remove(p)
      if(module==='review'){
        await host.get('yeeheFileIntake')?.removeSessionFiles(id)
        await host.get('yeeheTranslationPreview')?.removeReviewAttachments(id)
      }
      endRemoval(id,true)
      return {removed:true}
    }catch(e){if(acquired&&!changesStarted)endRemoval(id,false);throw e}finally{removing.delete(id)}
  }
  ctx.provide('yeeheWorkbench', {getProject, requireProject, languageOptions, requireKey:requireAccount, registerCleaner, registerHelp, skillTools, isPreviewDirectory, projectModel:(id,module)=>projectModel(ctx,id,module),
    shouldPauseForGatewayError:error=>gatewayHoldCodes.has(error?.code),
    confirmAction:(exec,question,options)=>confirmAction(ctx,exec,question,options),
    executionJson:async(route,id,messages,purpose,signal,batch,trace)=>{
      const kind=purpose==='yeehe-review'?'review':'translation'
      const generate=async (input,logicalId)=>{
        if(route.provider!==managedProvider)return traced(route,trace,kind,purpose,()=>requestExecutionJson(ctx.llm,route,id,input,purpose,signal))
        const module=purpose==='yeehe-translation'?'translate':purpose==='yeehe-review'?'review':undefined
        const project=requireProject(id,module)
        if(project.resources.executionModel?.provider!==managedProvider || project.resources.executionModel.model!==route.model)
          throw Error('项目的执行模型已更改，请重新发起任务。')
        const checkpointed=batch?.partialReview === true || batch?.partialTranslation === true
        return managed.generate(route.model,modelPurpose(module),input,signal,logicalId,{...route,checkpointed})
      }
      const module=purpose==='yeehe-review'?'review':'translate'
      const format=async input=>{
        const chat=await projectModel(ctx,id,module)
        return traced(chat,trace,kind,'yeehe-format-recovery',()=>requestExecutionJson(ctx.llm,chat,id,input,'yeehe-format-recovery',signal))
      }
      function recordFailure(reason) {
        if (route.provider!=='yeehe-auto' || !trace?.requestId) return
        const {requestId,runId,batchNo}=trace
        ctx.logger.warn(JSON.stringify({event:'auto_batch_failed',runId,batchNo,requestId,reason}))
        // A diagnostic receipt is best-effort and never delays or retries inference.
        void account.read().then(async token=>{
          if (!token) return
          const res=await gatewayRequest(managedModelOrigin+'/v1/batch-failure',{
            method:'POST', headers:{Authorization:'Bearer '+token,'Content-Type':'application/json'},
            signal:AbortSignal.timeout(5000),body:JSON.stringify({requestId,reason})})
          if (!res.ok) throw Error()
        }).catch(()=>ctx.logger.warn('批次诊断回执未确认 '+requestId))
      }
      try {
        const result=await (batch ? recoverBatch({messages,batch,generate,format,signal}) : generate(messages))
        if((batch?.partialReview || batch?.partialTranslation) && result.partialReason) {
          const reason={truncated:'output_limit',unconfirmed:'request_failed',incomplete:'missing_items',settled:'incomplete'}[result.partialReason]
          if(reason)recordFailure(reason)
        }
        return result
      } catch(error) {
        recordFailure(batchFailureReason(error))
        throw error
      }
    }, legacyRoute:async selection=>{
      const route=await legacyRoute(ctx,selection)
      if(selection.provider==='yeehe-auto')route.accountId=(await auth()).accountId
      return route
    },
    taskDelivery:(project,title)=>taskDelivery(ctx,project,title,undefined,monitor,saveDelivery),
    isTaskRunning:()=>activity.running, onTaskActivity:activity.subscribe,
    duringTask:activity.during, recordTask(sessionId,module,task) {
    const result=projectAction('record',{...task,sessionId,module})
    activity.set(JSON.stringify([sessionId,module,task.id]),task.status==='running')
    return result
  }})
  ctx.inject(['connection','sessions','sessionPersistence','workspaceController'], host => {
    host.connection.fetch.register({
      path:'/api/yeehe/workbench', methods:['POST'], requestBody:'buffered',
      async fetch(request) {
        const msg = await request.json().catch(() => null)
        if (msg?.type !== 'client-request' || typeof msg.rpcId !== 'string' || msg.method !== 'yeehe/workbench' ||
          !msg.payload || typeof msg.payload !== 'object') return new Response('Invalid request',{status:400})
        const reply = result => Response.json({type:'server-response',rpcId:msg.rpcId,result})
        try {
          const {op,...args} = msg.payload
          if(op==='sidebarSlots') { if (!receiveSlots) throw Error('插件服务尚未就绪'); await receiveSlots(args); return reply({ok:true,value:true}) }
          if(op==='taskView' && typeof args.sessionId==='string')
            return reply({ok:true,value:await monitor.read(args.sessionId,args.revision,request.signal)})
          if(op==='activity')return reply({ok:true,value:await activity.read(args.revision,request.signal)})
          if (op === 'translationPreview') return reply({ok:true,value:previewProject()})
          if (op === 'translationPreviewProjects') return reply({ok:true,value:previewProjects()})
          if (op === 'createTranslationPreviewFolder') return reply({ok:true,value:createPreviewFolder(args.name)})
          if (op === 'bindTranslationPreview') return reply({ok:true,value:await bindPreview(host,args.sessionId)})
          if (op === 'login') return reply({ok:true,value:await account.login(args.username,args.password)})
          if (op === 'auth') return reply({ok:true,value:await auth()})
          if (op === 'overview') {
            const account=await auth()
            const projects=projectAction('list',{})
            return reply({ok:true,value:{auth:account,languageOptions,projects:account.configured?projects:[],
              ...(account.configured?{}:{projectSessionIds:projects.map(p=>p.sessionId)})}})
          }
          await requireAccount()
          if(op==='deliveryFiles')return reply({ok:true,value:deliveryFiles(args.sessionId)})
          if(op==='managedModels')return reply({ok:true,value:await managed.list(modelPurpose(requireProject(args.sessionId,args.module).module))})
          if(op==='setExecutionModel'){
            const projectModule=requireProject(args.sessionId,args.module).module
            const managedSelection=args.selection?.provider===managedProvider
            if(managedSelection && !(await managed.list(modelPurpose(projectModule))).includes(args.selection.model))
              throw Error('此模型已停用，请重新选择。')
            const route=managedSelection?{provider:managedProvider,model:args.selection.model}:await validateExecutionSelection(ctx.llm,args.selection)
            const previous=requireProject(args.sessionId,args.module).resources.executionModel
            const project=saveExecutionModel(args.sessionId,args.module,route)
            if(JSON.stringify(previous??null)!==JSON.stringify(route))
              await ctx.parallel('yeehe/execution-model-changed',project)
            return reply({ok:true,value:project})
          }
          if(op==='groupFolder'){
            if(typeof args.groupId!=='string'||!/^oc_[a-z0-9]+$/i.test(args.groupId))throw Error('请选择有效的飞书群')
            const label=String(args.name||'').replace(/[<>:"/\\|?*\x00-\x1f]/g,' ').trim().slice(0,64).replace(/[. ]+$/,'')
            const path=join(dirname(process.env.DSH_HOME),'飞书工作区',createHash('sha256').update(args.groupId).digest('hex').slice(0,24),'群聊 · '+(label||'文件传输'))
            await mkdir(path,{recursive:true})
            return reply({ok:true,value:path})
          }
          if(op==='remove')return reply({ok:true,value:await remove(host,args)})
          let cwd
          if (op === 'bind') {
            if (typeof args.sessionId !== 'string') throw Error('请选择 DSH 会话')
            const header = host.sessions.get(args.sessionId)?.header ?? (await host.sessionPersistence.stat(args.sessionId))?.header
            if (!header?.cwd) throw Error('工作区会话尚未就绪，请重试。')
            cwd = header.cwd
            const agent=ctx.agents.get(args.sessionId)
            if (!agent) throw Error('项目对话尚未就绪，请重试。')
            const project=projectAction(op,args,cwd)
            if(project.sessionId===args.sessionId) pinProjectModel(ctx,agent,project.module)
            return reply({ok:true,value:project})
          }
          return reply({ok:true,value:projectAction(op,args,cwd)})
        } catch (error) { return reply({ok:false,error:{code:'yeehe/workbench',message:error.message,details:{}}}) }
      },
    })
  })
}
