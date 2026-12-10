const automatic = value => ['', 'auto', '自动检测'].includes(String(value || '').toLowerCase())
const charsPerBatch = 6000
const rowsPerBatch = 32
export const parallelBatches = 4

export function translationTimer(signal) {
  const timings = {scanMs:0, lookupMs:0, modelMs:0, exportMs:0}
  const start = performance.now()
  async function timed(key, fn) {
    signal.throwIfAborted()
    const before = performance.now()
    try { return await fn() } finally { timings[key] += Math.round(performance.now() - before) }
  }
  return {timed,timings,start}
}

export function resourceLanguageResolver(selected) {
  const resources = [...selected.tm, ...selected.tb]
  const known = new Set(resources.flatMap(r => r.languages || []))
  return function resourceCode(code,side,other) {
    if (known.has(code) || code.includes('-')) return code
    const tmCodes = new Set(selected.tm.map(r=>r.languages || []).filter(pair=>pair.length===2 &&
      (pair[1-side]===other || pair[1-side].split('-')[0]===other.split('-')[0])).map(pair=>pair[side]).filter(v=>v.split('-')[0]===code))
    if (tmCodes.size === 1) return [...tmCodes][0]
    const matches = [...known].filter(v => v.split('-')[0] === code)
    return matches.length === 1 ? matches[0] : code
  }
}

// The workbook and its evidence stay in the plugin. Only the current batch goes to the translator.
export async function runWorkbook({scan, lookup, generate, deliver, selected, languages, languageCode, options, signal,
  progress = () => {}, checkpoint}) {
  const {timed,timings,start}=translationTimer(signal)
  const src = languages.sourceLanguages.filter(v => !automatic(v)).map(languageCode)
  const dst = languages.targetLanguages.filter(v => !automatic(v)).map(languageCode)
  if (!dst.length) return {state:'needs_mapping',reason:'请先确定目标语种，再使用整表翻译。'}
  progress('正在读取工作表')
  const sheets = await timed('scanMs', scan)
  const directions = new Map()
  const resourceCode=resourceLanguageResolver(selected)
  let count = 0, matchedSheets = 0
  const recognized = new Set()
  for (const sheet of sheets) {
    if (!sheet.targetColumns.length) continue
    if (!sheet.sourceColumns.length) return {state:'needs_mapping',sheet:sheet.name,reason:'该表有目标列，请确认原文列。'}
    matchedSheets++
    const targetFor = col => {
      const code = sheet.languages[col - 1]
      return dst.includes(code) || dst.includes(code.split('-')[0]) ? code : dst.length === 1 ? dst[0] : null
    }
    for (const col of sheet.targetColumns) recognized.add(targetFor(col))
    if (new Set(sheet.targetColumns.map(targetFor)).size < sheet.targetColumns.length)
      return {state:'needs_mapping',sheet:sheet.name,columns:sheet.targetColumns,reason:'同一语种有多个目标列，请在对话中说明要回填哪一列。'}
    for (const row of sheet.pending) {
      if (row.excelRow < (options.firstRow ?? 1) || row.excelRow > (options.lastRow ?? Infinity)) continue
      if (!row.sourceCol) return {state:'needs_mapping',sheet:sheet.name,excelRow:row.excelRow,columns:sheet.sourceColumns,reason:'该行有多个可用原文列，请在对话中说明要使用哪一列。'}
      let sourceLanguage = sheet.languages[row.sourceCol - 1]
      if (src.length === 1 && (!sourceLanguage || !sourceLanguage.includes('-') || !src.includes(sourceLanguage))) sourceLanguage = src[0]
      if (['source','src','源文','原文','original','原文列','源语言'].includes(sourceLanguage) || !sourceLanguage)
        sourceLanguage = src.length === 1 ? src[0] : null
      const targetLanguage = resourceCode(targetFor(row.targetCol) || '',1,sourceLanguage||'')
      if (!sourceLanguage || !targetLanguage) return {state:'needs_mapping',sheet:sheet.name,
        reason:'请读取实际工作表，根据内容判断语种并提交工作表映射。'}
      sourceLanguage = resourceCode(sourceLanguage,0,targetLanguage)
      const source = String(row.source)
      if (!source.trim()) continue
      const key = JSON.stringify([sourceLanguage,targetLanguage])
      if (!directions.has(key)) directions.set(key, {sourceLanguage,targetLanguage,rows:[]})
      const context = Object.entries(row.context || {}).map(([col,v]) => (sheet.headers[Number(col)-1] || '列 '+col) + '：' + v).join('\n')
      directions.get(key).rows.push({sheet:sheet.name, excelRow:row.excelRow, sourceCol:row.sourceCol,targetCol:row.targetCol,source,context})
      count++
    }
  }
  const absent = dst.filter(target => ![...recognized].some(code => code === target || code?.split('-')[0] === target))
  if (!matchedSheets || absent.length) return {state:'needs_mapping',reason:'找不到所选语种对应列，请在对话中说明工作表及目标列。',languages:absent}
  if (!count) return {state:'nothing_to_translate',written:0}
  return runTranslationBatches({directions,count,options,signal,checkpoint,progress,lookup,generate,deliver,
    hasResources:Boolean(selected.tm.length||selected.tb.length),timed,timings,start,coordinate:({sheet,excelRow,targetCol})=>({sheet,excelRow,targetCol})})
}

