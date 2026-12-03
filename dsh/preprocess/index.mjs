import { spawn } from 'node:child_process'
import { readFile } from 'node:fs/promises'
import { dirname, isAbsolute } from 'node:path'
import { fileURLToPath } from 'node:url'
import { credentialRef } from '@deepseek-ai/dsh-credentials'
import { defineTool } from '@deepseek-ai/dsh-tools'
import { BUNDLED_SKILL_RANK } from '@deepseek-ai/dsh-skill'

export const name = 'yeehe-preprocess'
export const inject = ['tools', 'skills', 'sandboxPolicy', 'credentials', 'settings', 'llm', 'yeeheWorkbench']

const backendPath = fileURLToPath(new URL('./backend.py', import.meta.url))
const skillPath = fileURLToPath(new URL('./skills/yeehe-preprocess/SKILL.md', import.meta.url))
const taskId = { type: 'string', required: true, description: '此会话内预览生成的任务 ID。' }
const scope = { type: 'string', required: true, description: '本次术语收录与排除范围。' }
const reviewMode = {type:'string', enum:['full','focused','auto'], description:'默认全量核对。需要节省用量时可指定重点复核，也可显式选择按文本量自动判断。'}
const reviewLabels = {auto:'自动', focused:'重点', full:'全量'}
const operations = {
  preview: {
    description: '预览文件开头的工作表、列和去重样例。column 为空时先依据用户要求或询问用户选择原文列，再重新预览。先加载 yeehe-preprocess skill。',
    parameters: {
      file: { type: 'string', required: true, description: '当前工作区内 Excel、CSV 或 XLIFF 的相对路径。' },
      sheet: { type: 'string', description: '工作表名。' },
      fullSample: {type:'boolean', description:'开头样例不足以确定范围时，通读选定列抽取差异样例。仅返回最多六条。'},
      column: { type: 'string', description: '源文列的 Excel 字母，如 B。' },
    },
  },
  confirm: { description: '展示本次收录与排除范围，由当前会话用户确认后才能开始全量提取。', parameters: { taskId, scope, reviewMode } },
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
operations.inspect_source = {description:'列出项目内的 Excel、CSV、XLIFF，含子目录。未附文件时可省略路径，从项目文件夹查找。只需清单时将 includeHeaders 设为 false。',parameters:{path:textParam,includeHeaders:{type:'boolean'}}}
operations.tag_library = {description:'查看当前项目内置和已学习的 Tag 正则。',parameters:{}}
operations.tag_learn = {description:'用当前任务的原文行验证新 Tag 表达式，验证通过后仅保存在本项目。',
  parameters:{taskId,name:{...textParam,required:true},pattern:{...textParam,required:true},elementType:{...textParam,required:true},
    examples:{type:'array',required:true,items:{type:'object',additionalProperties:false,properties:{row:{type:'integer',required:true},text:{type:'string',required:true}}}}}}
operations.classic_start = {description:'按指定表头启动多文件传统批处理，支持术语、非译或联合提取。',parameters:{
  path:{...textParam,description:'未附文件时使用项目文件夹。'},headers:strings,language:textParam,mode:textParam,scope:textParam,reviewMode,termBaseIds:strings,
  files:{type:'array',items:{type:'object',additionalProperties:false,properties:{path:{...textParam,required:true},headers:strings,sheets:{type:'object',additionalProperties:true}}}}}}
for (const [op, description] of Object.entries({classic_status:'查看批处理进度。',classic_stop:'停止并保存进度。',classic_resume:'继续上一次中断的批处理。',classic_open:'打开批处理导出的 Excel。'})) {
  operations[op] = {description,parameters:{}}
}

operations.history = {description:'恢复本会话已确认及已导出的历史任务。',parameters:{}}
operations.open_result = {description:'打开本次导出的 Excel。',parameters:{taskId}}
operations.classic_status.parameters = {job:{type:'string'}}
operations.classic_open.parameters = {job:{type:'string'}}

async function requireDeepSeekKey(ctx, sessionId, needSecret = false) {
  const provider = ctx.llm.listConfigurableProviders().find(item => item.provider === 'deepseek-official')
  const ns = provider && ctx.settings.describe({ redactSecrets: true }).find(item => item.ns === provider.settingsNs)
  const profile = provider?.settingsPath.reduce((value, key) => value?.[key], ns?.value)
  const reference = profile?.apiKeyEnv || 'DEEPSEEK_API_KEY'
  if (!provider || !(await ctx.credentials.describe(credentialRef(reference))).configured) {
    throw new Error('请先在 DSH 的「设置 → 模型 → DeepSeek」中配置个人 API Key，然后重试。')
  }
  if (needSecret) {
    const selected = await ctx.yeeheWorkbench.projectModel(sessionId,'preprocess')
    return ctx.yeeheWorkbench.legacyRoute(await ctx.llm.resolveCallConfig(selected))
  }
}

const activeCalls = new Map()
function runBackend(op, args, sessionId, workspace, signal, identity) {
  if (!Object.hasOwn(operations, op)) throw new Error('未知的预处理操作。')
  activeCalls.set(sessionId,(activeCalls.get(sessionId)||0)+1)
  return Promise.resolve().then(()=>invokeBackend(op,args,sessionId,workspace,signal,identity)).finally(()=>{
    const n=activeCalls.get(sessionId)-1
    if(n) activeCalls.set(sessionId,n)
    else activeCalls.delete(sessionId)
  })
}
function invokeBackend(op, args, sessionId, workspace, signal, identity) {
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
      env, cwd: dirname(backendPath), windowsHide: true, stdio: ['pipe', 'pipe', 'ignore'], signal: runSignal,
    })
    const chunks = []
    let bytes = 0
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
        reject(error instanceof SyntaxError ? new Error('预处理引擎未返回结果，请检查 Python 和 openpyxl。') : error)
      }
    })
    child.stdin.end(JSON.stringify({ ...args, op, workspace, sessionId, _identity:identity }), 'utf8')
  })
}

