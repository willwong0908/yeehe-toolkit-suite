import {createHash} from 'node:crypto'
export function learnChatStyle(guide,{text,scope,quote},humanText) {
  if(!guide.autoOptimize)throw Error('自动优化未开启，本次要求只用于当前任务。')
  if(typeof quote!=='string'||quote.trim().length<4||!humanText.includes(quote.trim()))throw Error('缺少当前用户消息中的原始依据。')
  if(!/(以后|今后|始终|默认|长期|记住|一律|from now|always|remember|for this project)/iu.test(quote)||/(仅本次|只限本次|仅这次|just this time|only this task)/iu.test(quote))throw Error('这可能是单次要求，请先向用户确认是否长期适用。')
  text=String(text||'').trim();scope=String(scope||'').trim()
  if(!text||text.length>300||!scope||scope.length>100)throw Error('请提供简洁偏好及明确适用范围。')
  const line=scope+'：'+text,id='chat/'+createHash('sha256').update(line).digest('hex').slice(0,20)
  if(guide.dismissedLearningIds?.includes(id))throw Error('用户已撤回此偏好，不自动重新加入。')
  if(guide.learned.some(r=>r.id===id)||guide.text.includes(line))return guide
  if(guide.learned.length>=30)throw Error('指南已有较多偏好，请先与用户整理合并。')
  return {...guide,learned:[...guide.learned,{id,pattern:'conversation',text:line,scope,quote:quote.trim(),created:new Date().toISOString(),source:'用户对话'}]}
}
