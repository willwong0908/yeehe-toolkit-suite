import { spawn } from 'node:child_process'
import { existsSync, realpathSync } from 'node:fs'
import { readFile } from 'node:fs/promises'
import { basename, dirname, isAbsolute, relative, resolve, sep } from 'node:path'
import { fileURLToPath } from 'node:url'
import { defineTool } from '@deepseek-ai/dsh-tools'
import { BUNDLED_SKILL_RANK } from '@deepseek-ai/dsh-skill'
import {officeInputs} from './office-inputs.mjs'

export const name = 'yeehe-preprocess'
export const inject = ['tools', 'skills', 'sandboxPolicy', 'llm', 'yeeheWorkbench']

const backendPath = fileURLToPath(new URL('./backend.py', import.meta.url))
const skillPath = fileURLToPath(new URL('./skills/yeehe-preprocess/SKILL.md', import.meta.url))
const taskId = { type: 'string', required: true, description: '此会话内预览生成的任务 ID。' }
const scope = { type: 'string', required: true, description: '本次术语收录与排除范围。' }
const fileInput = {type:'string',required:true,description:'聊天 fileId、唯一附件名或工作区相对路径。'}
const fields = {type:'array',items:{type:'string'},description:'对 JSON 或 XML 选择 read_rows 实际返回的正文路径。'}
const tableInput = name => /\.(xlsx|xlsm|xls|ods|csv|tsv|psv)$/i.test(name)
const operations = {
  read_rows: {description:'分页读取预处理文档、结构化字段、转换后的 Office 文件；可兼容旧表格调用。offset、columnOffset、cellOffset 从 0 起。',parameters:{
    file:fileInput,sheet:{type:'string'},fields,fieldOffset:{type:'integer'},fieldPrefix:{type:'string'},offset:{type:'integer'},limit:{type:'integer'},columnOffset:{type:'integer'},cellOffset:{type:'integer'}}},
  preview: {
    description: '按指定范围创建术语提取草稿，返回真实样例及本项目设置。',
    parameters: {
      file: fileInput, fields,
      sheet: { type: 'string', description: '工作表名。' },
      headerRow:{type:'integer',description:'物理表头行，无表头为 0。'},dataStartRow:{type:'integer',description:'正文首行，从 1 开始。'},
      fullSample: {type:'boolean', description:'开头样例不足以确定范围时，通读选定列抽取差异样例。仅返回最多六条。'},
      column: { type: 'string', description: '源文列的 Excel 字母，如 B。' },
    },
  },
  confirm: { description: '展示本次收录与排除范围，由当前会话用户确认后才能开始全量提取。导出前必须复核已提取术语的价值、范围和分类。', parameters: { taskId, scope } },
  batch: {
    description: '读取待判断的原文、代表行号及可用的语境。occurrences 表示相同内容和语境覆盖的原始行数。',
    parameters: { taskId, offset: { type: 'integer' }, limit: { type: 'integer', description: '每页最多 50 行。' } },
  },
  commit: {
    description: '提交刚读取的整页。每个术语必须在标记的原文行中出现，整页无术语时提交空列表。',
    parameters: {
      taskId, offset: { type: 'integer', required: true },
      terms: {
        type: 'array', required: true, items: {
          type: 'object', additionalProperties: false,
          properties: {
            term: { type: 'string', required: true },
            row: { type: 'integer', required: true },
            category: { type: 'string' },
          },
        },
      },
    },
  },
  status: {
    description: '显示当前会话的任务状态、已确认范围及处理进度。省略任务 ID 可恢复最近的任务。',
    parameters: { taskId: { type: 'string', description: '当前会话中的任务 ID，可省略。' } },
  },
  finish: { description: '核对源文行覆盖后导出 Excel，返回工作区中的结果路径。', parameters: { taskId } },
}

