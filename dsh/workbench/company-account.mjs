import {gatewayRequest,managedModelOrigin} from './managed-models.mjs'

export const companyRef='YEEHE_COMPANY_SESSION'

export function companyAccount(credentials,request=gatewayRequest) {
  let verified, accountId, until=0
  const read=async()=>(await credentials.resolve(companyRef))?.value
  async function login(username,password) {
    const res=await request(managedModelOrigin+'/v1/account/login',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({username,password}),signal:AbortSignal.timeout(10000)})
    if(!res.ok)throw Error(res.status===401?'账号或密码错误，或账号暂不可用。':res.status===429?'登录请求繁忙，请稍后重试。':'公司登录服务暂时不可用。')
    const {access_token:token,account_id:id}=await res.json()
    if(typeof token!=='string'||!/^yh1_[\w-]{43}$/.test(token))throw Error('公司登录服务返回了无效凭据。')
    await credentials.set(companyRef,token)
    verified=token;accountId=id;until=Date.now()+30000
    return {configured:true}
  }
  async function auth() {
    const token=await read()
    if(!token)return {configured:false}
    if(token===verified&&accountId&&until>Date.now())return {configured:true,accountId}
    const res=await request(managedModelOrigin+'/v1/account/me',{method:'GET',headers:{Authorization:'Bearer '+token},
      signal:AbortSignal.timeout(8000)})
    if(res.status===401){verified=undefined;accountId=undefined;return {configured:false}}
    if(!res.ok)throw Error('暂时无法验证公司账号，请检查网络后重试。')
    const user=await res.json()
    if(typeof user?.id!=='string'||!user.id)throw Error('公司账号服务返回了无效响应。')
    verified=token;accountId=user.id;until=Date.now()+30000
    return {configured:true,accountId}
  }
  return {read,login,auth}
}