function historyTracking(ctx) {
  const known = new Map(), timers = new Map()
  const abort = new AbortController()
  ctx.on('dispose',()=>{abort.abort();for(const timer of timers.values())clearTimeout(timer)})
  function record(sessionId,workspace,item) {
    const classic=Boolean(item.job)
    const rawId=item.job || item.taskId
    const status=({confirmed:'pending',reviewing:'running',running:'running',finished:'completed',failed:'failed',stopped:'interrupted'})[item.status]
    if (!rawId || !status) return
    const id=classic?'classic-'+rawId:rawId
    const key=sessionId+'/'+id
    const title=(classic?'批量提取':'术语提取')+(item.file?' · '+item.file:'')
    const signature=status+'/'+title
    if(known.get(key)!==signature){
      ctx.yeeheWorkbench.recordTask(sessionId,'preprocess',{id,title,status,report:status==='completed'||status==='failed'||status==='interrupted'})
      known.set(key,signature)
    }
    if (!classic || abort.signal.aborted) return
    if (status!=='running') {
      clearTimeout(timers.get(key))
      timers.delete(key)
      return
    }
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
  return async (op,args,sessionId,workspace,signal,identity)=>{
    const value=await runBackend(op,args,sessionId,workspace,signal,identity)
    for(const item of (op==='history'?value.items:[value])) record(sessionId,workspace,item)
    return value
  }
}

async function agentOperation(ctx, op, args, exec, trackedBackend) {
  const session = exec.agent?.session
  if (!session?.header.cwd) throw new Error('请从当前工作区的任务会话调用此工具。')
  const project=await ctx.yeeheWorkbench.requireProject(session.id, 'preprocess')
  if ((op==='confirm'||op==='classic_start')&&!args.reviewMode&&project?.resources?.reviewMode)
    args={...args,reviewMode:project.resources.reviewMode}
  const settings=project?.resources||{}
  const preferences={mode:settings.extractionMode||'term', language:settings.sourceLanguage||'自动检测',
    termBaseIds:JSON.parse(settings.remoteTB||'[]').map(row=>row.id), reviewMode:settings.reviewMode||'full'}
  if(op==='classic_start') args={...preferences,...args}
  const identity = await requireDeepSeekKey(ctx, session.id, ['classic_start','classic_resume','review_step'].includes(op))
  if (op !== 'status' && ctx.sandboxPolicy.resolve({ session }).mode === 'read-only') {
    throw new Error('预处理需要在工作区保存任务。请先将会话切换至允许工作区写入的模式。')
  }
  const run = (operation, payload) => trackedBackend(operation, payload, session.id, session.header.cwd, exec.signal, identity)
  if (op === 'confirm' || op === 'classic_start') {
    let question
    if (op === 'confirm') {
      const task = await run('status', { taskId: args.taskId })
      if (task.status !== 'preview' && task.scope === args.scope) return task
      if (!task.column) throw new Error('请先确定原文列并重新预览，再确认提取范围。')
      if (task.status === 'preview' && !task.total && !task.previewLimited) throw new Error('所选列没有正文，请重新选择原文列。')
      question = [task.file + ' · ' + task.sheet + ' · ' + task.column + ' 列', args.scope, '导出前复核 · ' + reviewLabels[args.reviewMode || 'full']].join('\n')
    } else {
      const mode = args.mode || 'both'
      if (mode !== 'nontrans' && !args.scope?.trim()) throw new Error('请先用文件样例确定术语收录范围。')
      if (!args.files) {
        const inputs = await run('inspect_source', {path:args.path || '.', includeHeaders:false})
        args = {...args, files:inputs.files.map(({path}) => ({path}))}
      }
      if (!args.files.length) throw new Error('请选择要处理的文件。')
      const lines = args.files.map(file => {
        const mapping = file.sheets ? Object.entries(file.sheets).map(([sheet, cols]) => sheet + ' · ' + cols.join('、')).join(' / ')
          : (file.headers ?? args.headers ?? []).join('、')
        return [file.path, mapping].filter(Boolean).join(' · ')
      })
      question = [({term:'提取术语', nontrans:'识别非译元素', both:'提取术语与非译元素'})[mode],
        args.scope, mode === 'nontrans' ? '' : '导出前复核 · ' + reviewLabels[args.reviewMode || 'full'], '共 ' + args.files.length + ' 个文件', ...lines].filter(Boolean).join('\n')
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
    if (!answer?.selected?.includes(accept) || answer.custom?.trim()) {
      return { taskId: args.taskId, status: 'scope_revision_requested', feedback: answer?.custom ?? '' }
    }
  }
  const value=await run(op,args)
  return op==='inspect_source'||op==='preview'?{...value,preferences}:value
}

export function apply(ctx) {
  ctx.effect(() => ctx.yeeheWorkbench.registerHelp('文件预处理',
    '点左侧「文件预处理」，在旁边选择或新建项目。',
    '在项目聊天框添加文件，或说明要处理项目文件夹的哪些文件。可以提取术语、非译元素（例如变量和 Tag），也可两者都提取。选择源语言并说明范围。助手先读表头和真实样例，给出拟收录和排除的例子；可在对话中调整，确认后再批量处理。术语导出前默认全量复核，也可选重点复核。完成后从结果中打开导出的 Excel 查看提取项及来源。'),
    '文件预处理使用说明')
  const trackedBackend = historyTracking(ctx)
  ctx.effect(()=>ctx.yeeheWorkbench.registerCleaner('preprocess',{
    async isBusy(p) {
      return activeCalls.has(p.sessionId) || (await invokeBackend('_busy',{},p.sessionId,p.cwd)).busy
    },
    async remove(p) {
      await invokeBackend('_remove',{},p.sessionId,p.cwd)
    },
  }), '译禾预处理项目清理')
  for (const [op, definition] of Object.entries(operations)) {
    if (['classic_open','open_result','history','resourceCatalog'].includes(op)) continue
    ctx.tools.register(defineTool({
      ...definition,
      name: 'yeehe_preprocess_' + op,
      output: {
        schema: { type: 'object', additionalProperties: true },
        render: (_args, value) => [{ type: 'text', text: JSON.stringify(value) }],
      },
      execute: (args, exec) => agentOperation(ctx, op, args, exec, trackedBackend),
    }), {when:({agent}) => ctx.yeeheWorkbench.getProject(agent.session.id)?.module === 'preprocess'})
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

  // Desktop forms use the existing authenticated DSH connection. Workspace paths
  // come only from the host's session header, including when resuming a cold session.
  ctx.inject(['connection', 'sessions'], host => {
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
          await ctx.yeeheWorkbench.requireProject(sessionId, 'preprocess')
          const identity = await requireDeepSeekKey(ctx,sessionId,['classic_start','classic_resume','review_step'].includes(op))
          const live = host.sessions.get(sessionId)?.header
          const header = live ?? (await host.get('sessionPersistence')?.stat(sessionId))?.header
          if (!header?.cwd) throw new Error('所选会话没有可用工作区。')
          const value = await trackedBackend(op,args,sessionId,header.cwd,request.signal,identity)
          return reply({ ok: true, value })
        } catch (error) {
          return reply({ ok: false, error: { code: 'yeehe/preprocess-error', message: error.message, details: {} } })
        }
      },
    })
  })
}
