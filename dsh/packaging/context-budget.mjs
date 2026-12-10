// For pressure scheduling a declared output ceiling may be as large as the
// entire window. Reserve at most half here. This does not change the model call.
export function pressureBudget(window, requestedOutput, headroom) {
  const messageBudgetTokens = window - Math.min(requestedOutput, Math.floor(window / 2))
  const fittedHeadroom = Math.min(headroom, Math.floor(window / 8), Math.floor(messageBudgetTokens / 4))
  return {messageBudgetTokens, pressureBudgetTokens:messageBudgetTokens - fittedHeadroom}
}

export function summaryBudget(configured, info) {
  const window = info.context?.contextWindow
  return Math.min(configured, info.defaultMaxTokens ?? configured,
    window > 0 ? Math.max(1, Math.floor(window / 8)) : configured)
}

export function patchContextBudget(source, one) {
  const budget = 'const messageBudgetTokens = contextWindow - reservedCompletionTokens;'
  let result = one(source, budget,
    'const {messageBudgetTokens, pressureBudgetTokens} = pressureBudget(contextWindow, reservedCompletionTokens, policy.headroomTokens);')
  result = one(result, 'const pressureBudgetTokens = messageBudgetTokens - policy.headroomTokens;', '')
  // A resumed, oversized conversation may need several balanced reductions.
  // Bound the selected prefix as well as preserving the recent verbatim tail.
  const select = 'selectCompactableRange(agent.session, measurement, spec.retainTokens)'
  result = one(result, select,
    'selectCompactableRange(agent.session, measurement, Math.max(spec.retainTokens, measurement.totalTokens - spec.thresholdTokens))')
  const overflow = 'const range = selectCompactableRange(agent.session, measurement, 0);'
  result = one(result, overflow,
    `const info = await this.ctx.llm.resolveModelInfo(header.config.provider, header.config.model, signal);
       const window = info.context?.contextWindow;
       const fit = window > 0 ? resolveCompactSpec(resolveTargetPolicy(this.config, header.config), window,
         reservedCompletionTokens(header, info.defaultMaxTokens)).thresholdTokens : measurement.totalTokens;
       const range = selectCompactableRange(agent.session, measurement, Math.max(0, measurement.totalTokens - fit));`)
  const resolver = 'const assembler = new BlockAssembler();'
  result = one(result, resolver,
    'const info = await ctx.llm.resolveModelInfo(target.provider, target.model, signal);\n' +
    'const summaryMaxTokens = summaryBudget(config.maxTokens, info);\n' + resolver)
  // The request and its durable record must report the same effective limit.
  result = one(result, 'maxTokens: config.maxTokens,\n\t\tsessionId:', 'maxTokens: summaryMaxTokens,\n\t\tsessionId:')
  result = one(result, 'maxTokens: config.maxTokens,\n\t\t...assembler.usage', 'maxTokens: summaryMaxTokens,\n\t\t...assembler.usage')
  return pressureBudget.toString() + '\n' + summaryBudget.toString() + '\n' + result
}

// The upstream SDK always subtracts 4,096 tokens before fitting an output.
// Scale that margin on smaller models so even an empty 4K chat has room.
export function patchSmallWindowSafety(source, one) {
  return one(source, 'estimateContextTokens(context).tokens - CONTEXT_SAFETY_TOKENS',
    'estimateContextTokens(context).tokens - Math.min(CONTEXT_SAFETY_TOKENS, Math.floor(model.contextWindow / 16))')
}
