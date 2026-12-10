import {companyAutoProfile,refreshCompanyCapacity} from './company-auto.mjs'
import {credentialRef} from '@deepseek-ai/dsh-credentials'

// The detached Python workers need their own transport. Resolve the address
// and credential together from the selected DSH profile.
function configuredProfile(ctx, selection) {
  if(selection.provider==='yeehe-auto')return companyAutoProfile()
  const provider=ctx.llm.listConfigurableProviders().find(p=>p.provider===selection.provider)
  const ns=provider&&ctx.settings.describe({redactSecrets:true}).find(s=>s.ns===provider.settingsNs)
  return provider?.settingsPath.reduce((value,key)=>value?.[key],ns?.value)
}

export async function legacyRoute(ctx,selection) {
  if(selection.provider==='yeehe-auto')await refreshCompanyCapacity(async()=>(await ctx.credentials.resolve(credentialRef('YEEHE_COMPANY_SESSION')))?.value)
  const profile=configuredProfile(ctx,selection)
  if(!profile)throw Error('找不到当前项目的模型配置。')
  const official=selection.provider==='deepseek-official'
  const protocol=official?'anthropic-messages':profile.api
  if(!['anthropic-messages','openai-completions'].includes(protocol))
    throw Error('当前批处理支持 Messages 和 OpenAI Chat Completions。请在本项目选择相应模型。')
  const address=profile.baseURL||(official?(ctx.get('launchEnvironment')?.get('DEEPSEEK_BASE_URL')?.value
    ??process.env.DEEPSEEK_BASE_URL??'https://api.deepseek.com/anthropic'):'')
  const url=URL.canParse(address)?new URL(address):null
  if(!url||!['http:','https:'].includes(url.protocol)||url.username||url.password||url.search||url.hash)
    throw Error('当前模型需要配置有效的模型服务地址。')
  const reference=profile.apiKeyEnv||(official?'DEEPSEEK_API_KEY':'')
  const key=reference&&(await ctx.credentials.resolve(credentialRef(reference)))?.value
  if(!key)throw Error(selection.provider==='yeehe-auto'?'请先登录公司账号后使用 Auto。':'请为当前模型提供方配置 API Key 后重试。')
  const modelProfile=profile.models?.find(entry=>entry.id===selection.model)
  const oldAuto=selection.provider==='yeehe-auto'&&[8192,32768].includes(selection.maxTokens)
  const info=await ctx.llm.resolveModelInfo?.(selection.provider,selection.model)
  const maxTokens=(oldAuto?undefined:selection.maxTokens)??modelProfile?.maxTokens??profile.maxTokens??info?.maxOutputTokens??info?.defaultMaxTokens
  const upstream=selection.provider==='yeehe-auto'&&(oldAuto||selection.maxTokens==null)
  const maxTokensField=modelProfile?.compat?.maxTokensField??profile.compat?.maxTokensField
  return {provider:selection.provider,model:selection.model,protocol,baseURL:url.href.replace(/\/+$/,''),key,
    ...(upstream?{outputPolicy:'upstream'}:Number.isSafeInteger(maxTokens)&&maxTokens>0?{maxTokens}:{}),
    ...(protocol==='openai-completions' && ['max_tokens','max_completion_tokens'].includes(maxTokensField) && {maxTokensField})}
}
