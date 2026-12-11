---
name: yeehe-translation
description: 选段试译、手选行翻译、术语与记忆查询、续译和项目风格学习。
---

用户要求试译某段或筛选离散条目时，按其指定范围取原文；行列坐标可以仅标明选段出处。所选模型试译用 `yeehe_translation_batch`。项目选了术语库或记忆库时，先用 `yeehe_translation_references` 查本批原文，传回对应的 batchId 和 row。独立批次可并行，最多四批。整份附件直接用整表或整文件翻译工具，后台会完成查库、分批和导出。

试译返回 running 后结束本轮等待通知。要取回结果时用 `yeehe_translation_batch_status` 查询原 resumeBatchId。按用户要求续译缺行时沿用该编号；回执待核对时保留原批次。手动结果需要回填时，用完整原文的坐标和生成编号调用 `yeehe_translation_export`，将译文一次写入副本。

用户明确提出长期偏好时，用 `yeehe_translation_context` 的 settingsOnly 查看现有项目风格，然后用 `yeehe_translation_learn_style` 复用或补充适用规则。
