import {createHash} from 'node:crypto'

const digest=value=>createHash('sha256').update(JSON.stringify(value)).digest('hex').slice(0,24)
const exact=group=>group.hits.filter(h=>h.exact)

// A changed or newly created TM unit is evidence only if we observed the same
// source in that same library at export time. An older, different TM rendering
// that did not change after export is not an edit to the assistant's output.
export function rememberExport(history, rows, preserved, file){
  const byCell=new Map((history||[]).map(r=>[r.cell,r]))
  for(const r of rows){
    const address=r.sheet+'!'+r.coordinate
    if(preserved.includes(address)||!r.direction||r.errors.length)continue
    const before=r.evidence.tm.map(group=>({id:group.id,hits:exact(group).map(h=>[h.entry,h.target])})).filter(g=>g.id)
    if(!before.length)continue
    const cell=digest([file,r.sheet,r.excelRow,r.sourceCol,r.targetCol])
    byCell.delete(cell)
    byCell.set(cell,{cell,file,sheet:r.sheet,source:r.evidence.source,target:r.translation,direction:r.direction,before})
  }
  return [...byCell.values()].slice(-1000)
}

export async function findStyleChanges(history, libraries, cursor, lookup){
  if(!history?.length||!libraries?.length)return {evidence:[],completed:[],errors:[],cursor:0}
  const selected=new Set(libraries.map(l=>l.id)),eligible=history.filter(r=>r.before.some(b=>selected.has(b.id)))
  if(!eligible.length)return {evidence:[],completed:[],errors:[],cursor:0}
  const start=(cursor||0)%eligible.length, groups=new Map(),evidence=[],errors=[],completed=[]
  const counts=new Map()
  for(const r of history){
    const key=JSON.stringify([r.source,r.direction])
    counts.set(key,(counts.get(key)||0)+1)
  }
  for(let i=0;i<Math.min(16,eligible.length);i++){
    const r=eligible[(start+i)%eligible.length]
    const ids=r.before.map(b=>b.id).filter(id=>selected.has(id)).sort()
    const key=JSON.stringify([r.direction,ids])
    if(counts.get(JSON.stringify([r.source,r.direction]))!==1)continue
    if(!groups.has(key))groups.set(key,{rows:[],tm:libraries.filter(l=>ids.includes(l.id))})
    groups.get(key).rows.push(r)
  }
  for(const {rows,tm} of groups.values()){
    const [source,target]=rows[0].direction
    let data
    try{
      data=await lookup({op:'lookup',selected:{tm},texts:rows.map(r=>r.source),source,target})
    }catch(error){
      if(error?.name==='AbortError'||error?.name==='TimeoutError')throw error
      errors.push({error:'记忆库核对暂时不可用'});continue
    }
    if(!Array.isArray(data?.rows)||data.rows.length!==rows.length||
       data.rows.some((r,i)=>r.source!==rows[i].source)){
      errors.push({error:'记忆库回执未对应到所查原文'});continue
    }
    errors.push(...data.errors)
    for(const [i,row] of data.rows.entries()){
      const prior=rows[i], candidates=[]
      for(const g of row.tm){
        const baseline=prior.before.find(b=>b.id===g.id),hits=exact(g)
        if(!baseline||hits.length!==1)continue
        const hit=hits[0]
        if(baseline.hits.length>1||baseline.hits.length&&baseline.hits[0][0]!==hit.entry)continue
        if(baseline.hits[0]?.[1]===hit.target||baseline.digest===digest(hit.target))continue
        candidates.push({library:g.library,libraryId:g.id,entry:hit.entry,after:hit.target})
      }
      if(candidates.length&&!data.errors.length&&new Set(row.tm.flatMap(g=>exact(g).map(h=>h.target))).size===1){
        completed.push(prior.cell)
        if(candidates[0].after===prior.target)continue
        const {libraryId,...confirmed}=candidates[0]
        const change={source:prior.source,before:prior.target,...confirmed,direction:prior.direction,file:prior.file,sheet:prior.sheet}
        evidence.push({...change,id:digest(change),libraryId})
      }
    }
  }
  return {evidence,completed,errors,cursor:(start+Math.min(16,eligible.length))%eligible.length}
}

export function* exportedDrafts(data, records, getBatch, preserved, ref) {
  const skip=new Set(preserved)
  for(const [i,r] of data.entries()){
    if(!r.evidence.tm.length||r.translation.length+r.evidence.source.length>900)continue
    let col=r.targetCol,letters=''
    while(col>0){col--;letters=String.fromCharCode(65+col%26)+letters;col=Math.floor(col/26)}
    if(skip.has(r.sheet+'!'+letters+r.excelRow))continue
    const rec=records[i],batch=getBatch(rec.batchId)
    if((rec.reference?.errors||batch?.errors||[]).length)continue
    const direction=rec.reference?.direction||batch?.direction
    if(!direction)continue
    const ids=rec.reference?.tmIds||batch?.tmIds?.[rec.row-1]||[]
    const before=exportBaseline(r.evidence.tm,ids)
    if(!before.length)continue
    yield {cell:digest([ref.attachmentId,ref.name,r.sheet,r.excelRow,r.targetCol]),file:ref.name,sheet:r.sheet,
      source:r.evidence.source,target:r.translation,direction,before}
  }
}

function exportBaseline(groups,ids){
  const before=[]
  for(const [j,group] of groups.entries()){
    const hits=exact(group)
    if(!ids[j]||hits.length>1)continue
    before.push({id:ids[j],hits:hits.length?[[hits[0].entry]]:[],digest:hits.length?digest(hits[0].target):null})
  }
  return before
}

export function* exportedWordDrafts(records,ref){
  for(const {source,segmentId,translation,reference} of records){
    if(!segmentId||!reference?.direction||reference.errors?.length||!reference.evidence?.tm?.length||
       !translation||translation===source||source.length+translation.length>900)continue
    const {direction}=reference
    const before=exportBaseline(reference.evidence.tm,reference.tmIds||[])
    if(!before.length)continue
    const cell=digest([ref.attachmentId,ref.name,segmentId,direction])
    yield {cell,file:ref.name,sheet:segmentId.split('#')[0],segmentId,source,target:translation,direction,before}
  }
}

// Reused source text can legitimately have two different translations. A later
// TM hit cannot tell which occurrence was post-edited. Check sampled sources
// against the already resident export rows, without reading the workbook again.
export function unambiguousDrafts(samples,records,getBatch){
  const bySource=new Map(),excluded=new Set()
  for(const r of samples){
    if(!bySource.has(r.source))bySource.set(r.source,[])
    bySource.get(r.source).push(r)
  }
  for(const r of records){
    const candidates=bySource.get(r.source)
    if(!candidates)continue
    const direction=r.reference?.direction||getBatch(r.batchId)?.direction
    for(const sample of candidates){
      if(direction?.[0]===sample.direction[0]&&direction[1]===sample.direction[1]&&r.translation!==sample.target)
        excluded.add(sample.cell)
    }
  }
  return samples.filter(r=>!excluded.has(r.cell))
}
