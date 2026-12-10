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
    CREATE TABLE IF NOT EXISTS deliveries(session_id TEXT NOT NULL, turn INTEGER NOT NULL, path TEXT NOT NULL, seq INTEGER, idx INTEGER NOT NULL, PRIMARY KEY(session_id,turn,path));
    CREATE TABLE IF NOT EXISTS deleting(session_id TEXT PRIMARY KEY,owner INTEGER NOT NULL);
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
const select = 'SELECT session_id AS sessionId,module,name,cwd,group_id AS groupId,resources,mode,updated FROM projects'
function decode(row) { return row ? {...row, resources:JSON.parse(row.resources)} : null }
function project(db, id) { return decode(db.prepare(select+' WHERE session_id=?').get(text(id,'会话'))) }
function availableProjectName(db,module,name) {
  const used=new Set(db.prepare('SELECT name FROM projects WHERE module=?').all(module).map(row=>row.name.toLowerCase()))
  let title=name
  for(let n=2;used.has(title.toLowerCase());n++){
    const suffix='（'+n+'）'
    // The stored title must remain valid even at the 120-character input limit.
    title=name.slice(0,120-suffix.length).replace(/[\uD800-\uDBFF]$/u,'')+suffix
  }
  return title
}
function guard(db, id, module) {
  const value = project(db,id)
  if (!value || value.module !== module) throw Error('此功能需要使用自己的项目会话，请在译禾小助手中选择对应项目。')
  if (db.prepare('SELECT 1 FROM deleting WHERE session_id=?').get(id)) throw Error('项目正在删除，暂时不能执行任务。')
  return value
}
export function getProject(id) { return withDatabase(db => project(db,id)) }
export function saveDelivery(sessionId,turn,files,seq) {
  withDatabase(db=>{
    db.exec('BEGIN IMMEDIATE')
    const insert=db.prepare('INSERT OR REPLACE INTO deliveries VALUES(?,?,?,?,?)')
    files.forEach((file,index)=>insert.run(sessionId,turn,file.path,seq??null,index))
    db.exec('COMMIT')
  })
}
export function deliveryFiles(sessionId) {
  return withDatabase(db=>db.prepare('SELECT turn,path,seq,idx FROM deliveries WHERE session_id=? ORDER BY turn,idx').all(sessionId))
}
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
export function requireProject(id, module) { return withDatabase(db => guard(db,id,module)) }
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
export function beginRemoval(id,module) {
  return withDatabase(db=>{
    db.exec('BEGIN IMMEDIATE')
    const p=project(db,id)
    if(!p||p.module!==module)throw Error('此项目不存在。')
    const previous=db.prepare('SELECT owner FROM deleting WHERE session_id=?').get(id)?.owner
    if(previous && previous!==process.pid){
      let live=true
      try{process.kill(previous,0)}catch(e){if(e.code==='ESRCH')live=false}
      if(live)throw Error('另一个工作台进程正在删除此项目。')
    }
    db.prepare('INSERT OR REPLACE INTO deleting VALUES(?,?)').run(id,process.pid)
    db.exec('COMMIT')
    return p
  })
}
export function endRemoval(id,complete) {
  return withDatabase(db=>{
    db.exec('BEGIN IMMEDIATE')
    if(!db.prepare('SELECT 1 FROM deleting WHERE session_id=? AND owner=?').get(id,process.pid))throw Error('项目删除锁已经改变。')
    if(complete){
      db.prepare('DELETE FROM deliveries WHERE session_id=?').run(id)
      db.prepare('DELETE FROM tasks WHERE session_id=?').run(id)
      db.prepare('DELETE FROM projects WHERE session_id=?').run(id)
    }
    db.prepare('DELETE FROM deleting WHERE session_id=?').run(id)
    db.exec('COMMIT')
  })
}

export function projectAction(op, args, trustedCwd) {
  return withDatabase(db => {
    if (op === 'list') return db.prepare(select+' ORDER BY updated DESC, session_id').all().map(decode)
    if (op === 'get') return project(db,args.sessionId)
    if (!modules.has(args.module)) throw Error('请选择有效的工具。')
    const id = text(args.sessionId,'会话')
    if (op === 'bind') {
      const name = text(args.name,'项目名称',120)
      const group = args.module === 'feishu' ? text(args.groupId,'飞书群',200) : null
      const cwd = text(trustedCwd,'工作区',32767)
      const mode = ['diff','search'].includes(args.module) ? 'traditional' : 'agent'
      db.exec('BEGIN IMMEDIATE')
      const current=project(db,id)
      if(current && (current.module!==args.module || current.groupId!==group || current.cwd!==cwd))
        throw Error('此 DSH 会话已经与另一个项目绑定。')
      const existing=current || (group && decode(db.prepare(select+' WHERE group_id=?').get(group)))
      if(existing){db.exec('COMMIT');return existing}
      const title=group?name:availableProjectName(db,args.module,name)
      db.prepare(`INSERT INTO projects(session_id,module,name,cwd,group_id,mode,updated,resources)
        VALUES(?,?,?,?,?,?,?,COALESCE((SELECT json_object('executionModel',json(selection)) FROM execution_defaults WHERE module=?),'{}'))`)
        .run(id,args.module,title,cwd,group,mode,Date.now(),args.module)
      db.exec('COMMIT')
      return project(db,id)
    }
    const current = guard(db,id,args.module)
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
