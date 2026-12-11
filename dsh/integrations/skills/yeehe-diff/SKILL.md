---
name: yeehe-diff
description: 按位置或业务键比较 Excel 文件或目录，定位并导出差异。
---

按业务键或位置比对工作簿、配对目录、生成译禾差异报告时使用 yeehe_diff。调用形式是 {op, args}，left、right、folder 等业务字段放在 args 里，不要放在顶层。文件路径相对于当前会话工作区。用户已说明旧版和新版时直接采用，有歧义时询问对应文件。普通文本改动可用 DSH 原生读写与搜索查看。
- {op:"headers", args:{left, right}} 读取两侧表头。{op:"compare", args:{left, right, mode:"position", ignoreCase, trim}} 先配对同名工作表，剩余按标签顺序配对，单侧工作表也计入差异。
- 按字段匹配使用 {op:"compare", args:{left, right, mode:"field_match", reference, fields, unmatched}}。两侧表头不同时可另给 referenceB、fieldsB，例如 reference:"ID"、referenceB:"编号"、fields:["English"]、fieldsB:{"English":"译文"}。没有匹配行或可比字段值时，说明原因。
- {op:"page", args:{resultId, query, offset, limit}} 看一页差异，按需翻页；{op:"status", args:{}} 可恢复最新结果。{op:"export", args:{resultId, query}} 返回物理 Excel。
- {op:"highlight", args:{resultId, side:"A" 或 "B", color:"#FFF2CC", query}} 会修改所选源文件，仅在用户要求标记原表时调用。只要差异报告时用 export。总结差异数量、主要类别、输出路径。
