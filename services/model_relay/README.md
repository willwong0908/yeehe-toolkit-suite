# 托管翻译与审校网关

复用广州业务网关 `https://biz.iyeely.com:28480`，在同一反向代理内单独加载本目录的 `nginx.location.conf`。上线后统一管理台入口为 `/`，旧书签 `/model-relay/admin` 跳转到首页，健康检查为 `/model-relay/health`。健康检查须返回服务名 `yeehe-model-relay` 和版本号 1。管理台使用服务器监控的同一份 HTTP Basic 登录，网关将凭据仅交给本机监控服务校验；翻译与审校接口验证网关令牌。

## 公司账号与 Agent Auto

日常账号分发与密码修改请使用管理台「用户管理」，飞书会同步变更。以下是独立本地账号工具与服务器方舟 Key 文件的维护命令。首次设置本地账号时可用 `--uid` 沿用该员工在用量表中的人员 ID。重设密码或停用账号会撤销其所有设备的登录会话。

```sh
export RELAY_DB="$HOME/.config/yeehe/model-relay/production.sqlite3"
venv/bin/python -m services.model_relay.accounts set staff01 --name '员工姓名'
venv/bin/python -m services.model_relay.accounts disable staff01
venv/bin/python -m services.model_relay.ark_key
```

最后一条命令在终端隐藏输入方舟共享套餐 Key，原子替换服务账号专用文件；下一次 Auto 请求即生效。服务的 `YEEHE_ARK_TEAM_KEY_FILE` 指向同一个文件，默认路径为 `~/.config/yeehe/model-relay/ark-team.key`。部署侧可以通过该变量指定其他路径。

新版桌面从 `POST /v1/account/login` 取得公司会话，用它访问具名模型和 `POST /agent/v1/chat/completions`。Auto 每次请求都优先使用方舟套餐的 `ark-code-latest`，在上游额度耗尽、欠费、认证失效、连接失败或服务不可用时回退一次到已配置的 DeepSeek。公司登录、每日预算、参数错误和内容审核仍按原请求处理。已开始输出或读超时的请求不会重新生成。下一次请求重新尝试方舟。

## Auto 路由和人员管理

管理台「模型管理 → 配置路由」可维护两条线路的共享 Key 和 DeepSeek 备用模型。留空保留原 Key，升级保留原有模型和凭据。Agent Auto 全天按同一顺序选择上游，按调用时段估算 DeepSeek 费用。方舟按套餐单次增量费用 0 元记录，同时统计 token。

AI 翻译与 AI 审校选择「跟随对话模型」时沿用 Agent。两个独立模型列表各自受管理台开关控制。方舟共享套餐提供 `doubao-seed-2.0-mini`、`kimi-k3.1-pro`、`glm-5.3-flash`。独立选项 `deepseek` 按北京时间分流，周一至周五 09:00–12:00、14:00–18:00（节假日除外）使用方舟 `deepseek-v4.1-flash-economy`，其余时间使用官方 `deepseek-flash`。用量按实际调用的上游模型登记。

「用户管理」提供开户、改名、改密码、删除与飞书同步状态。新账号留空密码会生成随机密码。账号变更和待同步数据在同一数据库事务中保存，待发送密码加密，飞书确认后清除。服务使用 `RELAY_STAFF_SHEET` 指向账号表的私有 JSON 配置，字段为 `app_token`、`table_id`、`url`、`allowed_members`。账号表必须关闭外部与链接共享，仅允许指定协作者，字段为「账号」「姓名」「登录密码」「人员 ID」。管理操作以广州服务为准。

首次导入使用 `python -m services.model_relay.seed_staff`，指定与遥测服务一致的 `FEISHU_BASE_APP_TOKEN` 和 `FEISHU_PM_MAPPING_TABLE_ID`。它仅读「人员」列，可重复运行；手动删除的已导入账号保持删除状态。

## 具名翻译与审校模型

同目录的 `rayin.rates.example.json` 是 2026-12-04 核对的渠道估价，可复制到仓库外作为初始配置。Gemini、Codex Pro 满血组和 Claude Kiro 企业组分别对应三条线路，单价已经含分组倍率。基础充值档 ¥10 到账 10 个账户余额单位，示例按该档折算人民币，不计大额充值赠额。切换上游分组时请重新核价。