operations.review_step = {description:'用本项目选择的模型核对一批原文和初提结果。以返回的 review.checked 作为下一次 cursor，直至 finished。中断可恢复。',parameters:{taskId,cursor:{type:'integer',required:true}}}
operations.advance = {
  description: '提交本批并直接领取下一批；最后一批进入 reviewing，随后使用 review_step 复核并导出。',
  parameters: {...operations.commit.parameters, limit: {type:'integer',description:'下一批行数，最多 50 行。'}},
}
const textParam = {type:'string'}
const strings = {type:'array',items:{type:'string'}}
operations.resourceCatalog = {description:'选择预处理项目的 memoQ 术语库。',parameters:{kind:textParam}}
operations.inspect_source = {description:'列出待处理文件和项目设置。只需目录时返回清单；指定 . 扫描项目目录。',parameters:{path:textParam,includeHeaders:{type:'boolean'}}}
operations.tag_library = {description:'查看当前项目内置和已学习的 Tag 正则。',parameters:{}}
operations.tag_learn = {description:'用当前任务的原文行验证新 Tag 表达式，验证通过后仅保存在本项目。',
  parameters:{taskId,name:{...textParam,required:true},pattern:{...textParam,required:true},elementType:{...textParam,required:true},
    examples:{type:'array',required:true,items:{type:'object',additionalProperties:false,properties:{row:{type:'integer',required:true},text:{type:'string',required:true}}}}}}
operations.classic_start = {description:'按工作表、正文起始行和列字母启动多文件批处理，支持术语、非译或联合提取。',parameters:{
  path:{...textParam,description:'未附文件时使用项目文件夹。'},headers:strings,language:textParam,mode:textParam,scope:textParam,termBaseIds:strings,
  files:{type:'array',items:{type:'object',additionalProperties:false,properties:{path:{...textParam,required:true},fields,headers:strings,sheets:{type:'object',additionalProperties:true},layouts:{type:'object',description:'按表名填 {headerRow,dataStartRow,columns:[列字母]}。',additionalProperties:true}}}}}}
for (const [op, description] of Object.entries({classic_status:'查看批处理进度。',classic_stop:'停止并保存进度。',classic_resume:'继续上一次中断的批处理。',classic_open:'打开批处理导出的 Excel。'})) {
  operations[op] = {description,parameters:{}}
}

operations.history = {description:'恢复本会话已确认及已导出的历史任务。',parameters:{}}
operations.open_result = {description:'打开本次导出的 Excel。',parameters:{taskId}}
operations.classic_status.parameters = {job:{type:'string'}}
operations.classic_open.parameters = {job:{type:'string'}}
operations.classic_stop.parameters = {job:{type:'string'}}

async function requireDeepSeekKey(ctx, sessionId, needSecret = false) {
  await ctx.yeeheWorkbench.requireKey()
  if (needSecret) {
    const selected = await ctx.yeeheWorkbench.projectModel(sessionId,'preprocess')
    return ctx.yeeheWorkbench.legacyRoute(await ctx.llm.resolveCallConfig(selected))
  }
}

