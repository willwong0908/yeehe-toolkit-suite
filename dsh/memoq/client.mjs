window.__ModuleLoader__.load({
  id:'@yeehe/dsh-memoq',
  factory(require){
    const React=require('react')
    const {createElement:h,useState,useEffect}=React
    function Account({call}){
      const [account,setAccount]=useState(null),[edit,setEdit]=useState(false)
      const [username,setUsername]=useState(''),[password,setPassword]=useState('')
      const [error,setError]=useState(''),[busy,setBusy]=useState(false)
      useEffect(()=>{
        let alive=true
        call('accountStatus').then(a=>{if(alive)setAccount(a)}).catch(e=>{if(alive)setError(e.message)})
        return ()=>{alive=false}
      },[call])
      async function change(op){
        if(busy)return
        setBusy(true);setError('')
        try{
          const result=await call(op,op==='accountLogin'?{username,password}:{})
          setAccount(result);setEdit(false);setUsername('')
          window.dispatchEvent(new Event('yeehe:memoq-account-changed'))
        }catch(e){setError(e.message)}finally{setBusy(false);setPassword('')}
      }
      const button=(label,onClick)=>h('button',{type:'button',disabled:busy,onClick},label)
      return h('section',{className:'ymq-account'},
        h('style',null,'.ymq-account{max-width:34rem;color:inherit}.ymq-account form,.ymq-account label{display:grid;gap:6px}.ymq-account form{gap:14px}.ymq-account input,.ymq-account button{font:inherit;color:inherit;background:transparent;border:1px solid color-mix(in srgb,currentColor 26%,transparent);border-radius:7px;padding:7px 10px}.ymq-account button{cursor:pointer}.ymq-account button:disabled{opacity:.5}.ymq-account footer{display:flex;gap:8px}'),
        account?.bound&&h('p',null,'当前账号 · '+account.username),
        account?.bound&&!edit?h('footer',null,button('切换账号',()=>setEdit(true)),button('退出账号',()=>change('accountLogout'))):
          account?h('form',{onSubmit:e=>{e.preventDefault();change('accountLogin')}},
            h('label',null,'公司 memoQ 用户名',h('input',{required:true,value:username,autoComplete:'username',onChange:e=>setUsername(e.target.value)})),
            h('label',null,'密码',h('input',{required:true,type:'password',value:password,autoComplete:'current-password',onChange:e=>setPassword(e.target.value)})),
            h('footer',null,h('button',{type:'submit',disabled:busy||!username.trim()||!password},busy?'正在验证…':'登录 memoQ'),
              edit&&button('取消',()=>{setEdit(false);setPassword('');setError('')}))):!error&&h('p',{role:'status'},'正在读取账号…'),
        error&&h('p',{role:'alert'},error))
    }
    return {inject:['slots','connection'],apply(ctx){
      const call=async(op,fields={})=>{
        const reply=await ctx.connection.rpc.call('/api','yeehe/memoq-account',{op,...fields})
        if(!reply.ok)throw Error(reply.error?.message||'账号操作失败')
        return reply.value
      }
      ctx.slots.inject('settings.section',()=>ctx.slots.register({name:'settings.section',id:'yeehe-memoq-account',order:10,label:'memoQ 账号'},
        ()=>h(Account,{call})))
    }}
  }
})
