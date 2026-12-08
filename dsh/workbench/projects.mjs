import {DatabaseSync} from 'node:sqlite'
import {mkdirSync} from 'node:fs'
import {homedir} from 'node:os'
import {join} from 'node:path'

const modules = new Set(['translate', 'review', 'preprocess', 'diff', 'search', 'feishu'])
const states = new Set(['running','completed','failed','interrupted','pending'])

function text(value, name, limit = 256) {
  if (typeof value !== 'string' || !value.trim() || value.trim().length > limit) throw Error('无效的' + name)
  return value.trim()
}
function database() {
  const dir = join(process.env.DSH_HOME || join(homedir(), '.dsh'), 'yeehe-workbench')
  mkdirSync(dir, {recursive:true})
  const db = new DatabaseSync(join(dir, 'projects.sqlite'))
  db.exec(`PRAGMA busy_timeout=5000;
    CREATE TABLE IF NOT EXISTS projects(
      session_id TEXT PRIMARY KEY, module TEXT NOT NULL, name TEXT NOT NULL, cwd TEXT NOT NULL,
      group_id TEXT UNIQUE, resources TEXT NOT NULL DEFAULT '{}', mode TEXT NOT NULL,
      updated INTEGER NOT NULL);
    CREATE TABLE IF NOT EXISTS deleting(session_id TEXT PRIMARY KEY,owner INTEGER NOT NULL);
    CREATE TABLE IF NOT EXISTS review_chats(
      session_id TEXT PRIMARY KEY REFERENCES projects(session_id),
      owner_id TEXT NOT NULL REFERENCES projects(session_id), account_id TEXT NOT NULL);
    CREATE INDEX IF NOT EXISTS review_chat_owner ON review_chats(owner_id);
    CREATE TABLE IF NOT EXISTS module_models(module TEXT PRIMARY KEY, selection TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS execution_defaults(module TEXT PRIMARY KEY, selection TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS tasks(
      session_id TEXT NOT NULL REFERENCES projects(session_id), id TEXT NOT NULL,
      title TEXT NOT NULL, status TEXT NOT NULL, report INTEGER NOT NULL, updated INTEGER NOT NULL,
      PRIMARY KEY(session_id,id));`)
  return db
}
function withDatabase(fn) {
  const db = database()
  try { return fn(db) } finally { db.close() }
}
const select = `SELECT p.session_id AS sessionId,p.module,p.name,p.cwd,p.group_id AS groupId,p.resources,p.mode,p.updated,
  c.owner_id AS reviewOwnerId,c.account_id AS reviewAccountId,owner.name AS reviewProjectName
  FROM projects p LEFT JOIN review_chats c ON c.session_id=p.session_id
  LEFT JOIN projects owner ON owner.session_id=c.owner_id`