const activeCalls = new Map()
function runBackend(op, args, sessionId, workspace, signal, identity, attachments) {
  if (!Object.hasOwn(operations, op)) throw new Error('未知的预处理操作。')
  activeCalls.set(sessionId,(activeCalls.get(sessionId)||0)+1)
  return Promise.resolve().then(()=>invokeBackend(op,args,sessionId,workspace,signal,identity,attachments)).finally(()=>{
    const n=activeCalls.get(sessionId)-1
    if(n) activeCalls.set(sessionId,n)
    else activeCalls.delete(sessionId)
  })
}
function invokeBackend(op, args, sessionId, workspace, signal, identity, attachments) {
  if (!isAbsolute(workspace ?? '')) throw new Error('请先在 DSH 里选择工作区。')
  for (const key of Object.keys(args)) {
    if (!Object.hasOwn(operations[op].parameters, key)) throw new Error('预处理请求含有不支持的字段。')
  }
  const timeout = AbortSignal.timeout(300_000)
  const runSignal = signal ? AbortSignal.any([signal, timeout]) : timeout
  runSignal.throwIfAborted()
  return new Promise((resolve, reject) => {
    const env = {}
    for (const key of ['PATH', 'SystemRoot', 'WINDIR', 'TEMP', 'TMP', 'TMPDIR', 'LOCALAPPDATA',
      'APPDATA', 'USERPROFILE', 'HOME', 'XDG_DATA_HOME', 'DSH_HOME', 'YEEHE_DSH_REPO', 'LANG', 'LC_ALL']) {
      if (process.env[key] !== undefined) env[key] = process.env[key]
    }
    const child = spawn(process.env.YEEHE_PYTHON || 'python', ['-I', '-X', 'utf8', backendPath], {
      env, cwd: dirname(backendPath), windowsHide: true, stdio: ['pipe', 'pipe', 'pipe'], signal: runSignal,
    })
    const chunks = []
    let bytes = 0, err = ''
    child.stderr.setEncoding('utf8')
    child.stderr.on('data', part => { err = (err + part).slice(-1200) })
    child.on('error', error => {
      reject(error.code === 'ENOENT' ? new Error('未找到 Python，请安装 Python 和 openpyxl。') : error)
    })
    child.stdin.on('error', error => { if (error.code !== 'EPIPE') reject(error) })
    child.stdout.on('data', chunk => {
      bytes += chunk.length
      if (bytes > 8 * 1024 * 1024) {
        child.kill()
        reject(new Error('单次预处理响应过大，请减少每批行数。'))
      } else {
        chunks.push(chunk)
      }
    })
    child.once('close', code => {
      try {
        const reply = JSON.parse(Buffer.concat(chunks).toString('utf8'))
        if (reply.ok !== true) throw new Error(typeof reply.error === 'string' ? reply.error : '预处理操作失败。')
        if (code !== 0) throw new Error('预处理进程提前退出。')
        resolve(reply.data)
      } catch (error) {
        reject(error instanceof SyntaxError ? new Error(err.trim() ? ('预处理引擎未返回结果，请检查 Python 和 openpyxl。\n' + err.trim()) : '预处理引擎未返回结果，请检查 Python 和 openpyxl。') : error)
      }
    })
    child.stdin.end(JSON.stringify({ ...args, op, workspace, sessionId, _identity:identity, _attachments:attachments }), 'utf8')
  })
}

