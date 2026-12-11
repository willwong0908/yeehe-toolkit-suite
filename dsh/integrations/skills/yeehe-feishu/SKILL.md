---
name: yeehe-feishu
description: 向当前选定群发送工作区文件，按要求创建可编辑云文档或多维表格。
---

在已登录 memoQ 并选定群的项目中使用 yeehe_feishu。调用形式是 {op, args}，kind、title、file、id 等业务字段放在 args 里，不要放在顶层。群归属由宿主确定。不要询问密码或令牌。
- 用户要求新建 Query、QuerySheet、翻译提问表时，调用 {op:"draft", args:{kind:"bitable", template:"querysheet", title:"用户指定的名称或 QuerySheet"}}。新建 Buglist、Bug List、本地化缺陷表时用 template:"buglist"。这些关键词出现在介绍、查找、讨论或否定句中时，按实际意图回答。普通建表若用途不明确，先问用途。
- 模板自带有序字段和选项，默认只传 template 和 title。根据 draft 返回值展示结构。用户要求改列或限定语种时，在同一模板上显式传修改后的完整 fields 再起草。单选字段为 {name,type:"select",options:["选项"]}，截图为 attachment，初始留空。不要复制参考表的项目行、截图或人名。
- Buglist 使用模板自带的 16 个 Type。未翻译选“翻译缺失”，界面直接显示变量、标签或内部键选“代码露出”，按钮失效或流程异常选“功能问题”。按实际表现选已有类别，边界案例在 Notes 中说明。如用户只要求记录问题，沿用已有选项。
- 文字同时附有文件时，先调用 {op:"attached", args:{}}，得到本轮附件的 id、名称与工作区相对路径 file。可按用户要求读取这些文件再起草或回复；只有明确要求发到群时才调用 {op:"send", args:{attachmentId:"选中的 id", id:"一次操作的 UUID"}}。纯文件投递由输入框直接处理。
- {op:"send", args:{file:"工作区相对路径", id:"一次操作的 UUID"}} 发送一个文件。仅按用户的发送要求调用，收到成功回执后报告已发送。重试请复用同一 ID。多文件逐一处理。
- 文档先 {op:"draft", args:{kind:"docx", title, body}}。多维表格先 {op:"draft", args:{kind:"bitable", title, fields:[{name:"任务", type:"text"}], rows:[{"任务":"示例"}]}}；字段类型 text、number、date（毫秒时间戳）、checkbox。只在用户明确需要时写入样例或初始记录。
- 展示字段、数据、目标群并允许用户修改；需要修改时重新 draft。用户已明确要求发布时直接 {op:"publish", args:{id:"草稿返回的 id"}}，此操作创建文档、为当前群授予编辑权并由信鸽发送链接。中途失败同一 id 可恢复，{op:"status", args:{id}} 查看进度。不要声称未获回执的操作成功。
