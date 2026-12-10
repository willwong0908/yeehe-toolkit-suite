// Injected into the pinned native pressure path. Explicit compaction and real
// context-overflow recovery each have their own native path.
export function pressureBackoff() {
  const failures = new WeakMap()
  return {
    clear(agent) { failures.delete(agent) },
    async run(agent, range, _tokens, compact, route) {
      const generation = agent.session.surface.replaceGeneration
      const previous = failures.get(agent)
      // Keep a failed prefix blocked for this turn until its surface changes.
      if (previous && previous.route === route && previous.start === range.start &&
          previous.generation === generation) return null
      failures.delete(agent)
      try {
        return await compact()
      } catch (error) {
        if (['MAX_TOKENS','CONTEXT_WINDOW_EXCEEDED'].includes(error?.code)) {
          failures.set(agent, {route, start:range.start, generation})
        }
        throw error
      }
    },
  }
}

export function patchPressureBackoff(source, replaceOne) {
  const call = 'result = await this.compactRegion(range.start, range.end, agent, signal);'
  const patched = replaceOne(source, call,
    `if (!requireBelowThreshold) {
       const compacted = await yeehePressure.run(agent, range, measurement.totalTokens,
         () => this.compactRegion(range.start, range.end, agent, signal), targetKey, spec.contextWindow);
       if (compacted === null) return result;
       result = compacted;
     } else { ${call} }`)
  return 'const yeehePressure = (' + pressureBackoff.toString() + ')();\n' +
    replaceOne(patched, 'if (status === "idle") this.overflowRetries.delete(agent);',
      'if (status === "idle") { this.overflowRetries.delete(agent); yeehePressure.clear(agent); }')
}

function mainModelReply(options, model) {
  return options.purpose === undefined && (options.maxTokens ?? model.maxTokens) > 1
}

// Run pi-ai's own output-limit calculation on the converted request.
export function replyOutOfRoom(options, model, context, clampMaxTokensToContext) {
  return mainModelReply(options, model) &&
    clampMaxTokensToContext(model, context, options.maxTokens ?? model.maxTokens) === 1
}

export function noReplyFailure(message) {
  if (message.stopReason !== 'length' ||
      message.content.some(block => block.type === 'toolCall' || (block.type === 'text' && block.text.trim()))) return
  return {kind:'error', failure:{code:'YEEHE_MODEL_REPLY_TRUNCATED',
    message:'模型已达到本次输出上限，未生成可显示的回复。请在新会话中重新附上文件，或切换模型后重试。'}}
}

export function patchContextGuard(source, replaceOne) {
  const stream = 'const iterator = toStreamChunks(snapshot.models.streamSimple(model, context, {'
  const patched = replaceOne(source, stream,
      `if (replyOutOfRoom(options, model, context, clampMaxTokensToContext)) {
         throw new LlmError("当前会话过长，已没有足够空间生成回复。请在新会话中重新附上文件，或切换到支持更长上下文的模型。", CONTEXT_WINDOW_EXCEEDED_CODE);
       }
       ${stream}`)
  const signature = 'async function* toStreamChunks(events, contextWindow, callerSignal, requestedModel, prefixDigest'
  const invoke = '}), model.contextWindow, options.signal, model.id, digest'
  const reason = 'reason: mapStopReason(event.message, contextWindow),'
  const handled = replaceOne(replaceOne(patched, signature, signature + ', checkReply'),
    invoke, invoke + ', mainModelReply(options, model)')
  // If the server spent all output on reasoning despite our local estimate,
  // preserve the metered usage and report the interruption without retrying.
  return 'import { clampMaxTokensToContext } from "@earendil-works/pi-ai/api/simple-options";\n' +
    [mainModelReply,replyOutOfRoom,noReplyFailure].map(fn=>fn.toString()).join('\n') + '\n' +
    replaceOne(handled, reason, 'reason: (checkReply ? noReplyFailure(event.message) : undefined) ?? mapStopReason(event.message, contextWindow),')
}
