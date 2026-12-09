import { spawn } from 'node:child_process'
import { fileURLToPath } from 'node:url'

const backend = fileURLToPath(new URL('./backend.py', import.meta.url))
export function workers({reviewAccount}={}) {
  const live = new Map()
  function open(project) {
    const env = {}
    for (const key of ['PATH','SystemRoot','WINDIR','TEMP','TMP','TMPDIR','LOCALAPPDATA','APPDATA','USERPROFILE','HOME','XDG_DATA_HOME','DSH_HOME','YEEHE_DSH_REPO','YEEHE_LEGACY_TOOLKIT_ROOT','YEEHE_DSH_RELEASE','YEEHE_DSH_VERSION','LANG','LC_ALL']) {
      if (process.env[key] !== undefined) env[key] = process.env[key]
    }
    const child = spawn(process.env.YEEHE_PYTHON || 'python',['-I','-X','utf8','-u',backend],{
      windowsHide:true, stdio:['pipe','pipe','ignore'], env
    })
    const pending = []
    let buffer = Buffer.alloc(0)
    const slot = {child,pending}
    live.set(project.sessionId,slot)
    function fail() {
      if (live.get(project.sessionId) === slot) live.delete(project.sessionId)
      for (const entry of pending.splice(0)) entry.reject(new Error('审校进程已退出。请重新打开项目并检查任务状态。'))
    }
    child.on('error',fail)
    child.on('close',fail)
    child.stdin.on('error',fail)
    child.stdout.on('data',chunk => {
      buffer = Buffer.concat([buffer,chunk])
      if (buffer.length > 32*1024*1024) { child.kill(); return }
      let end
      while ((end=buffer.indexOf(10)) >= 0) {
        const line=buffer.subarray(0,end); buffer=buffer.subarray(end+1)
        const request = pending.shift()
        if (!request) continue
        try {
          const result=JSON.parse(line.toString('utf8'))
          if (!result.ok) throw new Error(result.error || '审校失败')
          request.resolve(result.data)
        } catch (error) { request.reject(error) }
      }
    })
    return slot
  }
  return {
    async call(project,op,args,identity) {
      let ruleOwner
      // Local cancellation also works after sign-out. Deletion needs the acting account.
      if(op!=='interruptRun'){
        const accountId=await reviewAccount?.()
        if((project.reviewAccountId && project.reviewAccountId!==accountId) || (identity?.accountId && identity.accountId!==accountId))
          throw Error('公司账号已改变，请重新选择审校项目。')
        if(accountId && project.reviewOwnerId)ruleOwner={sessionId:project.reviewOwnerId,workspace:project.cwd,accountId}
      }
      const slot = live.get(project.sessionId) || open(project)
      return new Promise((resolve,reject) => {
        slot.pending.push({resolve,reject})
        slot.child.stdin.write(JSON.stringify({sessionId:project.sessionId,workspace:project.cwd,
          resources:project.resources,op,args,identity,ruleOwner})+'\n')
      })
    },
    async stop(project) {
      const slot = live.get(project.sessionId)
      if (!slot) return
      live.delete(project.sessionId)
      await new Promise(resolve=>{slot.child.once('close',resolve);slot.child.stdin.end()})
    },
    close() { for (const {child} of live.values()) child.kill() }
  }
}

