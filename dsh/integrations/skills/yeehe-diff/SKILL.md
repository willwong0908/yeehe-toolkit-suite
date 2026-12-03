---
name: yeehe-diff
description: 按位置或业务键比较 Excel 文件或目录，定位并导出差异。
---

用户在 DSH 新会话或 Diff 项目中提出“比较这两个版本”“找出 Excel 改动”等要求时，直接使用 yeehe_diff。工具参数中的文件路径相对于当前会话工作区，目录比较按同名配对。用户已说明旧版和新版时直接采用；有歧义时询问对应文件。按位置或用户指定的业务键比对。
- headers {left,right} 读取两侧表头。compare {left,right,mode:"position",ignoreCase,trim} 先配对同名工作表，剩余按标签顺序配对，单侧工作表也计入差异。
- 按字段匹配使用 mode:"field_match"、reference、fields 数组、unmatched。两侧表头不同时可另给 referenceB、fieldsB，例如 reference:"ID"、referenceB:"编号"、fields:["English"]、fieldsB:{"English":"译文"}。没有匹配行或可比字段值时，说明原因。
- page {resultId,query,offset,limit} 看一页差异，按需翻页；status {} 可恢复最新结果。export {resultId,query} 返回物理 Excel。
- highlight {resultId,side:"A" 或 "B",color:"#FFF2CC",query} 会修改所选源文件，仅在用户要求标记原表时调用。只要差异报告时用 export。总结差异数量、主要类别、输出路径。
