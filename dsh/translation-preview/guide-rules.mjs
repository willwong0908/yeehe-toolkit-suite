// Run entirely on the active project's state. The fixture contains no account data.
export const DEFAULT_STYLE_PROMPT = "先理解原文的意思、用途和语气，再按目标语言在相同场景下的自然表达习惯组织译文。允许调整句式和语序，避免逐词对应、照搬源语言结构和生硬搭配。对白贴合人物与情绪，界面文字简明，机制说明清晰。完成后回对原文，确保意译没有改变或遗漏关键信息，也没有添加无依据的内容。"

const demoRows = [
  ["打开背包","Open Inventory","Open inventory","界面按钮","主界面 · 背包入口"],
  ["领取每日奖励","Claim Daily Rewards","Claim daily rewards","界面按钮","登录奖励页 · 领奖按钮"],
  ["雾港","Fog Harbor","Mistport","地名","地图 · 港口名称"],
  ["返回主菜单","Return to main menu","Return to main menu","界面按钮","暂停菜单 · 返回入口"],
]
export function demoPreviousTranslations() {
  return demoRows.map(([source,target,,kind,context])=>({
    source,target,sourceLanguage:"简体中文",language:"英语",kind,context,status:"translated",
    runId:"previous-sample",translatedAt:"2026-11-20T03:00:00Z",
  }))
}
export function demoConfirmedEntries() {
  return demoRows.map(([source,,target,kind,context],i)=>({
    id:"demo-published-"+(i+1),source,target,sourceLanguage:"简体中文",language:"英语",
    kind,context,library:"tm-event",confirmed:true,
    sourceRunId:"previous-sample",confirmedAt:"2026-11-22T04:00:00Z",
  }))
}

const clean = value => typeof value === "string" ? value.trim().normalize("NFC") : ""
const sourceKey = x => JSON.stringify([x.source,x.sourceLanguage,x.language])
const cacheKey = x => JSON.stringify([x.source,x.sourceLanguage,x.language,x.kind,x.context])
function record(row,defaultSource="") {
  return {
    source:clean(row.source),target:clean(row.target),sourceLanguage:clean(row.sourceLanguage || defaultSource),
    language:clean(row.language || row.targetLanguage),kind:clean(row.kind),context:clean(row.context),
  }
}

function versionsOf(record) {
  return record.versions || [{target:record.target,runId:record.runId||"",translatedAt:record.translatedAt||""}]
}

export function cacheTranslations(state, results, {runId="",translatedAt=""}={}) {
  const previous=state.translationCache || []
  const records=new Map(previous.map(r=>[cacheKey(r),r]))
  const seenInRun=new Set()
  let changed=false
  for(const row of results || []) {
    // Existing spreadsheet translations, failures and empty cells are not assistant output.
    if (row.status!=="translated") continue
    const r=record(row,state.mapping?.source?.language)
    if (!r.source || !r.target || !r.sourceLanguage || !r.language || !r.kind) continue
    const key=cacheKey(r)
    const output={target:r.target,runId:clean(runId||row.runId),translatedAt:clean(translatedAt||row.translatedAt)}
    const existing=records.get(key)
    if (!existing) {
      records.set(key,{...r,...output})
      changed=true
    } else if (seenInRun.has(key) && !existing.ambiguous) {
      records.set(key,{...existing,ambiguous:true})
      changed=true
    } else {
      const versions=versionsOf(existing)
      if (!versions.some(v=>v.runId===output.runId && v.target===output.target)) {
        records.set(key,{...existing,versions:[...versions,output]})
        changed=true
      }
    }
    // A later assistant translation remains an assistant version, never a human correction.
    seenInRun.add(key)
  }
  return changed ? {...state,translationCache:[...records.values()]} : state
}

