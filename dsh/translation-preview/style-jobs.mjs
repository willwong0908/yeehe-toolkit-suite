import {createHash, randomUUID} from 'node:crypto'
import {alreadyCovered,compactionDue} from './style-compaction.mjs'

export const DAY = 86_400_000
export const SAMPLE_LIMIT = 16
export const CHAR_LIMIT = 3000
const fingerprint = value => createHash('sha256').update(JSON.stringify(value)).digest('hex').slice(0,24)

// Keep a small, reproducible selection across different sheets, lengths and
// text forms. Duplicates across repeated exports have the same sampling rank.
export function sampleDrafts(rows) {
  const bins = new Map()
  for (const r of rows) {
    const size = r.source.length + r.target.length
    if (!r.before.length || size > 900 || !/\p{L}{2}/u.test(r.source.replace(/<[^>]*>|\{[^}]*\}/gu,''))) continue
    const key = fingerprint([r.source,r.direction])
    const group = JSON.stringify([r.direction,r.sheet,size < 60 ? 'short' : size < 200 ? 'medium' : 'long'])
    let bin = bins.get(group)
    if (!bin) {
      // Bound memory even on workbooks with thousands of sheets.
      if (bins.size >= 48) continue
      bins.set(group,bin=[])
    }
    if (bin.some(item=>item.rank===key)) continue
    const pos=bin.findIndex(item=>item.rank>key)
    if (pos<0 && bin.length>=SAMPLE_LIMIT) continue
    bin.splice(pos<0?bin.length:pos,0,{rank:key,row:r})
    if(bin.length>SAMPLE_LIMIT)bin.pop()
  }
  const samples=[],seen=new Set()
  let chars=0
  for(let i=0;i<SAMPLE_LIMIT;i++) for(const bin of bins.values()){
    const item=bin[i]
    if(!item||seen.has(item.rank))continue
    const row=item.row,size=row.source.length+row.target.length
    if(chars+size>CHAR_LIMIT)continue
    samples.push(row);seen.add(item.rank);chars+=size
    if(samples.length===SAMPLE_LIMIT)return samples
  }
  return samples
}

