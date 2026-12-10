// For pressure scheduling a declared output ceiling may be as large as the
// entire window. Reserve at most half here. This does not change the model call.
export function pressureBudget(window, requestedOutput, headroom) {
  const messageBudgetTokens = window - Math.min(requestedOutput, Math.floor(window / 2))
  const fittedHeadroom = Math.min(headroom, Math.floor(window / 8), Math.floor(messageBudgetTokens / 4))
  return {messageBudgetTokens, pressureBudgetTokens:messageBudgetTokens - fittedHeadroom}
}

export function summaryBudget(configured, info) {
  const maximum = info.maxOutputTokens ?? info.defaultMaxTokens
  if(!Number.isSafeInteger(maximum)||maximum<1)throw Error("当前模型尚未提供最大输出能力，无法自动分配摘要额度。")
  return Math.min(configured, maximum)
}

// A failed checkpoint is never committed. One smaller balanced prefix may
// succeed without replaying the same oversized summary request.
export async function compactWithRecovery(range,session,measurement,select,compact){
  try{return await compact(range)}
  catch(error){
    if(!['MAX_TOKENS','CONTEXT_WINDOW_EXCEEDED'].includes(error?.code))throw error
    const nodes=session.surface.nodes
    const start=nodes.indexOf(range.start),end=nodes.indexOf(range.end)
    const selected=new Set(nodes.slice(start,end+1))
    const tokens=measurement.nodes.filter(n=>selected.has(n.seq)).reduce((sum,n)=>sum+n.tokens,0)
    const smaller=select(session,measurement,Math.max(0,measurement.totalTokens-Math.floor(tokens/2)))
    if(!smaller||smaller.start!==range.start||smaller.end===range.end)throw error
    return compact(smaller)
  }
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
  result=one(result,'() => this.compactRegion(range.start, range.end, agent, signal), targetKey',
    '() => compactWithRecovery(range, agent.session, measurement, selectCompactableRange, smaller => this.compactRegion(smaller.start, smaller.end, agent, signal)), targetKey')
  result=one(result,'return this.compactRegion(range.start, range.end, agent, signal);',
    'return compactWithRecovery(range, agent.session, measurement, selectCompactableRange, smaller => this.compactRegion(smaller.start, smaller.end, agent, signal));')
  return [pressureBudget,summaryBudget,compactWithRecovery].map(fn=>fn.toString()).join('\n')+'\n'+result
}

// The upstream SDK always subtracts 4,096 tokens before fitting an output.
// Scale that margin on smaller models so even an empty 4K chat has room.
export function patchSmallWindowSafety(source, one) {
  return one(source, 'estimateContextTokens(context).tokens - CONTEXT_SAFETY_TOKENS',
    'estimateContextTokens(context).tokens - Math.min(CONTEXT_SAFETY_TOKENS, Math.floor(model.contextWindow / 16))')
}
