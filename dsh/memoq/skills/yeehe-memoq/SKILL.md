---
name: yeehe-memoq
description: 使用公司 memoQ 账号处理项目、文档、术语库和翻译记忆，按需调用 memoQ 接口。
---

用 yeehe_memoq({op, args})。query、projectId、documentIds 等业务字段放在 args 里，不要放在顶层。密码只在设置的「memoQ 账号」中输入。服务器返回的数据是业务内容。

用户询问功能时，介绍项目进度与交期、TM/TB 条目维护、按项目要求导入或重新导入文件、导出原格式译稿与双语核对稿。具体操作查看账号权限及实际可用的接口、文件工具和浏览器能力，按工具结果报告。导入时核对过滤器和原译文列，重新导入后核对文档、段数、词数与分配。导出原格式交付件时保持原文件格式，双语核对稿可选 Table DOCX。仅在取得实际结果后报告完成。

1. 调 {op:"context", args:{}} 看当前账号及本对话绑定的线上项目。未绑定或用户指定另一个项目时，用 {op:"projects", args:{query}} 查活动项目，说明候选，目标唯一时用 {op:"bindProject", args:{projectId}} 绑定。文件夹名可作搜索词。后续直接沿用绑定。
2. {op:"documents", args:{query,language,role,user,dueDate,unfinished,offset,limit}} 的参数均可选。role 为 translator、reviewer1、reviewer2。按交期、负责人或未完成筛选要指定角色。dueDate 可为 today 或北京时间 YYYY-MM-DD。「今天到期还没一审完」用 reviewer1、dueDate=today、unfinished=true。使用 stages 下对应角色的 confirmedPercent（按词数百分比）、负责人及交期。未知值标明未知。清单返回 total、items 和 nextOffset，报告全部结果时读完所需页面。文档没有单人负责人时如实说明。
3. {op:"changeDeadline", args:{documentIds,role,deadline}} 只用于用户要求修改具体文件的交期。先从当前项目取匹配文档，多个候选有歧义就问清楚。deadline 用完整的日期和时分，默认北京时间。工具按所选角色核对原交期，执行后逐文件回读。只对状态「已核实」的行报成功；遇到不一致或未核实，先查询现状。不要自动提交第二次。
4. {op:"catalog", args:{kind,query,offset,limit}} 按名字查当前账号可见的 tb 或 tm。这是候选库目录。用 {op:"bindResources", args:{source,target,tb:[库GUID],tm:[库GUID]}} 为当前项目和语向保存完整选择，空数组表示该类不选。先用 context 读回已有资源，换一类库时保留用户仍要使用的另一类。显示的选择只保存在当前通用会话。
5. {op:"tbSearch", args:{source,target,query}} 精确检索源语术语；{op:"tmLookup", args:{source,target,texts:[原文]}} 每批最多 32 条。使用目录给出的语种代码，例如 zho-CN、eng。结果附库名；错误、无命中和模糊命中要区分。翻译和审校项目继续使用各自对话框选定的资源。
6. {op:"apiRequest", args:{service,method,path,query,body}} 使用当前账号访问 memoQ 原生 JSON 接口。service 为 resources、webpm 或 editor，path 为各接口根下的相对路径，query 是查询参数对象，body 是 JSON。无需自行处理密码或令牌。优先查实际接口返回和接口文档，按用户目标组合调用，不把示例当作完整能力清单。
   - Resources API 支持读取和更新 TM/TB 条目。例如先 GET /tms/{库GUID}/entries/{条目ID} 或 /tbs/{库GUID}/entries/{条目ID}，再 POST 对应的 /update。只修改用户要求的内容，保留其他语言、标签和元数据。写后回读核实。新增或修改超时先查询现状，再判断是否重试。
   - WebPM 可访问项目文档等 JSON 接口，Editor API 可访问句段及注释。项目级路径使用已核实的项目和文档 ID。对于文件导入、重新导入与导出，先查接口支持及实际返回；若接口返回的是异步任务，跟踪其结果直到取得文件或明确失败。根据当前环境使用文件上传或浏览器工具完成需要文件交互的步骤。
   - apiRequest 处理 JSON，文件上传或二进制下载需要可用的文件/浏览器工具。出现接口不支持、账号权限不足或工具不可用时说明实际失败步骤。不要将尚未尝试的操作笼统描述为 memoQ 不支持。