export function styleSchema(db){
  db.exec(`CREATE TABLE IF NOT EXISTS style_jobs (
    session TEXT NOT NULL, task TEXT NOT NULL, due INTEGER NOT NULL, attempt INTEGER NOT NULL DEFAULT 0,
    lease TEXT NOT NULL DEFAULT '', until_ms INTEGER NOT NULL DEFAULT 0, data TEXT NOT NULL,
    PRIMARY KEY(session,task));
    CREATE INDEX IF NOT EXISTS style_due ON style_jobs(due);
    CREATE INDEX IF NOT EXISTS style_lease_expiry ON style_jobs(until_ms);
    CREATE TABLE IF NOT EXISTS style_owners(session TEXT NOT NULL,direction TEXT NOT NULL,source TEXT NOT NULL,token TEXT NOT NULL,
    PRIMARY KEY(session,direction,source));
    CREATE TABLE IF NOT EXISTS style_exports(session TEXT NOT NULL,task TEXT NOT NULL,receipt TEXT NOT NULL,
    PRIMARY KEY(session,task,receipt));
    CREATE TABLE IF NOT EXISTS style_edits (
    session TEXT NOT NULL, direction TEXT NOT NULL, source TEXT NOT NULL, data TEXT NOT NULL,
    PRIMARY KEY(session,direction,source))`)
}
function transaction(db, fn) {
  if(db.isTransaction)return fn()
  db.exec('BEGIN IMMEDIATE')
  try {const result=fn();db.exec('COMMIT');return result}
  catch(err){db.exec('ROLLBACK');throw err}
}
export function queueDrafts(db,session,turn,samples,now=Date.now(),enabled){
  if(!samples.length)return
  let task='watch/'+turn
  transaction(db,()=>{
    if(enabled&&!enabled(db))return
    const receipt=fingerprint(samples.map(r=>[r.cell,r.target]).sort())
    if(!db.prepare('INSERT OR IGNORE INTO style_exports VALUES(?,?,?)').run(session,task,receipt).changes)return
    let previous=db.prepare('SELECT data,attempt,lease FROM style_jobs WHERE session=? AND task=?').get(session,task)
    if(previous&&(previous.attempt||previous.lease)){
      task+='/'+receipt;previous=null
    }
    const key=r=>JSON.stringify([r.source,r.direction])
    const fresh=new Map(samples.map(r=>[key(r),{...r,owner:fingerprint([task,r.cell,r.target])}]))
    const old=previous?JSON.parse(previous.data):[]
    const rows=sampleDrafts([...old.filter(r=>!fresh.has(key(r))),...fresh.values()])
    const supersede=db.prepare('INSERT OR REPLACE INTO style_owners VALUES(?,?,?,?)')
    const retire=db.prepare('DELETE FROM style_edits WHERE session=? AND direction=? AND source=?')
    for(const r of rows){
      if(!fresh.has(key(r)))continue
      supersede.run(session,JSON.stringify(r.direction),r.source,r.owner)
      retire.run(session,JSON.stringify(r.direction),r.source)
    }
    for(const r of old)if(!rows.some(item=>item.owner===r.owner))
      db.prepare('DELETE FROM style_owners WHERE session=? AND direction=? AND source=? AND token=?')
        .run(session,JSON.stringify(r.direction),r.source,r.owner)
    db.prepare(`INSERT INTO style_jobs(session,task,due,data) VALUES(?,?,?,?)
      ON CONFLICT(session,task) DO UPDATE SET data=excluded.data`).run(session,task,now+DAY,JSON.stringify(rows))
  })
}
export function migrateStyleHistory(db,id,doc,stored,now=Date.now()){
  if(!Array.isArray(doc.liveHistory))return
  transaction(db,()=>{
    const updated={...doc}
    delete updated.liveHistory
    delete updated.styleCursor
    // Preserve a concurrently edited guide and allow its next read to migrate.
    if(!db.prepare('UPDATE previews SET data=? WHERE id=? AND data=?')
      .run(JSON.stringify(updated),id,stored).changes)return
    if(doc.state.guide.autoOptimize)queueDrafts(db,id,'legacy-history',sampleDrafts(doc.liveHistory),now)
    delete doc.liveHistory
    delete doc.styleCursor
  })
}
export function cancelStyleJobs(db,session){
  db.prepare('DELETE FROM style_jobs WHERE session=?').run(session)
  db.prepare('DELETE FROM style_edits WHERE session=?').run(session)
  db.prepare('DELETE FROM style_exports WHERE session=?').run(session)
  db.prepare('DELETE FROM style_owners WHERE session=?').run(session)
}
export function claimStyleJob(db,now=Date.now()){
  return db.prepare(`UPDATE style_jobs SET lease=?,until_ms=? WHERE rowid=(
    SELECT rowid FROM style_jobs WHERE due<=? AND until_ms<=? AND NOT EXISTS(
      SELECT 1 FROM style_jobs WHERE until_ms>?) ORDER BY due,rowid LIMIT 1)
    RETURNING session,task,attempt,lease,data`).get(randomUUID(),now+8*60_000,now,now,now)
}
const owns=(db,j)=>!!db.prepare('SELECT 1 FROM style_jobs WHERE session=? AND task=? AND lease=?').get(j.session,j.task,j.lease)
export function postponeStyleJob(db,j,now=Date.now(),error=false){
  const interval=error?Math.min(24,2**Math.min(5,j.attempt))*3_600_000:Math.min(7,2**Math.min(3,j.attempt+1))*DAY
  db.prepare('UPDATE style_jobs SET due=?, attempt=attempt+1, lease=\'\',until_ms=0 WHERE session=? AND task=? AND lease=?')
    .run(now+interval,j.session,j.task,j.lease)
}
export function yieldStyleJob(db,j,now=Date.now()){
  db.prepare("UPDATE style_jobs SET due=?,lease='',until_ms=0 WHERE session=? AND task=? AND lease=?")
    .run(now+15*60_000,j.session,j.task,j.lease)
}
const erase=(db,j)=>db.prepare('DELETE FROM style_jobs WHERE session=? AND task=? AND lease=?').run(j.session,j.task,j.lease)
export function queueStyleCompaction(db,session,guide,now=Date.now()){
  if(compactionDue(guide))db.prepare('INSERT OR IGNORE INTO style_jobs(session,task,due,data) VALUES(?,?,?,?)')
    .run(session,'compact/guide',now,'{}')
}
export function finishStyleCompaction(db,job,expected,next){
  return transaction(db,()=>{
    if(!owns(db,job))return false
    const row=db.prepare('SELECT data FROM previews WHERE id=?').get(job.session)
    if(!row){erase(db,job);return false}
    const doc=JSON.parse(row.data)
    if(JSON.stringify(doc.state.guide)!==JSON.stringify(expected)){yieldStyleJob(db,job);return false}
    if(next!==expected){
      doc.state.guide=next
      doc.revision++
      db.prepare('UPDATE previews SET data=? WHERE id=?').run(JSON.stringify(doc),job.session)
    }
    erase(db,job)
    return true
  })
}
export function saveObservation(db,job,rows,result,now=Date.now()){
  return transaction(db,()=>{
    if(!owns(db,job))return
    const ownedRows=currentDrafts(db,job)
    const add=db.prepare('INSERT INTO style_edits VALUES(?,?,?,?) ON CONFLICT(session,direction,source) DO UPDATE SET data=excluded.data')
    const directions=new Set()
    for(const e of result.evidence){
      if(!ownedRows.some(r=>r.source===e.source&&JSON.stringify(r.direction)===JSON.stringify(e.direction)))continue
      // An abnormally long confirmed translation is not a useful style example.
      if(e.after.length>900)continue
      const d=JSON.stringify(e.direction)
      add.run(job.session,d,e.source,JSON.stringify(e));directions.add(d)
    }
    for(const d of directions){
      const count=db.prepare('SELECT COUNT(*) AS n FROM style_edits WHERE session=? AND direction=?').get(job.session,d).n
      if(count>=2)db.prepare('INSERT OR IGNORE INTO style_jobs(session,task,due,data) VALUES(?,?,?,?)')
        .run(job.session,'learn/'+d,now,d)
    }
    const remaining=ownedRows.filter(r=>!result.completed.includes(r.cell))
    for(const r of ownedRows)if(result.completed.includes(r.cell))
      db.prepare('DELETE FROM style_owners WHERE session=? AND direction=? AND source=? AND token=?')
        .run(job.session,JSON.stringify(r.direction),r.source,r.owner)
    if(!remaining.length){erase(db,job);return}
    db.prepare('UPDATE style_jobs SET data=? WHERE session=? AND task=?').run(JSON.stringify(remaining),job.session,job.task)
    postponeStyleJob(db,job,now,!!result.errors?.length)
  })
}
export function currentDrafts(db,job){
  const get=db.prepare('SELECT token FROM style_owners WHERE session=? AND direction=? AND source=?')
  return JSON.parse(job.data).filter(r=>get.get(job.session,JSON.stringify(r.direction),r.source)?.token===r.owner)
}
export function takeEdits(db,job,libraryIds){
  const rows=db.prepare(`SELECT data FROM style_edits WHERE session=? AND direction=? AND
    json_extract(data,'$.libraryId') IN (SELECT value FROM json_each(?)) ORDER BY rowid LIMIT 16`)
    .all(job.session,job.data,JSON.stringify(libraryIds))
  let size=0
  return rows.map(r=>JSON.parse(r.data)).filter(r=>{
    const n=r.source.length+r.before.length+r.after.length
    if(n+size>4800)return false
    size+=n;return true
  })
}
export function finishLearning(db,job,edits,save,now=Date.now()){
  return transaction(db,()=>{
    if(!owns(db,job))return false
    const get=db.prepare('SELECT data FROM style_edits WHERE session=? AND direction=? AND source=?')
    if(edits.some(e=>get.get(job.session,job.data,e.source)?.data!==JSON.stringify(e))||!save(db))return false
    for(const e of edits)db.prepare('DELETE FROM style_edits WHERE session=? AND direction=? AND source=? AND data=?')
      .run(job.session,job.data,e.source,JSON.stringify(e))
    const count=db.prepare('SELECT COUNT(*) AS n FROM style_edits WHERE session=? AND direction=?').get(job.session,job.data).n
    if(count<2)erase(db,job)
    else db.prepare("UPDATE style_jobs SET due=?,attempt=0,lease='',until_ms=0 WHERE session=? AND task=?").run(now,job.session,job.task)
    return true
  })
}
export function addLearnedStyles(guide,edits,proposals){
  if(!Array.isArray(proposals))throw Error('风格优化模型未返回规则数组')
  let changed=false
  for(const proposal of proposals.slice(0,2)){
    const text=String(proposal?.text||'').trim(),scope=String(proposal?.scope||'').trim()
    if(!Array.isArray(proposal?.evidenceIds)||!text||text.length>300||!scope||scope.length>100)continue
    const evidence=[...new Set(proposal.evidenceIds)].map(id=>edits.find(e=>e.id===id))
    if(evidence.length<2||evidence.some(e=>!e)||new Set(evidence.map(e=>e.source)).size<2||
       new Set(evidence.map(e=>JSON.stringify(e.direction))).size!==1)continue
    const line=scope+'：'+text
    // Keep the old evidence key format so withdrawn rules stay withdrawn.
    const key='tm/'+fingerprint(evidence.map(e=>e.id).sort()).slice(0,16)
    const direction=evidence[0].direction
    if(guide.dismissedLearningIds?.includes(key)||guide.learned.some(r=>r.id===key||r.members?.some(m=>m.id===key))||
       alreadyCovered(guide,line,proposal.reuseId,direction))continue
    guide.learned.push({id:key,source:'记忆库确认稿',text:line,scope,direction,evidence});changed=true
  }
  return changed
}

