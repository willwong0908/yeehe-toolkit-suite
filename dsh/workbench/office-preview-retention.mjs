/** PTC forwards rendered Office pages as synthetic user messages. Retain the
 * initial visual inspection, then use DSH's persistent per-occurrence offload.
 * Captions, paths and user-uploaded images stay available. */
function renderSignature(blocks) {
  if (!Array.isArray(blocks)) return
  const header = blocks[0]?.text
  const match = typeof header === 'string' && /^Rendered (\d+) images? of .+ \(\d+ in the document\) at [\d.]+ DPI\./u.exec(header)
  if (!match) return
  const images = blocks.filter(block => block.type === 'image').map(block => block.attachment?.attachmentId)
  if (!images.length || images.length !== Number(match[1]) || images.some(id => !id)) return
  return JSON.stringify([header, images])
}

function inspectedPreviews(messages, status) {
  const candidates = new Map()
  let hasLaterReply = false
  for (let i = messages.length - 1; i >= 0; i--) {
    const message = messages[i]
    if (message.role === 'assistant' && message.source?.kind === 'model') {
      hasLaterReply = true
      continue
    }
    if (message.role !== 'user' || message.source?.kind !== 'ptc-mode') continue
    if (!message.content.some(block => block.type === 'image' && !block.offloaded)) continue
    const signature = renderSignature(message.content)
    if (!signature) continue
    if (status) status.retained = true
    if (hasLaterReply) candidates.set(message.id, { signature, message })
  }
  return candidates
}

// Verify the native tool dispatch as well as the message, even on a restored
// session. Content resembling office_render captions is insufficient by itself.
export function consumedOfficePages(events, messages) {
  const candidates = inspectedPreviews(messages)
  if (!candidates.size) return []
  const targets = []
  const rendered = new Set()
  for (const { seq, type, data } of events) {
    if (type === 'turn/start') {
      rendered.clear()
      continue
    }
    if (type === 'tool/ptc-dispatch' && data.name === 'office_render' && data.isError === false) {
      const signature = renderSignature(data.content)
      if (signature) rendered.add(signature)
    }
    if (type !== 'user/message' || data.source?.kind !== 'ptc-mode') continue
    const candidate = candidates.get(data.id)
    if (!candidate || !rendered.has(candidate.signature) || candidate.signature !== renderSignature(data.content)) continue
    const images = candidate.message.content.filter(block => block.type === 'image')
    const imageIndexes = images.flatMap((image, i) => image.offloaded ? [] : [i])
    if (imageIndexes.length) targets.push({ seq, imageIndexes })
  }
  return targets
}

export function installOfficePreviewRetention(ctx) {
  // A fresh session object (including one restored after a restart) is scanned
  // once. Ordinary new chat messages then incur no history scan or copy.
  const emptyAtGeneration = new WeakMap()
  ctx.on('session/event', (session, event) => {
    if (event.type === 'user/message' && event.data.source?.kind === 'ptc-mode' && renderSignature(event.data.content)) {
      emptyAtGeneration.delete(session)
    }
  }, {global: true})
  ctx.on('agent/pre-step', async ({ agent, modelSelection, signal }, next) => {
    if (signal?.aborted || modelSelection?.provider !== 'yeehe-auto') return next()
    const session = agent.session
    const generation = session.surface.contentGeneration
    if (emptyAtGeneration.has(session) && emptyAtGeneration.get(session) === generation) return next()
    const status = { retained: false }
    const candidates = inspectedPreviews(session.deriveMessages(), status)
    if (!status.retained) emptyAtGeneration.set(session, generation)
    if (!candidates.size) return next()
    try {
      const query = ctx.get('sessionQuery')
      if (query) {
        const { events } = await query.readSession(session.id)
        if (!signal?.aborted) {
          // The surface may have changed during the async read.
          const current = new Set(session.surface.nodes)
          const targets = consumedOfficePages(events, session.deriveMessages()).filter(target => current.has(target.seq))
          if (targets.length) session.append('image/offload', { targets })
        }
      }
    } catch {
      ctx.logger?.warn('Office 预览已保留，本轮继续使用当前会话。')
    }
    return next()
  }, {global: true, prepend: true})
}
