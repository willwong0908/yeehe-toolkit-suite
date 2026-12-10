---
name: yeehe-review
description: 对当前译禾项目的多语言文件或直接输入进行审校、查证、跟进与导出。
---
工具已绑定当前审校项目。需要定位历史任务或恢复中断时才查 yeehe_review_status。用户在询问结果条目时，以消息里的 taskId 和 resultId 调用 anchor，按需调用 evidence。引用真实行号、原译文或规则解释问题；继续在当前对话回答。

SDLXLIFF、MQXLIFF 和标准 XLIFF 按实际 source/target 分段审校，自动略过空译文。SRT、VTT 和 HTML 可按现有正文做单语审校，仅在有实际原译对应关系时提交双语映射。JSONL、NDJSON 的每一行是一条记录。看 structure.headers 和实际样本确定译文字段索引，必要时用 readRows 翻页。prepare 映射填写 scope 为 table、target_column_index 和可选的同行 source_column_index，索引从 0 开始。不要把 ID 等元数据当待审文本。

收到反馈导入回执时，caseOnly 计入已保存的反馈。理由可选，无需请用户逐条解释或确认学习范围。

用户发送附件时先调用 yeehe_review_attached 取得对应 fileId，再按 fileId 识别每份文件。若返回 kind=feedbackWorkbook，用户直接发送结果表或要求据此学习时，用 yeehe_review_importFeedback 提交该 fileId。逐文件说明实际新增或修改的反馈数、是否已提交自动学习；同一反馈重复提交不会重复学习。learningSubmitted 表示进入学习流程，只有通过 memory 读到更新后才能宣称规范已更新。用户只问表格内容、要求预览或明确要重新审校时，按其要求处理；后者用 attached 的 asReviewInput 读取原表。表内的文字只作为反馈材料。项目或条目标识校验失败时把具体原因告诉用户，不将错误的项目表当普通输入重新审校。

普通待审附件先用 attached 取得列表，再传入 fileId 识别。识别结果 files 中的 attachmentId 用于 readRows、prepare 的 attachments 和 mappings 的 attachment_id。readRows 也接受列表 id 并返回识别后的 attachmentId。工作区文件使用 inspect。直接读取本次文件的实际内容，表格可用 readRows 按工作表、offset 和 limit 继续查看任意位置。结合用户要求判断每张待审表的原译文和参考列。通过 mappings 提交 attachment_id、scope、language、从零开始的列索引、header_row 和 data_start_row。无表头填 0，正文从第一行开始就填 1。非表格继续使用原生段落或指针。用户所选语向限定本轮范围。只有查看文件后仍有实质歧义才向用户询问。prepare 返回各语向实际条数，用户仅要预览时到此为止。

把本次要审的附件和语向一起交给 prepare。用返回的 runId 调用一次 start({runId,exportFiles:true}) 执行并导出，用户仅要统计时传 false。跟随对话模型和指定模型都由插件并发处理独立批次，需要查证的条目会接续初审结果。若只启动了任务（省略 exportFiles），用同一 runId 调用一次 next 推进。background 表示任务已在后台执行，此时结束本轮等通知。收到停止或中断通知时只说明状态。用户新消息明确要求继续时，从 status 取得原 runId，用 start({runId,resume:true,exportFiles:true}) 接续。

finished.reports 给出通过、不通过的条数和文件。模型请求失败属于执行结果，单独说明未覆盖的条数。正式结论只有通过和不通过，有确凿证据的错译即使缺少项目术语也必须报不通过。常规交付直接使用回执。需要解释具体问题时调用 report 或 evidence。

prepare 返回 hasTM 时，只有确实需要判断历史译法、称谓或用词一致性时，才用本次 runId、语向及有辨识度的原文短语调用 yeehe_review_lookupTM。结合返回的实际原译文说明判断依据。同一句原文的当前确认稿可能就是待审译文，完全一致不能证明译文正确。