function decode(row) {
  if (!row) return null
  const {reviewOwnerId,reviewAccountId,reviewProjectName,...p}=row
  return {...p, resources:JSON.parse(p.resources), ...(p.module==='review' && {
    reviewOwnerId:reviewOwnerId??p.sessionId, reviewAccountId, reviewProjectName:reviewProjectName??p.name
  })}
}
function project(db, id) { return decode(db.prepare(select+' WHERE p.session_id=?').get(text(id,'会话'))) }
// Rows predating account-scoped review chats keep their original identity. Their
// explicit rules live in a separate partition for each verified company account.
function visible(p,accountId) { return p && (accountId===undefined || !p.reviewAccountId || p.reviewAccountId===accountId) }
function availableProjectName(db,module,name,accountId) {
  const used=new Set(db.prepare(`SELECT p.name FROM projects p LEFT JOIN review_chats c ON c.session_id=p.session_id
    WHERE p.module=? AND (c.owner_id IS NULL OR c.owner_id=p.session_id)
    AND (c.account_id IS NULL OR c.account_id=?)`).all(module,accountId??null).map(row=>row.name.toLowerCase()))
  let title=name
  for(let n=2;used.has(title.toLowerCase());n++){
    const suffix='（'+n+'）'
    // The stored title must remain valid even at the 120-character input limit.
    title=name.slice(0,120-suffix.length).replace(/[\uD800-\uDBFF]$/u,'')+suffix
  }
  return title
}
function guard(db, id, module,accountId) {
  const value = project(db,id)
  if (!visible(value,accountId) || value.module !== module) throw Error('此功能需要使用自己的项目会话，请在译禾小助手中选择对应项目。')
  if (db.prepare('SELECT 1 FROM deleting WHERE session_id=?').get(id)) throw Error('项目正在删除，暂时不能执行任务。')
  return value
}
export function getProject(id) { return withDatabase(db => project(db,id)) }
export function moduleModel(module) {
  return withDatabase(db => {
    const row=db.prepare('SELECT selection FROM module_models WHERE module=?').get(module)
    return row ? JSON.parse(row.selection) : {provider:'yeehe-auto',model:'auto'}
  })
}
export function saveModuleModel(module,selection) {
  withDatabase(db => db.prepare('INSERT INTO module_models VALUES(?,?) ON CONFLICT(module) DO UPDATE SET selection=excluded.selection')
    .run(module,JSON.stringify(selection)))
}
export function requireProject(id, module,accountId) { return withDatabase(db => guard(db,id,module,accountId)) }
export function resolveReviewRuleProject(sessionId, projectName, accountId) {
  const account=text(accountId,'公司账号')
  const name=projectName==null||projectName===''?'':text(projectName,'审校项目名称',120)
  return withDatabase(db=>{
    db.exec('BEGIN')
    const current=project(db,sessionId)
    let target=current?.module==='review'?guard(db,sessionId,'review',account):null
    if(!target || (name && name!==target.reviewProjectName)) {
      if(!name) throw Error('请明确指定审校项目名称。')
      const matches=db.prepare(select+` WHERE p.module='review' AND p.name=?
        AND (c.owner_id IS NULL OR c.owner_id=p.session_id) AND (c.account_id IS NULL OR c.account_id=?)`).all(name,account)
      if(matches.length!==1) throw Error(matches.length?'有多个同名审校项目，请进入目标项目对话。':'找不到此审校项目，请确认项目名称。')
      target=guard(db,matches[0].sessionId,'review',account)
    }
    return {...target,reviewAccountId:account}
  })
}
export function saveExecutionModel(sessionId,module,selection) {
  if(!['translate','review'].includes(module)) throw Error('此分区没有专用执行模型。')
  return withDatabase(db=>{
    db.exec('BEGIN IMMEDIATE')
    guard(db,sessionId,module)
    const json=JSON.stringify(selection)
    db.prepare("UPDATE projects SET resources=json_set(resources,'$.executionModel',json(?)) WHERE session_id=?").run(json,sessionId)
    db.prepare('INSERT INTO execution_defaults VALUES(?,?) ON CONFLICT(module) DO UPDATE SET selection=excluded.selection').run(module,json)
    db.exec('COMMIT')
    return project(db,sessionId)
  })
}
export function beginRemoval(id,module,accountId) {
  return withDatabase(db=>{
    db.exec('BEGIN IMMEDIATE')
    const p=project(db,id)
    if(!visible(p,accountId)||p.module!==module)throw Error('此项目不存在。')
    if(db.prepare('SELECT 1 FROM review_chats WHERE owner_id=? AND session_id<>? LIMIT 1').get(id,id))
      throw Error('此审校项目还有其他对话，请由创建对话的账号分别删除后再删除项目。')
    const previous=db.prepare('SELECT owner FROM deleting WHERE session_id=?').get(id)?.owner
    if(previous && previous!==process.pid){
      let live=true
      try{process.kill(previous,0)}catch(e){if(e.code==='ESRCH')live=false}
      if(live)throw Error('另一个工作台进程正在删除此项目。')
    }
    db.prepare('INSERT OR REPLACE INTO deleting VALUES(?,?)').run(id,process.pid)
    db.exec('COMMIT')
    return module==='review'&&accountId?{...p,reviewAccountId:accountId}:p
  })
}
export function endRemoval(id,complete) {
  return withDatabase(db=>{
    db.exec('BEGIN IMMEDIATE')
    if(!db.prepare('SELECT 1 FROM deleting WHERE session_id=? AND owner=?').get(id,process.pid))throw Error('项目删除锁已经改变。')
    if(complete){
      db.prepare('DELETE FROM tasks WHERE session_id=?').run(id)
      db.prepare('DELETE FROM review_chats WHERE session_id=?').run(id)
      db.prepare('DELETE FROM projects WHERE session_id=?').run(id)
    }
    db.prepare('DELETE FROM deleting WHERE session_id=?').run(id)
    db.exec('COMMIT')
  })
}