function group(rows,key) {
  const byKey=new Map()
  for(const row of rows) {
    const value=key(row)
    if (!byKey.has(value)) byKey.set(value,[])
    byKey.get(value).push(row)
  }
  return byKey
}
const commands = new Set("open claim close reset collect enable disable show hide edit load save change select view return".split(" "))
const genericWords = new Set("inventory daily reward rewards settings profile option options audio sound display menu main map tutorial tutorials mission missions quest quests all item items file files progress key keys to the my".split(" "))
function observedPattern(r,target) {
  if (r.kind!=="界面按钮" || r.language!=="英语") return null
  // This demo can prove letter-case edits. Word replacements (including glossary
  // fixes), numerals, markup and placeholders cannot support this inference.
  if (!/^[A-Za-z]+(?: [A-Za-z]+)+$/.test(r.target) || r.target.toLowerCase()!==target.toLowerCase()) return null
  const before=r.target.split(" "), after=target.split(" "), verb=before[0].toLowerCase()
  if (!commands.has(verb) || before[0]!==after[0] || !/^[A-Z][a-z]+$/.test(after[0])) return null
  const common=after.slice(1)
  if (!common.every(w=>genericWords.has(w) && w===w.toLowerCase())) return null
  if (!common.some((word,i)=>before[i+1]!==word && /^[A-Z][a-z]+$/.test(before[i+1]))) return null
  return {pattern:"sentence-case",verb}
}
const sentenceText="英文按钮使用句首大写，其余普通词小写，专名保留原有写法。"
function buttonInstructions(text) {
  return String(text || "").split(/[。，,！？!?；;\n]/u).filter(line=>{
    if (/按钮|界面标签|\bbuttons?\b/iu.test(line)) return true
    const subject=line.replace(/标题式(?:大小写|大写)|标题大小写/gu,"")
    return !/专名|人名|地名|活动名|物品|玩法名|技能名|标题|变量|函数|对白|叙事|用词|glossary|item names|headings/iu.test(subject)
  })
}
function casingConflict(text) {
  // “不用 Title Case” agrees with sentence case. Look at the directive surrounding each mention.
  return buttonInstructions(text).some(sentence=>{
    if (/(?:不要|不采用|不可|禁止|避免|do not use|avoid)\s*(?:使用|采用)?\s*(?:sentence[ -]?case|句首大写|首词大写)/iu.test(sentence)) return true
    const mentions=sentence.matchAll(/title[ -]?case|标题式(?:大小写|大写)|标题大小写|每个(?:英文)?单词(?:的)?首字母大写|pascal(?:[ -]?case)?|大驼峰/gi)
    for(const hit of mentions){
      const before=sentence.slice(0,hit.index)
      const after=sentence.slice(hit.index+hit[0].length)
      if (!/(?:不(?:要|用|使用|采用|允许)?|避免|禁(?:止|用)|无需|放弃|取消|never|avoid|no|not(?: use)?)\s*(?:使用|采用)?\s*$/iu.test(before) &&
          !/^\s*(?:禁止|禁用|不适用|is\s+(?:forbidden|disabled))/iu.test(after)) return true
    }
    return false
  })
}

function manualSentenceCase(text) {
  return buttonInstructions(text).some(line=>/(?:sentence[ -]?case|句首大写|首词大写|首字母大写.{0,9}(?:其余|普通词).{0,5}小写)/iu.test(line))
}

export function allowsLearnedRule(guide,rule) {
  if (guide?.dismissedLearningIds?.includes(rule.id)) return false
  if (rule.pattern==="sentence-case" && (casingConflict(guide.text) || manualSentenceCase(guide.text))) return false
  return true
}

function chooseBaseline(prior,entry) {
  const versions=versionsOf(prior)
  let candidates=entry.sourceRunId?versions.filter(v=>v.runId===entry.sourceRunId):versions
  if (!candidates.length) return {reason:"确认稿属于另一批导出。"}
  if (entry.confirmedAt) {
    const confirmedAt=Date.parse(entry.confirmedAt)
    if (!Number.isFinite(confirmedAt)) return {reason:"确认时间无法核对。"}
    candidates=candidates.filter(v=>v.translatedAt && Date.parse(v.translatedAt)<=confirmedAt)
    if (!candidates.length) return {reason:"确认稿早于导出，或导出时间无法核对。"}
  }
  if (new Set(candidates.map(v=>v.target)).size!==1) return {reason:"同一位置存在多版模型译稿，无法确认人工修改的底稿。"}
  return {version:candidates[candidates.length-1]}
}

function emptyCounts(cached) {
  return {cached,matched:0,unchanged:0,ambiguous:0,nonStyle:0,insufficient:0,alreadyProcessed:0,
    unmatched:0,added:0,supporting:0,conflict:0,dismissed:0}
}

