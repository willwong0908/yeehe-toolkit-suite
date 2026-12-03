---
name: yeehe-search
description: 批量搜索多个 Excel 或按选定表头合并为一个工作簿。
---

用户在 DSH 新会话或跨 Excel 项目中提出“在所有表里找这个词”“合并各文件的指定列”等要求时，直接使用 yeehe_search。folder 为相对于当前会话工作区的目录，当前文件夹用 "."。
- search {folder,query,limit} 返回命中行、列、表名和原文，有限额时标明可能还有结果。
- scan {folder} 返回文件与实际表头。询问需要保留的字段以及顺序，用户已指定时直接执行。
- merge {folder,headers:["原文","译文"],keepFormat:true} 创建合并结果，保留每行来源。回报合并行数和工作区相对输出路径。不要把输出目录当数据源。status {} 可查看最近的合并，status {taskId:outputFile} 可查看指定的合并。
