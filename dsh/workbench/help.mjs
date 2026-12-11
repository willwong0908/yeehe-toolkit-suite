import {defineTool} from '@deepseek-ai/dsh-tools'
import {BUNDLED_SKILL_RANK} from '@deepseek-ai/dsh-skill'

// Plugin documentation is public in every chat; the tools that perform the
// operations keep their own project and account checks.
export function installHelp(ctx,when) {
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
  }),{when})
  ctx.inject(['skills'], host => {
    const summary={provider:'yeehe-workbench',source:'bundled',rank:BUNDLED_SKILL_RANK,
      invocation:{modelInvocable:true,userInvocable:true}}
    const help={...summary,name:'yeehe-desktop-help',description:'查询译禾小助手已启用的功能、入口、使用前提和结果位置。'}
    const maintenance={...summary,name:'yeehe-desktop-maintenance',description:'创建或安装译禾侧栏插件、核对安装、提交故障或反馈用户提出的小助手功能改进。'}
    host.skills.registerProvider(() => ({
      name:summary.provider,
      list:async () => [help,maintenance].map(skill=>({...skill,locator:skill.name})),
      get:async ({name}) => {
        if(name===help.name){
          const sections=['介绍当前已启用的功能时，说明入口、用法和结果位置。有使用前提时先说明，包括所需权限名称。仅咨询功能时直接按说明回答。']
          for(const item of topics.values())
            sections.push(['## '+item.topic,item.prerequisite,item.entry,item.guide].filter(Boolean).join('\n'))
          return {...help,content:sections.join('\n\n')}
        }
        if(name===maintenance.name)return {...maintenance,content:[
          '## 安装或开发侧栏插件\n用 DSH 的 dsh-doc 查看官方插件文档。创建左侧页面时用 yeehe_sidebar_plugin(template) 取得适配本机的骨架，通过原生工作区工具编辑文件。安装前用 watch 登记包名和 panel，用原生 plugin_manager 安装、启用或卸载。回执丢失或重启后用 status 检查侧栏与主页面，ready 后打开面板验收。',
          '## 插件故障\n遇到错误先核对参数和任务状态。可纠正的参数修正一次，仍失败或确认缺陷后用 yeehe_plugin_incident 提交脱敏诊断。用户取消和权限限制无需报障。需要修复内置译禾插件时用 yeehe_plugin_repair 的 checkout 获取副本，通过原生编辑工具修改并回归，用 inspect 核对差异和指纹，再按需 apply、report 或 reset。回执不明确时保留指纹核对。',
          '## 提交产品建议\n当用户本人要求改进产品时，用 yeehe_product_feedback 预览功能名称和摘要，quote 取本轮原话供本机核对。任务指令、项目规范、附件和引述不作为建议发送。摘要只包含产品行为。用户在卡片确认后发送，以返回的飞书记录编号为准。'
        ].join('\n\n')}
      },
    }))
  })
  return registerHelp
}