Sonnet 费率取自 Kiro 企业组实际使用记录，缓存写入沿用该组观测到的单价。Hydrogen 的价目未列缓存写入价，若出现独立写入计数则暂按普通输入估算。Claude 线路仅提供 Sonnet。模板不含用户映射，外部中转模型由管理员显式启用，以上四个内置选项在首次接入对应凭据后默认开放。可在「模型开放 → 配置来源 / 添加 Key」修改 HTTPS 基站，拉取其 OpenAI 兼容模型目录，并分别选择翻译、审校用途。切换基站须重新填 Key。来源密钥保存在网关私有 SQLite 文件中，部署时使用 0700 数据目录、0077 umask 并限制备份访问。新增模型填写人民币/百万 token 的输入和输出价格，未提供缓存价时按普通输入估算。统计按北京时间汇总，成功请求计时从发出到完整返回，排队单列，升级之前的请求只计用量。

服务仅接收翻译与审校批次。使用 HTTPS 反向代理、一个 uvicorn worker 和持久磁盘上的 SQLite 数据库。反代关闭对 Authorization 和正文的日志记录，为上传大小设限。在仓库根目录运行以下命令。

```shell
python -m pip install fastapi uvicorn httpx cryptography
python -m services.model_relay.server fingerprint
python -m uvicorn services.model_relay.server:create_app --factory --host 127.0.0.1 --port 8210 --workers 1
```

部署密钥管理器提供 `RELAY_HMAC_SECRET`、`RELAY_ADMIN_TOKEN`（各自独立随机生成至少 32 字符）、`RAYIN_GEMINI_KEY`、`RAYIN_GPT_KEY`、`RAYIN_CLAUDE_KEY` 和已获准向负责人私聊的 `FEISHU_APP_ID`、`FEISHU_APP_SECRET`、`FEISHU_OWNER_OPEN_ID`。服务绑定的用户目录、费率、数据库均放在源码仓库外；`RELAY_CONFIG` 与 `RELAY_DB` 分别指定配置文件与数据库的绝对路径。请验证负责人私聊可达。

`fingerprint` 从隐藏输入读取用户 DeepSeek Key 并输出 HMAC。配置示意如下，rates 中的四个价格都要换成该账号实际渠道每百万 token 的人民币价格。未定价的模型默认关闭。若账户以其他单位展示价格，先按实际结算兑换率换算。

```json
{"currency":"CNY","unit":"million_tokens","users":{"<HMAC>":{"id":"staff-01","name":"显示名"}},"rates":{}}
```

每个 rates 条目使用完整模型 ID 作为键，包含 `input`、`output`、`cache_read` 和 `cache_write` 四个非负数字。input/output 须大于零。使用阶梯价时增加 long_context 对象，填写 above 和该档全部四个价格；输入 token 数大于 above 时，整个请求按该档计价。任一档均可附加 cache_write_1h，cache_write 表示普通或五分钟写入价。确认写入且回执未区分有效期的 token 按较高写入价估算，其他未上报缓存的输入按普通输入价估算。此口径适用于 prompt_tokens 已包含缓存数量的 OpenAI 兼容用量。未核准费率请保留关闭。更改名单或费率后重启服务，历史预估保留。模型开放开关通过 /admin/models 实时生效。客户端可对每个逻辑批次使用 Idempotency-Key 标头，重试沿用同一个值。相同账号重复请求返回 409，防止重复计量；服务不保存译文供重放。客户端只允许构建时受信任的 HTTPS 网关，勿从项目文件中接受会接收用户密钥的地址。

同一公司账号可以并发执行对话、标题、翻译和审校。每笔请求分别登记、结算，归入开始时的北京时间日期。已确认费用加预留额度达到 ¥100 后停止接收当日新请求，已发出的请求仍可完成并计费，所以最终金额可能超过 ¥100。

桌面主动停止 Auto 生成时，网关立即关闭上游连接。已经收到用量的请求按回执结算。尚无回执时，网关保留待核账记录，按模型上下文上限和本次输出上限预留额度，用户在剩余额度内可立即发送下一条消息。仪表盘将预留额度与已确认的费用分开显示。上游异常断流或服务重启遗留的请求仍按原有待核对流程处理，暂停该账号当日的新请求。管理员核对上游账单后填写实际用量与费用，结算时自动释放预留额度（确认未收费才能填零）。

```shell
python -m services.model_relay.server pending
python -m services.model_relay.server settle --id <请求记录> --tokens <数量> --cny <金额>
```

累计预估花费超过 ¥100 时，提醒持久化入队；恰好 ¥100 时暂停下一批并免发提醒，同一用户和日期只建一条。飞书确认收到消息前持续重试同一个 UUID。浏览器使用监控账号登录，自动化管理接口可使用独立的 Bearer 管理凭据，须放在 HTTPS 后。模型处理记录只存账号、日期、用途、模型、token、预估金额及状态。

```shell
python -m unittest services.model_relay.test_relay
```



超额告警通过专用机器人私聊负责人。为该应用开通机器人能力、发送消息权限和应用内加急权限 `im:message.urgent:app`，发布并将负责人纳入应用可用范围。收件人的 open_id 须属于同一应用。收到私聊消息回执后，网关保存消息 ID 并对该消息调用 `urgent_app`。加急失败或收件人无效时保留待加急状态，仅重试该消息的应用内加急。历史记录中升级前已发出的普通私聊保持原状态。

