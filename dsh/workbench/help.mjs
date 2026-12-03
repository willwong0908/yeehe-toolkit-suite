import {defineTool} from '@deepseek-ai/dsh-tools'

// Plugin documentation is public in every chat; the tools that perform the
// operations keep their own project and account checks.
export function installHelp(ctx) {
  const topics = new Map()
  function registerHelp(topic, entry, guide, {inGeneralChat = false, prerequisite} = {}) {
    if (topics.has(topic)) throw Error('重复的功能说明：' + topic)
    topics.set(topic, {topic, entry, guide, inGeneralChat, ...(prerequisite ? {prerequisite} : {})})
    return () => topics.delete(topic)
  }
  registerHelp('通用对话', '侧栏「新会话」，或在「工作区」继续已有对话。',
    '可以直接问问题、请助手起草或润色消息、整理交接记录，也可以说出当前工作区文件名及期望的结果。介绍专门工具时，按目录的两组各举例，明确哪些可以在这里做，哪些需要先点侧栏功能并选项目或群。', {inGeneralChat:true})
  registerHelp('文件处理', '在通用对话的输入框添加文件，或指定当前工作区内的文件。',
    '例如总结一份交接文档、从表格中整理待办、把内容整理成新文件。说明要处理哪份文件、处理范围和希望得到的格式；文字结果在对话中查看，生成文件后可按回复中的位置打开。', {inGeneralChat:true})

  function catalog() {
    const direct = [], scoped = []
    for (const {topic, entry, inGeneralChat} of topics.values()) {
      const group = inGeneralChat ? direct : scoped
      group.push({topic, entry})
    }
    return {'通用对话可直接使用':direct, '需先进入左侧功能并选择项目或群':scoped}
  }
  ctx.tools.register(defineTool({
    name: 'yeehe_help',
    description: '查阅译禾小助手已启用功能的用户指南。询问怎么用、从哪里开始、能做什么或去哪里看结果时使用。',
    parameters: {topic: {type:'string', description:'功能名称，例如 AI 翻译、操作 memoQ。省略时返回通用对话说明及入口列表。'}},
    output: {schema:{type:'object',additionalProperties:true},render:(_args,value)=>[{type:'text',text:JSON.stringify(value)}]},
    execute: async ({topic = '通用对话'}) => {
      const guide = topics.get(topic.trim())
      if (!guide) return {topics:catalog()}
      return guide.topic === '通用对话' || guide.topic === '文件处理' ? {...guide, topics:catalog()} : guide
    },
  }))
  ctx.systemPrompt.section({
    name: 'yeehe-feature-help', order: 215,
    text: () => '译禾小助手用法咨询：用户问某功能怎么用、能做什么、结果在哪里（包括开场气泡）且未要求实际执行时，先用 yeehe_help 查对应主题：'
      + [...topics.keys()].join('、')
      + '。只根据返回的说明，用简短中文说清入口、怎么做、结果在哪。若有 prerequisite，第一步须完整说明这项使用前提，保留具体权限名称。示例须标明使用入口。介绍以步骤或结果收尾，不索要文件和账号，不承诺跨入口代办。仅介绍用法时不要查看工作区、源码、配置或账号，也不要调用业务工具。用户明确委托实际任务时照常使用相应工具。',
  })
  return registerHelp
}
