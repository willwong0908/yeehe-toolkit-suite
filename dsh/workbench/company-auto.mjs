// Shared by the native model catalog and detached translation/review workers.
// The bridge belongs to the current desktop process and changes on restart.
export function companyAutoProfile() {
  return {
    displayName:'译禾',
    api:'openai-completions',
    baseURL:process.env.YEEHE_AGENT_BRIDGE || 'https://biz.iyeely.com:28480/model-relay/agent/v1',
    apiKeyEnv:'YEEHE_COMPANY_SESSION',
    models:[{id:'auto',name:'Auto',input:['text'],contextWindow:65536,maxTokens:8192}],
  }
}
