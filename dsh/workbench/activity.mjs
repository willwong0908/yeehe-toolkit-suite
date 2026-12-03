// Only the current aggregate travels to the mascot. No project or file data leaves the host.
export function createActivity() {
  const tasks = new Set()
  const readers = new Set()
  const listeners = new Set()
  let revision = 0
  const snapshot = () => ({running: tasks.size > 0, revision})
  function set(token, running) {
    const before = tasks.size
    if (running) tasks.add(token)
    else tasks.delete(token)
    if (Boolean(before) === Boolean(tasks.size)) return
    revision++
    for (const wake of [...readers]) wake()
    for (const notify of listeners) notify(tasks.size > 0)
  }
  return {
    set,
    get running() { return tasks.size > 0 },
    subscribe(notify) {
      listeners.add(notify)
      return () => listeners.delete(notify)
    },
    async during(operation) {
      const token = Symbol()
      set(token, true)
      try { return await operation() }
      finally { set(token, false) }
    },
    // Current clients use one immediate snapshot. Bound the wait for older
    // renderers, so DSH's 10s install lock can drain their admitted requests.
    read(previous, signal) {
      if (previous !== revision || signal.aborted) return snapshot()
      return new Promise(resolve => {
        const timer = setTimeout(wake, 2000)
        function wake() {
          clearTimeout(timer)
          readers.delete(wake)
          signal.removeEventListener('abort', wake)
          resolve(snapshot())
        }
        readers.add(wake)
        signal.addEventListener('abort', wake, {once:true})
      })
    },
    dispose() { for (const wake of [...readers]) wake() },
  }
}
