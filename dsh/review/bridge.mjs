import { spawn } from 'node:child_process'
import { fileURLToPath } from 'node:url'

const backend = fileURLToPath(new URL('./backend.py', import.meta.url))
export function workers() {
  const live = new Map()
  function open(project) {
    const env = {}
    for (const key of ['PATH','SystemRoot','WINDIR','TEMP','TMP','TMPDIR','LOCALAPPDATA','APPDATA','USERPROFILE','HOME','XDG_DATA_HOME','DSH_HOME','YEEHE_DSH_REPO','YEEHE_LEGACY_TOOLKIT_ROOT','YEEHE_DSH_RELEASE','YEEHE_DSH_VERSION','LANG','LC_ALL']) {
      if (process.env[key] !== undefined) env[key] = process.env[key]
    }
    const child = spawn(process.env.YEEHE_PYTHON || 'python',['-I','-X','utf8','-u',backend],{
      windowsHide:true, stdio:['pipe','pipe','pipe'], env
    })
    const pending = []
    let buffer = Buffer.alloc(0), err = ''
    child.stderr.setEncoding('utf8')
    child.stderr.on('data', part => { err = (err + part).slice(-1200) })
    const slot = {child,pending}
    live.set(project.sessionId,slot)
    function fail() {
      if (live.get(project.sessionId) === slot) live.delete(project.sessionId)
      const detail = err.trim()
      const message = detail ? '审校进程已退出。\n' + detail : '审校进程已退出。请重新打开项目并检查任务状态。'
      for (const entry of pending.splice(0)) entry.reject(new Error(message))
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
        } catch (error) {
          if (error instanceof SyntaxError && err.trim()) request.reject(new Error('审校引擎未返回结果。\n' + err.trim()))
          else request.reject(error)
        }
      }
    })
    return slot
  }
  return {
    call(project,op,args,identity) {
      const slot = live.get(project.sessionId) || open(project)
      return new Promise((resolve,reject) => {
        slot.pending.push({resolve,reject})
        slot.child.stdin.write(JSON.stringify({sessionId:project.sessionId,workspace:project.cwd,
          resources:project.resources,op,args,identity})+'\n')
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

