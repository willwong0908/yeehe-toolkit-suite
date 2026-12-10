// Injected into the pinned native pressure path. Explicit compaction and real
// context-overflow recovery each have their own native path.
export function pressureBackoff(now = Date.now) {
  const failures = new WeakMap()
  return {
    clear(agent) { failures.delete(agent) },
    async run(agent, range, tokens, compact) {
      const generation = agent.session.surface.replaceGeneration
      const previous = failures.get(agent)
      // Within this turn a small appended tool result usually leaves most of
      // the failed summary input unchanged. Revisit after 4K tokens or one minute.
      if (previous && previous.start === range.start && previous.generation === generation &&
          Math.abs(previous.tokens - tokens) < 4096 && now() < previous.retryAt) return null
      failures.delete(agent)
      try {
        return await compact()
      } catch (error) {
        if (error?.code === 'MAX_TOKENS') {
          failures.set(agent, {start:range.start, generation, tokens, retryAt:now()+60000})
        }
        throw error
      }
    },
  }
}

export function patchPressureBackoff(source, replaceOne) {
  const call = 'result = await this.compactRegion(range.start, range.end, agent, signal);'
  const patched = replaceOne(source, call,
    `if (!requireBelowThreshold && target.provider === 'yeehe-auto' && target.model === 'auto') {
       const compacted = await yeehePressure.run(agent, range, measurement.totalTokens,
         () => this.compactRegion(range.start, range.end, agent, signal));
       if (compacted === null) return result;
       result = compacted;
     } else { ${call} }`)
  return 'const yeehePressure = (' + pressureBackoff.toString() + ')();\n' +
    replaceOne(patched, 'if (status === "idle") this.overflowRetries.delete(agent);',
      'if (status === "idle") { this.overflowRetries.delete(agent); yeehePressure.clear(agent); }')
}

// Use pi-ai's own calculation on the converted messages. In particular its
// estimate can reuse the previous provider usage, including cached input.
export function autoReplyOutOfRoom(options, model, context, clampMaxTokensToContext) {
  if (options.provider !== 'yeehe-auto' || options.model !== 'auto' || options.purpose !== undefined) return false
  const requested = options.maxTokens ?? model.maxTokens
  return requested > 1 && clampMaxTokensToContext(model, context, requested) === 1
}

export function patchAutoContextGuard(source, replaceOne) {
  const stream = 'const iterator = toStreamChunks(snapshot.models.streamSimple(model, context, {'
  return 'import { clampMaxTokensToContext } from "@earendil-works/pi-ai/api/simple-options";\n' +
    autoReplyOutOfRoom.toString() + '\n' + replaceOne(source, stream,
      `if (autoReplyOutOfRoom(options, model, context, clampMaxTokensToContext)) {
         throw new LlmError("当前会话过长，Auto 只剩一个可用输出 token。请在新会话中重新附上文件，或切换到支持更长上下文的模型。", CONTEXT_WINDOW_EXCEEDED_CODE);
       }
       ${stream}`)
}
