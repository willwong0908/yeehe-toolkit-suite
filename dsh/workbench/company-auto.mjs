// Shared by the native model catalog and detached translation/review workers.
// The bridge belongs to the current desktop process and changes on restart.
export function companyAutoProfile() {
  return {
    displayName:'译禾',
    api:'openai-completions',
    baseURL:process.env.YEEHE_AGENT_BRIDGE || 'https://biz.iyeely.com:28480/model-relay/agent/v1',
    apiKeyEnv:'YEEHE_COMPANY_SESSION',
    // DSH counts base64 bytes here. Leave room for text and tools under the
    // company gateway's 12 MiB request limit when chat history includes images.
    maxRequestImageBytes:10 * 1024 * 1024,
    models:[{id:'auto',name:'Auto',input:['text','image'],contextWindow:65536,maxTokens:8192}],
  }
}
