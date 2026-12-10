export function selectAttachment(files, identifier) {
  if (!identifier) return files.length === 1 ? files[0] : null
  const byId = files.find(file => file.attachmentId === identifier)
  if (byId) return byId
  const byName = files.filter(file => file.name === identifier)
  if (byName.length === 1) return byName[0]
  const choices = (byName.length ? byName : files).map(file => `${file.name} (${file.attachmentId})`)
  throw Error(`请按实际附件 ID 选择文件。当前可选：${choices.join('、') || '无附件'}`)
}

/** Follow only the file history represented by the current native surface.
 * A reset/undo uses ordinary replacement. Only a validated native compaction
 * checkpoint can refer back to shadowed messages.
 */
export function sessionFileHistory(filesOf) {
  const states = new WeakMap()
  return function read(session, optionsMessages, boundary, id = session?.id) {
    if (!session?.surface || typeof session.eventAt !== 'function') {
      if (boundary) return {}
      let last
      for (let i = (optionsMessages?.length ?? 0) - 1; i >= 0; i--) {
        const msg = optionsMessages[i]
        if (msg.role !== 'user' || msg.source?.kind !== 'user') continue
        last ??= msg
        const files = filesOf(id,msg)
        if (files.length) return {last, fileTurn:{messageId:msg.id,files}}
      }
      return {last}
    }
    const {nodes, contentGeneration} = session.surface
    const previous = states.get(session)
    const appendOnly = previous && previous.generation === contentGeneration && previous.boundary === boundary &&
      previous.count <= nodes.length && nodes[previous.count - 1] === previous.tail
    if (appendOnly && previous.count === nodes.length) return previous.result

    let last, fileTurn
    const stack = nodes.slice(appendOnly ? previous.count : 0)
    const visited = new Set()
    while (stack.length && !fileTurn) {
      const seq = stack.pop()
      if (visited.has(seq)) continue
      visited.add(seq)
      const event = session.eventAt(seq)
      if (event?.type !== 'user/message') continue
      if (boundary && (boundary.seq != null ? seq < boundary.seq : event.time <= boundary.time)) continue
      const kind = event.data.source?.kind
      if (kind === 'compact-checkpoint' && event.surfaceOp?.op === 'replace') {
        const refs = event.sourceEventSeqs
        if (!Array.isArray(refs) || refs.length < 3 || !(refs[0] < refs[1] && refs[1] < seq)) continue
        const summary = session.eventAt(refs[1])
        const start = session.eventAt(refs[0])
        const id = event.data.source.compactionId
        const span = summary?.data.shadowedSeqs
        if (!id || start?.type !== 'compaction/start' || start.data.compactionId !== id ||
            summary?.type !== 'compaction/summary' || summary.data.compactionId !== id ||
            !Array.isArray(span) || span.length !== refs.length - 2 ||
            span[0] !== event.surfaceOp.startSeq || span.at(-1) !== event.surfaceOp.endSeq ||
            !span.every((s,i) => Number.isInteger(s) && s >= 0 && s < refs[0] && s === refs[i+2])) continue
        for (const original of span) stack.push(original)
      } else if (kind === 'user') {
        const msg = session.deriveEventMessage(event)
        if (!msg || msg.source?.kind !== 'user') continue
        last ??= msg
        const files = filesOf(id,msg)
        if (files.length) fileTurn = {messageId:msg.id,files}
      }
    }
    const result = {last:last ?? (appendOnly ? previous.result.last : undefined),
                    fileTurn:fileTurn ?? (appendOnly ? previous.result.fileTurn : undefined)}
    states.set(session,{boundary,generation:contentGeneration,count:nodes.length,tail:nodes.at(-1),result})
    return result
  }
}