export async function runTranslationBatches({directions,count,options,signal,checkpoint,progress,lookup,generate,deliver,
  hasResources,timed,timings,start,coordinate}) {
  const warnings = new Set()
  const batches = []
  for (const {sourceLanguage,targetLanguage,rows} of directions.values()) {
    let batch, size = 0
    for (const row of rows) {
      const chars = row.source.length + row.context.length
      if (!batch || batch.rows.length >= rowsPerBatch || (size + chars > charsPerBatch && batch.rows.length)) {
        batch = {sourceLanguage,targetLanguage,rows:[]}
        batches.push(batch)
        size = 0
      }
      batch.rows.push(row)
      size += chars
    }
  }
  const recoveries = [], incompleteBatches = []
  const ids = new Array(batches.length)
  const coordinates = batches.flatMap(batch=>batch.rows.map(row=>coordinate(row,batch.targetLanguage)))
  checkpoint?.plan(batches,coordinates)
  let cursor = 0, finished = 0, failure
  progress('正在翻译',0,count)
  async function worker() {
    while (!failure && cursor < batches.length) {
      const i = cursor++, {sourceLanguage,targetLanguage,rows} = batches[i]
      try {
        signal.throwIfAborted()
        const saved=checkpoint?.get(i)
        if(saved){
          ids[i]=saved
          finished+=rows.length
          progress('正在翻译',finished,count)
          continue
        }
        let evidence
        if (hasResources && !checkpoint?.hasDraft?.(i)) {
          evidence = await timed('lookupMs', () => lookup(rows.map(r => r.source), sourceLanguage,targetLanguage))
          for (const item of evidence.errors || []) warnings.add(String(item.library || item.kind) + '：' + item.error)
        }
        if (failure) return
        const batch = await timed('modelMs', () => generate({sourceLanguage,targetLanguage,
          rows:rows.map((r,j) => evidence ? {...r,batchId:evidence.batchId,row:j+1} : r),requirements:options.requirements},i+1))
        signal.throwIfAborted()
        if(batch.state==='incomplete'){
          finished+=batch.translated
          incompleteBatches.push({batch:i+1,remaining:batch.remaining,reason:batch.reason})
          progress('正在翻译',finished,count)
          continue
        }
        if(!batch.generationId)throw Error('翻译批次没有可交付的译文编号。')
        if (batch.recovery) recoveries.push({batch:i+1,...batch.recovery})
        ids[i] = batch.generationId
        checkpoint?.save(i,batch.generationId)
        finished += rows.length
        progress('正在翻译',finished,count)
      } catch (e) { failure ??= e }
    }
  }
  await Promise.all(Array.from({length:Math.min(parallelBatches,batches.length)}, worker))
  if (failure) throw failure
  signal.throwIfAborted()
  if(incompleteBatches.length)return {state:'incomplete',translated:finished,remaining:count-finished,batches:batches.length,
    incompleteBatches:incompleteBatches.sort((a,b)=>a.batch-b.batch),warnings:[...warnings],
    timings:{...timings,elapsedMs:Math.round(performance.now()-start)}}
  progress('正在写入译文')
  const receipt = await timed('exportMs', () => deliver(ids,coordinates))
  if(!receipt.written)throw Error('本次写入 0 条译文，不能作为已完成的翻译交付。')
  if((receipt.covered??receipt.written)+(receipt.preserved?.length||0)!==count)throw Error('导出覆盖不全，不能交付译文。')
  return {state:'completed',file:receipt.file,...(receipt.files&&{files:receipt.files}),written:receipt.written,preserved:receipt.preserved?.length || 0,
    ...(recoveries.length && {recoveries:recoveries.sort((a,b)=>a.batch-b.batch)}),
    warnings:[...warnings],batches:batches.length,timings:{...timings,elapsedMs:Math.round(performance.now()-start)}}
}
