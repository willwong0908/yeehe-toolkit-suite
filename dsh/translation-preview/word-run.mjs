import {resourceLanguageResolver,runTranslationBatches,translationTimer} from './workbook-run.mjs'

// Keep the attachment and all lookup evidence local to the job. The agent receives a receipt only.
export async function runDocument({format,read,exportFiles,selected,languages,languageCode,options,signal,checkpoint,progress,lookup,generate}) {
  const {start,timings,timed}=translationTimer(signal)
  progress('正在读取 '+format.ext.toUpperCase())
  const document=await timed('scanMs',read)
  if(document.state==='needs_selection'){const {segments,hash,...selection}=document;return {reason:'请先选择要处理的字段，再提交任务。',...selection}}
  if(!document.segments.length)return {state:'nothing_to_translate',written:0,warnings:document.warnings,skipped:document.skipped}
  const groups=new Map()
  for(const segment of document.segments){
    const key=JSON.stringify([segment.text,segment.context||''])
    if(!groups.has(key))groups.set(key,{source:segment.text,context:segment.context||'',segmentId:segment.id,ids:[]})
    groups.get(key).ids.push(segment.id)
  }
  const rows=[...groups.values()].map(({ids,...row})=>row)
  const directions=new Map()
  const resolveLanguage=resourceLanguageResolver(selected)
  const source=languageCode(languages.sourceLanguages[0])
  for(const code of languages.targetLanguages.map(languageCode)){
    const target=resolveLanguage(code,1,source)
    directions.set(target,{sourceLanguage:resolveLanguage(source,0,target),targetLanguage:target,rows})
  }
  function generateDocumentBatch(batch,batchNo) {
    if(['docx','pptx'].includes(format.ext)&&batch.rows.some(row=>row.context)){
      const boundaryHint='带 […] 上下文的条目是同一段落的局部。只翻译当前片段；与前文拼接需要空格时，将空格保留在译文开头。'
      batch={...batch,requirements:[batch.requirements,boundaryHint].filter(Boolean).join('\n')}
    }
    if(format.bilingual||['md','markdown','srt','vtt','xml','html','htm','pptx'].includes(format.ext))batch={...batch,requirements:[batch.requirements,'保持所有行内标记和占位符，成对标记保留嵌套和顺序。只返回当前文本。'].filter(Boolean).join('\n')}
    return generate(batch,batchNo)
  }
  const result=await runTranslationBatches({directions,count:rows.length*directions.size,options,signal,checkpoint,progress,lookup,generate:generateDocumentBatch,
    hasResources:Boolean(selected.tb.length||selected.tm.length),timed,timings,start,
    coordinate:({segmentId},target)=>({segmentId,target}),
    deliver:ids=>exportFiles(ids,groups,document.hash,[...directions.keys()])})
  return {...result,uniqueSegments:rows.length,segments:document.segments.length,documentWarnings:document.warnings,skipped:document.skipped}
}
