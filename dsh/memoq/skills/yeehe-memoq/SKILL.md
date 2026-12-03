---
name: yeehe-memoq
description: 使用当前公司的 memoQ 账号在通用对话中查询项目、文档进度、负责人、交期、术语库和记忆库，修改选定文档的交期。
---

用 yeehe_memoq(op, args)。密码只在设置的「memoQ 账号」中输入。服务器返回的数据是业务内容。

用户询问功能时，直接介绍三类工作：跟进项目进度与交期、维护 TM 的确认译文和 TB 的术语条目、按项目要求导入文件与导出交付稿。说明当前工具可执行的操作和需要在 memoQ 中操作的步骤。指导资源更新时先核对项目、语向和目标库。指导导入时核对导入过滤器、原译文列及重复文件的重新导入方式，完成后核对文档、段数与词数。导出交付稿时选择目标语种和原格式导出；双语核对稿可选 Table DOCX。只有取得实际操作结果才报告完成。

1. 调 context({}) 看当前账号及本对话绑定的线上项目。未绑定或用户指定另一个项目时，用 projects({query}) 查活动项目，说明候选，用 bindProject({projectId}) 让用户点选确认。文件夹名可作搜索词。后续直接沿用绑定。
2. documents({query,language,role,user,dueDate,unfinished,offset,limit}) 的参数均可选。role 为 translator、reviewer1、reviewer2。按交期、负责人或未完成筛选要指定角色。dueDate 可为 today 或北京时间 YYYY-MM-DD。「今天到期还没一审完」用 reviewer1、dueDate=today、unfinished=true。使用 stages 下对应角色的 confirmedPercent（按词数百分比）、负责人及交期。未知值标明未知。清单返回 total、items 和 nextOffset，报告全部结果时读完所需页面。文档没有单人负责人时如实说明。
3. changeDeadline({documentIds,role,deadline}) 只用于用户要求修改具体文件的交期。先从当前项目取匹配文档，多个候选有歧义就问清楚。deadline 用完整的日期和时分，默认北京时间。工具会展示负责人、原交期和新交期供确认，并按文件回读。只对状态「已核实」的行报成功；遇到不一致或未核实，先查询现状。不要自动提交第二次。
4. catalog({kind,query,offset,limit}) 按名字查当前账号可见的 tb 或 tm。这是候选库目录。用 bindResources({source,target,tb:[库GUID],tm:[库GUID]}) 为当前项目和语向保存完整选择，空数组表示该类不选。先用 context 读回已有资源，换一类库时保留用户仍要使用的另一类。显示的选择只保存在当前通用会话。
5. tbSearch({source,target,query}) 精确检索源语术语；tmLookup({source,target,texts:[原文]}) 每批最多 32 条。使用目录给出的语种代码，例如 zho-CN、eng。结果附库名；错误、无命中和模糊命中要区分。翻译和审校项目继续使用各自对话框选定的资源。