function historyTracking(ctx) {
  const known = new Map(), timers = new Map(), deliveries = new Map()
  function startDelivery(sessionId,workspace,id) {
    const key=sessionId+'/'+id
    if(known.get(key)?.startsWith('completed/'))return
    if(!deliveries.has(key)){
      const project=ctx.yeeheWorkbench.getProject?.(sessionId) || {sessionId,cwd:workspace,name:'文件预处理'}
      const delivery=ctx.yeeheWorkbench.taskDelivery?.(project,'文件预处理')
      if(delivery)deliveries.set(key,delivery)
    }
    return deliveries.get(key)
  }
  const running = new Map(), launching = new Set()
  const abort = new AbortController()
  ctx.on('dispose',()=>{abort.abort();for(const timer of timers.values())clearTimeout(timer)})
  ctx.on('session/event',async(session,event)=>{
    if(!['turn/end','sandbox/mode','model/selection'].includes(event.type))return
    const stopped=event.type==='turn/end'&&['aborted','cancelled','canceled','interrupted'].includes(event.data.reason?.kind)
    const readOnly=event.type==='sandbox/mode'&&ctx.sandboxPolicy.resolve({session}).mode==='read-only'
    if(!stopped&&!readOnly&&event.type!=='model/selection')return
    for(const [key,delivery] of deliveries){
      if(key.startsWith(session.id+'/')&&!key.startsWith(session.id+'/classic-')){
        delivery.finish('已暂停',[],'stopped')
        deliveries.delete(key)
      }
    }
    for(const launch of launching)if(launch.sessionId===session.id)launch.cancelled=true
    const job=running.get(session.id)
    if(job)await runBackend('classic_stop',{job:job.id},session.id,job.workspace,abort.signal)
  },{global:true})
  function record(sessionId,workspace,item) {
    const classic=Boolean(item.job)
    const rawId=item.job || item.taskId
    const key=sessionId+'/'+(classic?'classic-'+rawId:rawId)
    const delivery=deliveries.get(key)
    if(delivery){
      if(['finished','failed','stopped'].includes(item.status)){
        const done=item.status==='finished'
        delivery.finish(done?'提取结果已导出':item.status==='failed'?'提取失败':'已停止',
          done?[item.outputFile]:[],done?'completed':item.status==='failed'?'failed':'stopped')
        deliveries.delete(key)
      }else if(item.status==='reviewing'){
        delivery.update('正在复核交付内容',item.review?.checked,item.review?.planned)
      }else if(classic){
        delivery.update(item.message||'正在批量提取',item.progress,item.total)
      }else if(Number.isInteger(item.offset)){
        delivery.update('正在提取',item.offset,item.total)
      }
    }
    const status=({confirmed:'pending',reviewing:'running',running:'running',finished:'completed',failed:'failed',stopped:'interrupted'})[item.status]
    if (!rawId || !status) return
    const id=classic?'classic-'+rawId:rawId
    const title=(classic?'批量提取':'术语提取')+(item.file?' · '+item.file:'')
    const signature=status+'/'+title
    if(known.get(key)!==signature){
      ctx.yeeheWorkbench.recordTask(sessionId,'preprocess',{id,title,status,report:status==='completed'||status==='failed'||status==='interrupted'})
      known.set(key,signature)
    }
    if (!classic || abort.signal.aborted) return
    if (status!=='running') {
      if(running.get(sessionId)?.id===rawId)running.delete(sessionId)
      clearTimeout(timers.get(key))
      timers.delete(key)
      return
    }
    running.set(sessionId,{id:rawId,workspace})
    if (!timers.has(key)) {
      const check=async()=>{
        try{
          const project=await ctx.yeeheWorkbench.requireProject(sessionId,'preprocess')
          const result=await runBackend('classic_status',{job:rawId},sessionId,project.cwd,abort.signal)
          timers.delete(key)
          record(sessionId,workspace,result)
        } catch {
          timers.delete(key)
          if (!abort.signal.aborted && ctx.yeeheWorkbench.getProject(sessionId)?.module==='preprocess'){
            timers.set(key,setTimeout(check,12000).unref())
          }
        }
      }
      timers.set(key,setTimeout(check,4000).unref())
    }
  }
  return async (op,args,sessionId,workspace,signal,identity,attachments)=>{
    // Finish the short launcher handshake even if the turn stops, so the
    // detached worker has a known job ID that can be cancelled precisely.
    const starting=op==='classic_start'||op==='classic_resume'
    signal?.throwIfAborted()
    const launch=starting?{sessionId,cancelled:false}:null
    if(launch)launching.add(launch)
    const interactive=['confirm','batch','advance','commit','finish','review_step'].includes(op)&&args.taskId
    const delivery=interactive?startDelivery(sessionId,workspace,args.taskId):null
    if(op==='confirm')delivery?.update('正在准备提取')
    if(op==='finish')delivery?.update('正在整理提取结果')
    try{
      attachments = await officeInputs(ctx.get('officeKit'),op,args,sessionId,workspace,signal,attachments,
        opts=>runBackend('inspect_source',opts,sessionId,workspace,signal,identity,attachments))
      const value=await runBackend(op,args,sessionId,workspace,launch?undefined:signal,identity,attachments)
      if(starting&&value.job)startDelivery(sessionId,workspace,'classic-'+value.job)
      for(const item of (op==='history'?value.items:[value]))record(sessionId,workspace,item)
      if(launch && value.status==='running' && (signal?.aborted||launch.cancelled)){
        const result=await runBackend('classic_stop',{job:value.job},sessionId,workspace)
        signal?.throwIfAborted()
        return result
      }
      return value
    }catch(error){
      if(delivery){
        delivery.finish(signal?.aborted?'已停止':'本批未完成',[],'stopped')
        deliveries.delete(sessionId+'/'+args.taskId)
      }
      throw error
    }finally{if(launch)launching.delete(launch)}
  }
}