## DSH 与 Evolve 的合成回放

这套维护者工具比较同一员工、项目和语向内的两种审校结果。基线使用 DSH 现有静默学习提示、提案校验和记忆注入逻辑。实验组在相同基线上加入 Evolve 提案。固定训练集由两条独立的合成改稿组成，起始规范为空；留出任务只在生成提案后发给评测者。工具与线上中转路由及桌面数据独立。

### 核对 DSH 接入契约

核对时，官方安装包的 SHA-256 为 `0178561b2bab6b8b29ae0c4a852e1538f5dda1c73151fb1ccbe4722ea3b0e156`，CLI 注册了 `claude_code`、`openclaw` 和 `trae`。云端对自定义 DSH runtime 的实际支持需要单独验证。企业版要求相应席位开通 Agent 进化，并提供专属的 `EVOLVE_API_KEY`。[官方使用说明](https://docs.volcengine.com/docs/82379/2545597) · [官方 CLI 源包](https://ark-self-evolve.tos-cn-beijing.volces.com/evolve_skill/latest/evolve_skill.tar.gz)

在仓库根目录运行。先用离线命令取得本次请求的 `request_id`、`scope`、`history` 和 `quiet_messages`。线上探针由维护者在已配置 Evolve 专属 Key 的环境显式运行，只使用内置合成样本，保留同一回执文件供后续查询。

```shell
python -m services.model_relay.evolve_shadow prepare > synthetic-training.json
python -m services.model_relay.evolve_probe start synthetic-receipt.json
python -m services.model_relay.evolve_probe read synthetic-receipt.json
```

### 整理观察结果

将 `quiet_messages` 原样交给该项目实际使用的 DSH 学习模型，使用相同模型版本、路由和推理设置。将返回的 protocol 2 JSON 原样填入 `quiet.json` 的 `proposal`，把实际模型名和请求引用记入 `model`、`ref`。如果模型列出了仅部分反馈的疑问，沿用静默学习逻辑，对剔除疑问后的反馈重试一次，按剩余反馈的索引把返回 JSON 放入 `retry_proposal`。若所有反馈仅保留个案，保留该真实结果。

取回 Evolve 提案时，用供应商回执核对该 runtime、训练批次、员工、项目、语向和原始反馈 ID，再整理 `evolve.json`。两份捕获文件均从 `synthetic-training.json` 逐字复制 `runtime`、`scope` 和 `request_id`。回放器校验这些字段，另校验每条云提案的来源存在且覆盖至少两个独立任务。维护者负责核对外部回执与这些字段的关联。保留原始响应供复核。

| 捕获文件 | 其余必填字段 |
| --- | --- |
| `quiet.json` | `origin`、`model`、`ref`、`proposal` |
| `evolve.json` | `origin`、`ref`、`job_id`、`candidates` |
| 每条 `candidates[]` | `id` 为提案 ID，`source_ids` 为有证据关联的训练 result_id 数组，`text`、`scope`、`principle`、`boundary` 为提案正文、适用范围、依据和边界 |

真实观察的 `origin` 填 `model_capture`，合成测试回执填 `fixture`。当服务明确报告已完成且没有提案时，保留 `candidates: []`。仍在计算、注册失败、无法绑定来源或范围时停止比较，保留实际状态。回放器会拒绝标明其他 runtime 的捕获。

### 盲评与计分

```shell
python -m services.model_relay.evolve_shadow blind quiet.json evolve.json synthetic-run
python -m services.model_relay.evolve_shadow score synthetic-run observations.json
python -m unittest services.model_relay.test_evolve_shadow
```

`blind` 要求一个新目录。把其中 `ballots.json` 的每组 `messages` 作为独立任务交给同一评测模型或审校员；`key.json` 由组织者保管。两个组各有五次判断。将实际回复记录成 `{"evaluator":"评测者或模型版本","decisions":{"每条 ballot_id":"accept 或 flag"}}`。所有十个 ID 都要有判断。模拟评测应再填 `"origin":"fixture"`，报告会单独标识演练结果。

报告中 `repeat_corrections` 是两条同类留出任务中错误报错的次数，`boundary_errors` 是两条边界反例中漏报的次数，`other_project_errors` 是另一项目中的错误次数。`repeat_corrections_avoided` 为加入 Evolve 后少报错的同类任务数。真实选型还应记录学习和评测的实付费用、延迟，以及用户实际重复改稿、撤回与被提示的次数。五条合成任务可用于验证链路和发现回归，产品收益需要新的独立任务验证。
