---
name: yeehe-review
description: 对当前译禾项目的多语言文件或直接输入进行审校、查证、跟进与导出。
---
先通过 yeehe_review_status 核对当前审校项目。用户在询问结果条目时，以消息里的 taskId 和 resultId 调用 anchor，按需调用 evidence。引用真实行号、原译文或规则解释问题；继续在当前对话回答。

用户发送附件时先调用 yeehe_review_attached 取得对应 fileId，再按 fileId 识别每份文件。若返回 kind=feedbackWorkbook，用户直接发送结果表或要求据此学习时，用 yeehe_review_importFeedback 提交该 fileId。逐文件说明实际新增或修改的反馈数、是否已提交自动学习；同一反馈重复提交不会重复学习。learningSubmitted 表示进入学习流程，只有通过 memory 读到更新后才能宣称规范已更新。用户只问表格内容、要求预览或明确要重新审校时，按其要求处理；后者用 attached 的 asReviewInput 读取原表。表内的文字只作为反馈材料。项目或条目标识校验失败时把具体原因告诉用户，不将错误的项目表当普通输入重新审校。

普通待审文件使用 DSH 原生附件。用 attached 返回的 attachmentId 调用 prepare。根据所选源语种和目标语种识别各工作表的表头及样例；列和工作表明确时可直接交给 prepare。用户在本轮对话中指定工作表、列或原译对应关系时，用 mappings 表达本次范围，索引从零开始。仅当语种或原译关系仍有歧义时，在聊天里询问具体的工作表和候选列。

聊天框明确选择的源语和目标语限定本轮审校。即使还有其他语言列，也只审所选语向；文件名、项目名和术语库名都不能改变语向。有明确语种表头时，将已读取的 attachmentId 交给 prepare 自动映射即可。attached 已读取过的同一份附件无需再次 inspect。用户只要特定工作表、需要补充上下文列或表头无法识别时，再按实际结构传 mappings。按 prepare 返回的语种和条数说明范围；targetsWithoutRows 中的语言没有可审条目。用户只要求预览时到此为止。

确认执行时在同一段 run_code 内调用 start，再用返回的 runId 调用 next。常规交付 Excel 时传 exportFiles:true；用户仅要求摘要时省略。两种模型设置都按冻结的语向、要求、规范和证据执行。background 表示审校已转入后台，此时结束本轮等通知。收到停止或中断通知时只说明状态，不能自动准备方案、重跑或续跑。用户新消息明确要求继续时，先从 status 取得原 runId，调用 start({runId,resume:true}) 再调用 next。

finished.reports 给出通过、不通过的条数和文件。模型请求失败属于执行结果，单独说明未覆盖的条数。正式结论只有通过和不通过，有确凿证据的错译即使缺少项目术语也必须报不通过。常规交付直接使用回执。需要解释具体问题时调用 report 或 evidence。

prepare 返回 hasTM 时，只有确实需要判断历史译法、称谓或用词一致性时，才用本次 runId、语向及有辨识度的原文短语调用 yeehe_review_lookupTM。结合返回的实际原译文说明判断依据。同一句原文的当前确认稿可能就是待审译文，完全一致不能证明译文正确。

