window.__ModuleLoader__.load({
  id:'@yeehe/dsh-memoq',
  factory(require){
    const React=require('react')
    const {createElement:h,useState,useEffect,useRef,useCallback}=React
    function Account({call}){
      const [account,setAccount]=useState(null),[edit,setEdit]=useState(false)
      const [username,setUsername]=useState(''),[password,setPassword]=useState('')
      const [error,setError]=useState(''),[busy,setBusy]=useState(false)
      const [loading,setLoading]=useState(true)
      const passwordRef=useRef(null),retrying=useRef(false),errorId='ymq-account-error'
      const loadStatus=useCallback(()=>{
        if(retrying.current)return
        retrying.current=true;setLoading(true)
        return call('accountStatus')
          .then(a=>{setAccount(a);setError('')})
          .catch(e=>setError(e.message))
          .finally(()=>{retrying.current=false;setLoading(false)})
      },[call])
      useEffect(()=>{
        let alive=true
        call('accountStatus').then(a=>{if(alive)setAccount(a)})
          .catch(e=>{if(alive)setError(e.message)})
          .finally(()=>{if(alive)setLoading(false)})
        return ()=>{alive=false}
      },[call])
      async function change(op){
        if(busy)return
        setBusy(true);setError('')
        try{
          const result=await call(op,op==='accountLogin'?{username,password}:{})
          setAccount(result);setEdit(false);setUsername('')
          window.dispatchEvent(new Event('yeehe:memoq-account-changed'))
        }catch(e){
          setError(e.message)
          if(op==='accountLogin')passwordRef.current?.focus()
        }finally{setBusy(false);setPassword('')}
      }
      const button=(label,onClick)=>h('button',{type:'button',disabled:busy,onClick},label)
      return h('section',{className:'ymq-account','aria-describedby':error?errorId:undefined},
        h('style',null,'.ymq-account{max-width:min(34rem,94vw);color:inherit;box-sizing:border-box}.ymq-account input{min-width:0;max-width:100%;box-sizing:border-box}.ymq-account form,.ymq-account label{display:grid;gap:6px}.ymq-account form{gap:14px}.ymq-account input,.ymq-account button{font:inherit;color:inherit;background:transparent;border:1px solid color-mix(in srgb,currentColor 26%,transparent);border-radius:7px;padding:7px 10px}.ymq-account button{cursor:pointer}.ymq-account button:disabled{opacity:.5}.ymq-account footer{display:flex;gap:8px;flex-wrap:wrap}.ymq-account .ymq-retry-row{display:flex;align-items:center;gap:10px;flex-wrap:wrap}'),
        account?.bound&&h('p',null,'当前账号 · '+account.username),
        account?.bound&&!edit?h('footer',null,button('切换账号',()=>setEdit(true)),button('退出账号',()=>change('accountLogout'))):
          account?h('form',{onSubmit:e=>{e.preventDefault();change('accountLogin')}} ,
            h('label',null,'公司 memoQ 用户名',h('input',{required:true,value:username,autoComplete:'username','aria-invalid':error?true:undefined,onChange:e=>setUsername(e.target.value)})),
            h('label',null,'密码',h('input',{ref:passwordRef,required:true,type:'password',value:password,autoComplete:'current-password','aria-invalid':error?true:undefined,'aria-describedby':error?errorId:undefined,onChange:e=>setPassword(e.target.value)})),
            h('footer',null,h('button',{type:'submit',disabled:busy||!username.trim()||!password},busy?'正在验证…':'登录 memoQ'),
              edit&&button('取消',()=>{setEdit(false);setPassword('');setError('')}))):
            loading&&!error?h('p',{role:'status'},'正在读取账号…'):
              !account&&error?h('div',{className:'ymq-retry-row'},
                h('p',{role:'alert',id:errorId,style:{margin:0}},error),
                h('button',{type:'button',disabled:loading,onClick:loadStatus},loading?'正在重试…':'重试')):
                h('p',{role:'status'},'正在读取账号…'),
        error&&account&&h('p',{role:'alert',id:errorId},error))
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