async function agentOperation(ctx, op, args, exec, trackedBackend) {
  const session = exec.agent?.session
  if (!session?.id) throw new Error('请从当前项目会话调用此工具。')
  const project=await ctx.yeeheWorkbench.requireProject(session.id, 'preprocess')
  const settings=project?.resources||{}
  const preferences={mode:settings.extractionMode||'term', language:settings.sourceLanguage||'自动检测',
    termBaseIds:JSON.parse(settings.remoteTB||'[]').map(row=>row.id)}
  if(op==='inspect_source') args={includeHeaders:false,...args}
  const needsInputs=['inspect_source','read_rows','preview','classic_start'].includes(op)
  const files=needsInputs?(ctx.get('yeeheTranslationPreview')?.preprocessAttachments?.(session.id)||[]):[]
  const projectFile=value=>{
    if(typeof value!=='string'||!value.trim()||isAbsolute(value)||value.split(/[\\/]/).includes('..'))return null
    const path=resolve(project.cwd,value)
    const child=relative(project.cwd,path)
    if(!child||child==='..'||child.startsWith('..'+sep)||isAbsolute(child))return null
    try{return existsSync(path)?realpathSync(path):null}catch{return null}
  }
  const sameFile=(left,right)=>{try{return !!left&&!!right&&realpathSync(left)===realpathSync(right)}catch{return false}}
  const resolveFile=value=>{
    const byId=files.find(f=>f.id===value)
    if(byId)return byId.id
    const named=files.filter(f=>f.name===value||f.name===basename(String(value)))
    if(named.length>1)throw Error('同名附件有多个，请用 inspect_source 返回的 fileId。')
    if(named.length===1){
      const disk=projectFile(value)
      if(disk&&!sameFile(named[0].path,disk))
        throw Error('「'+basename(String(value))+'」同时对应聊天附件和项目内另一份文件。请用 fileId 指定聊天附件，或用能区分的项目路径指定工作区文件。')
      return named[0].id
    }
    return value
  }
  if(args.file)args={...args,file:resolveFile(args.file)}
  if(args.path)args={...args,path:resolveFile(args.path)}
  if(args.files)args={...args,files:args.files.map(f=>({...f,path:resolveFile(f.path)}))}
  const label=value=>files.find(f=>f.id===value)?.name||value
  // The shared physical table reader calls CSV/TSV "table"; saved extraction
  // tasks and the desktop picker use "CSV"/"TSV" for the same single sheet.
  const delimitedSheet=file=>label(file)?.match(/\.(csv|tsv|psv)$/i)?.[1].toUpperCase()
  if(args.sheet==='table'&&delimitedSheet(args.file))args={...args,sheet:delimitedSheet(args.file)}
  if(op==='classic_start'&&args.files){
    args={...args,files:args.files.map(file=>{
      const sheet=delimitedSheet(file.path)
      if(!sheet||!Object.hasOwn(file.layouts||{},'table'))return file
      const {table,...layouts}=file.layouts
      if(Object.hasOwn(layouts,sheet))throw Error('同一个分隔文本文件只能指定一种工作表映射。')
      return {...file,layouts:{...layouts,[sheet]:table}}
    })}
  }
  if(op==='preview'&&tableInput(label(args.file))&&
    (!args.column||!Number.isInteger(args.headerRow)||!Number.isInteger(args.dataStartRow)))
    throw Error('请读取实际工作表，指定 column、headerRow 和 dataStartRow。')
  if(op==='classic_start') args={...preferences,...args}
  if (!['status','classic_status','classic_stop','tag_library','inspect_source','read_rows','history'].includes(op) && ctx.sandboxPolicy.resolve({ session }).mode === 'read-only') {
    throw new Error('预处理需要在工作区保存任务。请先将会话切换至允许工作区写入的模式。')
  }
  const identity = op==='classic_stop'?undefined:await requireDeepSeekKey(ctx, session.id, ['classic_start','classic_resume','review_step'].includes(op))
  const run = (operation, payload) => trackedBackend(operation, payload, session.id, project.cwd, exec.signal, identity, files)
  if (op === 'confirm' || op === 'classic_start') {
    let question
    if (op === 'confirm') {
      const task = await run('status', { taskId: args.taskId })
      if (task.status !== 'preview' && task.scope === args.scope) return task
      if (!task.column) throw new Error('请先确定原文列并重新预览，再确认提取范围。')
      if (task.status === 'preview' && !task.total && !task.previewLimited) throw new Error('所选列没有正文，请重新选择原文列。')
      question = [task.file + ' · ' + task.sheet + ' · ' + task.column + ' 列', args.scope, '导出前自动复核已提取术语的价值和分类。'].join('\n')
    } else {
      const mode = args.mode || 'both'
      if (mode !== 'nontrans' && !args.scope?.trim()) throw new Error('请先用文件样例确定术语收录范围。')
      if (!args.files) {
        const inputs = await run('inspect_source', {path:args.path, includeHeaders:false})
        args = {...args, files:inputs.files.map(({path}) => ({path}))}
      }
      if (!args.files.length) throw new Error('请选择要处理的文件。')
      const lines = args.files.map(file => {
        if (tableInput(label(file.path)) && !Object.keys(file.layouts||{}).length)
          throw Error('请先读取 '+file.path+'，提交每张待处理表的 layouts。')
        const mapping = file.layouts ? Object.entries(file.layouts).map(([sheet, layout]) =>
          sheet+' · '+layout.columns.join('、')+' 列，从第 '+layout.dataStartRow+' 行开始').join(' / ') : file.sheets ? Object.entries(file.sheets).map(([sheet, cols]) => sheet + ' · ' + cols.join('、')).join(' / ')
          : (file.headers ?? args.headers ?? []).join('、')
        return [label(file.path), mapping, file.fields?.join('、')].filter(Boolean).join(' · ')
      })
      question = [({term:'提取术语', nontrans:'识别非译元素', both:'提取术语与非译元素'})[mode],
        args.scope, mode === 'nontrans' ? '' : '术语导出前自动复核已提取术语的价值和分类。', '共 ' + args.files.length + ' 个文件', ...lines].filter(Boolean).join('\n')
    }
    const questions = ctx.get('userQuestions')
    if (!questions) throw new Error('请在文件预处理面板确认范围，然后在此会话继续。')
    const accept = '按此范围提取'
    const result = await questions.ask({
      agent: exec.agent, signal: exec.signal,
      questions: [{
        id: 'scope', header: '提取范围', question,
        options: [{ label: accept }, { label: '继续调整' }],
      }],
    })
    const answer = result.answers.find(item => item.id === 'scope')
    exec.signal?.throwIfAborted()
    if (!answer?.selected?.includes(accept) || answer.custom?.trim()) {
      return { taskId: args.taskId, status: 'scope_revision_requested', feedback: answer?.custom ?? '' }
    }
    if(ctx.sandboxPolicy.resolve({session}).mode==='read-only')throw Error('当前会话已切换至只读模式。')
  }
  const value=await run(op,args)
  return op==='inspect_source'||op==='preview'?{...value,preferences}:value
}