export function learnBeforeTranslation(state, confirmedEntries=[]) {
  const guide=state.guide
  if (guide?.autoOptimize!==true) return state
  const cached=state.translationCache || []
  const selected=new Set(state.selection?.tm || [])
  const entries=confirmedEntries.filter(e=>e.confirmed===true && selected.has(e.library))
    .map(e=>({...record(e),library:e.library,id:e.id,sourceRunId:clean(e.sourceRunId),confirmedAt:clean(e.confirmedAt)}))
    .filter(e=>e.source&&e.target&&e.sourceLanguage&&e.language)
  const bySource=group(entries,sourceKey), byHistory=group(cached,sourceKey)
  const processed=new Set(state.comparedTranslationPairs || [])
  const learned=[...(guide.learned || [])], dismissed=new Set(guide.dismissedLearningIds || [])
  const counts=emptyCounts(cached.length), evidence=[], added=[], candidates=[]
  function mark(e,status,reason) {
    e.status=status;e.reason=reason;counts[status]++
  }
  for(const prior of cached) {
    const related=bySource.get(sourceKey(prior)) || []
    const item={source:prior.source,before:prior.target,after:"",sourceLanguage:prior.sourceLanguage,
      language:prior.language,kind:prior.kind,context:prior.context,library:"",status:"",reason:""}
    evidence.push(item)
    if (prior.ambiguous || byHistory.get(sourceKey(prior)).length!==1 || related.length>1) {
      mark(item,"ambiguous","同一原文有多个历史位置或确认条目，无法唯一对齐。");continue
    }
    if (!related.length) {
      mark(item,"unmatched","所选记忆库暂未找到同语种的已确认译文。");continue
    }
    const entry=related[0]
    if (!prior.context || !entry.context || entry.kind!==prior.kind || prior.context!==entry.context) {
      mark(item,"ambiguous","条目用途或上下文不同，或缺少上下文证据。");continue
    }
    item.after=entry.target;item.library=entry.library
    const baseline=chooseBaseline(prior,entry)
    if (!baseline.version) {mark(item,"ambiguous",baseline.reason);continue}
    const {version}=baseline
    counts.matched++
    item.before=version.target;item.runId=version.runId;item.translatedAt=version.translatedAt;item.confirmedAt=entry.confirmedAt
    const pair=JSON.stringify([cacheKey(prior),version.target,entry.target])
    const pattern=observedPattern({...prior,target:version.target},entry.target)
    if (pattern && version.target!==entry.target) {
      candidates.push({item,pair,verb:pattern.verb,ruleId:"ui-sentence-case/"+prior.sourceLanguage+"/"+prior.language})
      continue
    }
    if (processed.has(pair)) mark(item,"alreadyProcessed","这对译文已经比较。")
    else if (version.target===entry.target) mark(item,"unchanged","历史译文与确认稿相同。")
    else mark(item,"nonStyle","单条措辞、术语、数值或标记修订不足以归纳文体。")
    processed.add(pair)
  }
  for(const [id,batch] of group(candidates,c=>c.ruleId)) {
    const diverse=new Set(batch.map(c=>c.verb)).size>=2
    const supported=diverse && !learned.some(rule=>rule.id===id)
    const conflict=casingConflict(guide.text)
    const alreadyWritten=manualSentenceCase(guide.text)
    if (supported && !dismissed.has(id) && !conflict && !alreadyWritten) {
      const first=batch[0].item
      learned.push({id,pattern:"sentence-case",kind:first.kind,language:first.language,sourceLanguage:first.sourceLanguage,
        text:sentenceText,evidence:batch.slice(0,3).map(({item})=>({
          source:item.source,before:item.before,after:item.after,context:item.context,library:item.library,
        }))})
      added.push(id)
    }
    for(const {item,pair} of batch) {
      if (dismissed.has(id)) mark(item,"dismissed","用户已移除此建议。")
      else if (conflict) mark(item,"conflict","手写指南已有不同的大小写要求。")
      else if (alreadyWritten) mark(item,"alreadyProcessed","手写指南已包含这一大小写偏好。")
      else if (added.includes(id)) mark(item,"supporting","不同按钮的确认稿均将普通词改为小写。")
      else if (processed.has(pair) || learned.some(rule=>rule.id===id)) mark(item,"alreadyProcessed","没有新的文体偏好可加入。")
      else mark(item,"insufficient","目前只有一种按钮动作体现此改动，等待更多独立例证。")
      processed.add(pair)
    }
  }
  counts.added=added.length
  return {...state,comparedTranslationPairs:[...processed],
    guide:{...guide,learned,lastOptimization:{counts,evidence,added}}}
}
