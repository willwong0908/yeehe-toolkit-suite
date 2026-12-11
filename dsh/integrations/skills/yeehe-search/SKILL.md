---
name: yeehe-search
description: 批量搜索多个 Excel 或按选定表头合并为一个工作簿。
---

跨工作簿检索单元格、按字段合并并保留来源时使用 yeehe_search。folder 相对于当前会话工作区，当前文件夹用 "."。查文件名或搜索普通文本使用 DSH 原生搜索。
- search {folder,query,limit} 返回命中行、列、表名和原文，有限额时标明可能还有结果。
- scan {folder} 返回文件与实际表头。询问需要保留的字段以及顺序，用户已指定时直接执行。
- merge {folder,headers:["原文","译文"],keepFormat:true} 创建合并结果，保留每行来源。回报合并行数和工作区相对输出路径。不要把输出目录当数据源。status {} 可查看最近的合并，status {taskId:outputFile} 可查看指定的合并。