export function apply(ctx) {
  ctx.effect(() => ctx.yeeheWorkbench.registerHelp('文件预处理',
    '点左侧「文件预处理」，在旁边选择或新建项目。',
    '在项目聊天框添加文件，或说明要处理项目文件夹的哪些文件。可以提取术语、非译元素（例如变量和 Tag），也可两者都提取。选择源语言并说明范围。助手直接读取实际文件，判断正文位置，再给出拟收录和排除的例子；可在对话中调整，确认后再批量处理。交付前检查结果文件中的术语、Tag 和其他本次提取内容。'),
    '文件预处理使用说明')
  ctx.inject(['systemPrompt'], host=>host.systemPrompt.section({name:'yeehe-preprocess-input',order:220,text:({agent})=>{
    const project=agent?.session?.id&&ctx.yeeheWorkbench.getProject(agent.session.id)
    if(project?.module!=='preprocess')return ''
    const settings=project.resources||{}
    const reader=ctx.get('yeeheTableReader')?'yeehe_read_table({view:"preview"})':'yeehe_preprocess_read_rows'
    return '当前预处理设置：'+JSON.stringify({mode:settings.extractionMode||'term',language:settings.sourceLanguage||'自动检测',
      termBaseSelected:JSON.parse(settings.remoteTB||'[]').length>0})+
      '。普通表格需要判断映射时用 '+reader+'。已有物理行列后直接用 preview 创建草稿，或用 classic_start 批量提取。文档分页、Tag 学习与历史任务管理可加载 yeehe-preprocess 技能。'
  }}))
  const trackedBackend = historyTracking(ctx)
  ctx.effect(()=>ctx.yeeheWorkbench.registerCleaner('preprocess',{
    async isBusy(p) {
      return activeCalls.has(p.sessionId) || (await invokeBackend('_busy',{},p.sessionId,p.cwd)).busy
    },
    async remove(p) {
      await invokeBackend('_remove',{},p.sessionId,p.cwd)
      ctx.get('yeeheTranslationPreview')?.forgetPreprocessAttachments?.(p.sessionId)
    },
  }), '译禾预处理项目清理')
  const coreTools=new Set(['preview','confirm','batch','advance','review_step','classic_start','classic_status','classic_stop','status'])
  for (const [op, definition] of Object.entries(operations)) {
    if (['classic_open','open_result','resourceCatalog'].includes(op)) continue
    const toolName='yeehe_preprocess_'+op
    const skillVisible=coreTools.has(op)?null:ctx.yeeheWorkbench.skillTools?.(name,[toolName])
    ctx.tools.register(defineTool({
      ...definition,
      name: toolName,
      output: {
        schema: { type: 'object', additionalProperties: true },
        render: (_args, value) => [{ type: 'text', text: JSON.stringify(value) }],
      },
      execute: (args, exec) => agentOperation(ctx, op, args, exec, trackedBackend),
    }), {when:scope=>{
      const id=scope.agent?.session?.id
      if(!id||ctx.yeeheWorkbench.getProject(id)?.module!=='preprocess')return false
      return !skillVisible||!ctx.get('yeeheTableReader')||skillVisible(scope)
    }})
  }

  const skill = {
    name: 'yeehe-preprocess', description: '从 Excel 提取项目术语，先用真实样例确定收录范围，再分批核对源文、导出可追溯的术语表。',
    invocation: { modelInvocable: true, userInvocable: true },
    provider: name, source: 'bundled', resourceBase: { kind: 'directory', path: dirname(skillPath) },
  }
  ctx.skills.registerProvider(() => ({
    name,
    list: async () => [{ ...skill, rank: BUNDLED_SKILL_RANK, locator: skillPath }],
    get: async () => ({ ...skill, content: await readFile(skillPath, 'utf8') }),
  }))

  // Desktop and Agent calls resolve the workspace from the same project binding.
  ctx.inject(['connection'], host => {
    host.connection.fetch.register({
      path: '/api/yeehe/preprocess', methods: ['POST'], requestBody: 'buffered',
      async fetch(request) {
        const message = await request.json().catch(() => null)
        if (message?.type !== 'client-request' || typeof message.rpcId !== 'string' ||
            message.method !== 'yeehe/preprocess' || !message.payload || typeof message.payload !== 'object') {
          return new Response('Invalid preprocessing request', { status: 400 })
        }
        const reply = result => Response.json({ type: 'server-response', rpcId: message.rpcId, result })
        try {
          const { sessionId, op, ...args } = message.payload
          if (typeof sessionId !== 'string' || !sessionId) throw new Error('请先选择项目会话。')
          const project=await ctx.yeeheWorkbench.requireProject(sessionId, 'preprocess')
          const identity = op==='classic_stop'?undefined:await requireDeepSeekKey(ctx,sessionId,['classic_start','classic_resume','review_step'].includes(op))
          const files = ['inspect_source','read_rows','preview','classic_start'].includes(op)
            ? ctx.get('yeeheTranslationPreview')?.preprocessAttachments?.(sessionId) || [] : []
          const value = await trackedBackend(op,args,sessionId,project.cwd,request.signal,identity,files)
          return reply({ ok: true, value })
        } catch (error) {
          return reply({ ok: false, error: { code: 'yeehe/preprocess-error', message: error.message, details: {} } })
        }
      },
    })
  })
}
