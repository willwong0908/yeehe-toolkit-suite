# 模型容量核验

核验日期为 2026-12-10。机器可读数据与来源位于 services/model_relay/model-capabilities.json。数值按实际 API 协议记录，输入、思考和输出仍共同受上下文容量约束。

| 线路及模型 | 上下文 token | 最大输出 token |
| --- | ---: | ---: |
| 方舟 doubao-seed-2.0-mini | 262144 | 131072 |
| 方舟 doubao-seed-evolving / doubao-seed-2.1-pro / lite | 1048576 | 262144 |
| 方舟 GLM-5.3-Flash | 1048576 | 131072 |
| 方舟 Kimi K3.1 Pro | 1048576 | 1048576 |
| 方舟 DeepSeek V4.1 Flash Economy | 1048576 | 393216 |
| 原生 DeepSeek Flash / V4 Pro | 1048576 | 393216 |
| Rayin GPT-6.1 Terra / GPT-6.2 Sol | 1050000 | 128000 |
| Rayin Claude Sonnet 5.5 | 1000000 | 128000 |
| Rayin Gemini 3.8 Flash / 4 Hydrogen / 4 Neon | 1048576 | 65536 |

原生 DeepSeek 的 /models 在线返回上下文和输出字段，与官方规格一致。Rayin 的各组 /models 只返回模型 ID，采用官方同步接口规格，并逐条通过现有线路验证最大输出参数被接受。Hydrogen 首次出现读超时，随后低思考短答测试以 stop 完整结束。参数被接受不能证明已在该线路生成过同等长度的内容，本轮未构造百万 token 输入或让各模型生成到全部理论上限。

方舟旧 /api/plan/v3/models 对本次模型发现请求返回 401，短答的实际推理接口可用。ark-code-latest 长输出实际返回的模型 ID 仍为 auto，无法仅凭该回执定位控制台后端。因此 Auto 的默认共同容量为 262144/131072，与主备线路共同支持的能力一致；确认控制台后端后可通过受限的 alias_of 配置提高到该实际模型容量。

## 线上传输验证

现有广州线路中，各已开放的具名模型和 Auto 均接受了按对应最大输出发出的短答测试。长输出使用独立合成任务，要求按顺序输出 1 至 4000，逐项验证没有省略。Auto 完整返回全部 4000 行，以 stop 结束，上游报告 39676 completion token，耗时 468.09 秒；Sonnet 也完整返回，上游报告 6277 completion token，耗时 49.25 秒。该测试含模型推理消耗，不能作为真实业务翻译速度或各模型完整边界的证明。

## 自动恢复验证

在原生桌面 Session 和 BasicCompactionEngine 上，模拟首次截断后改用更小的完整前缀并成功建立检查点。另模拟两次摘要均截断，再发送九次相同前缀的压力事件，摘要调用次数不再增加。原始对话在失败时保留。原生适配器在 resolve/prepare 阶段获得网关模型容量，摘要请求按实际输出上限发出。正常结束、用户中止、批次部分成功及显式自定义额度分别回归。