export function projectAction(op, args, trustedCwd, accountId) {
  return withDatabase(db => {
    if (op === 'list') return db.prepare(select+' ORDER BY p.updated DESC, p.session_id').all().map(decode).filter(p=>visible(p,accountId))
    if (op === 'get') {
      const p=project(db,args.sessionId)
      return visible(p,accountId)?p:null
    }
    if (!modules.has(args.module)) throw Error('请选择有效的工具。')
    const id = text(args.sessionId,'会话')
    if (op === 'bind'||op === 'bindReviewChat') {
      const child=op==='bindReviewChat'
      if(child && args.module!=='review')throw Error('请先选择审校项目。')
      const name = child?null:text(args.name,'项目名称',120)
      const group = args.module === 'feishu' ? text(args.groupId,'飞书群',200) : null
      const cwd = text(trustedCwd,'工作区',32767)
      const mode = ['diff','search'].includes(args.module) ? 'traditional' : 'agent'
      db.exec('BEGIN IMMEDIATE')
      const parent=child?guard(db,args.parentSessionId,'review',text(accountId,'公司账号')):null
      if(parent && parent.cwd!==cwd)throw Error('新对话的目录与审校项目不符。')
      if(parent && (id===parent.reviewOwnerId||id===parent.sessionId))throw Error('请选择一个新的审校对话。')
      const current=project(db,id)
      if(current && (!visible(current,accountId) || current.module!==args.module || current.groupId!==group || current.cwd!==cwd ||
          (current.module==='review' && current.reviewOwnerId!==(parent?.reviewOwnerId??id))))
        throw Error('此 DSH 会话已经与另一个项目绑定。')
      const existing=current || (group && decode(db.prepare(select+' WHERE p.group_id=?').get(group)))
      if(existing){db.exec('COMMIT');return existing}
      let title
      if(child){
        const siblings=db.prepare('SELECT p.name FROM projects p JOIN review_chats c ON c.session_id=p.session_id WHERE c.owner_id=? AND c.account_id=?')
          .all(parent.reviewOwnerId,accountId)
        const names=new Set(siblings.map(p=>p.name))
        let number=2
        while(names.has('对话 '+number))number++
        title='对话 '+number
      }else title=group?name:availableProjectName(db,args.module,name,accountId)
      db.prepare(`INSERT INTO projects(session_id,module,name,cwd,group_id,mode,updated,resources)
        VALUES(?,?,?,?,?,?,?,COALESCE((SELECT json_object('executionModel',json(selection)) FROM execution_defaults WHERE module=?),'{}'))`)
        .run(id,args.module,title,cwd,group,mode,Date.now(),args.module)
      if(args.module==='review' && accountId)db.prepare('INSERT INTO review_chats VALUES(?,?,?)').run(id,parent?.reviewOwnerId??id,text(accountId,'公司账号'))
      db.exec('COMMIT')
      return project(db,id)
    }
    const current = guard(db,id,args.module,accountId)
    if (op === 'tasks') return db.prepare('SELECT id,title,status,report,updated FROM tasks WHERE session_id=? ORDER BY updated DESC,id').all(id)
    if (op === 'record') {
      const taskId = text(args.id,'任务编号',512)
      const title = text(args.title,'任务名称',256)
      const status = args.status ?? 'completed'
      if (!states.has(status)) throw Error('无效的任务状态')
      db.prepare(`INSERT INTO tasks(session_id,id,title,status,report,updated) VALUES(?,?,?,?,?,?)
        ON CONFLICT(session_id,id) DO UPDATE SET title=excluded.title,status=excluded.status,
        report=MAX(tasks.report,excluded.report), updated=excluded.updated`).run(id,taskId,title,status,args.report === true ? 1 : 0,Date.now())
      return {id:taskId,title,status}
    }
    if (op === 'mode') {
      if (!['agent','traditional'].includes(args.mode)) throw Error('无效的操作模式')
      db.prepare('UPDATE projects SET mode=?,updated=? WHERE session_id=?').run(args.mode,Date.now(),id)
    } else if (op === 'resources') {
      if (!args.resources || typeof args.resources !== 'object' || Array.isArray(args.resources)) throw Error('项目设置格式错误')
      const allowed = new Set(['style','tb','tm','sourceLanguage','targetLanguage','reviewIntensity','reviewCustom','extractionMode','remoteTB','remoteTM'])
      const values = Object.entries(args.resources)
      if (values.some(([key,value]) => !allowed.has(key) || typeof value !== 'string' || value.length>32000)) throw Error('无效的项目资源设置')
      if ('reviewIntensity' in args.resources && !['轻','中','高','自定义'].includes(args.resources.reviewIntensity)) throw Error('未知审校强度')
      if ('extractionMode' in args.resources && !['term','nontrans','both'].includes(args.resources.extractionMode)) throw Error('未知提取方式')
      for(const key of ['remoteTB','remoteTM'])if(key in args.resources){
        const rows=JSON.parse(args.resources[key])
        if(!Array.isArray(rows)||rows.some(r=>typeof r?.name!=='string'||!/^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(r.id)))throw Error('请选择有效的 memoQ 资源')
      }
      // JSON patch merges distinct field edits without discarding concurrent updates.
      db.prepare('UPDATE projects SET resources=json_patch(resources,?),updated=? WHERE session_id=?')
        .run(JSON.stringify(args.resources),Date.now(),id)
    } else if (op === 'rename') {
      if (current.module === 'feishu') throw Error('飞书会话名称取自群名')
      db.prepare('UPDATE projects SET name=?,updated=? WHERE session_id=?').run(text(args.name,'项目名称',120),Date.now(),id)
    } else throw Error('工作台不支持此操作')
    return project(db,id)
  })
}
