# 托管翻译与审校网关

复用广州业务网关 `https://biz.iyeely.com:28480`，在同一反向代理内单独加载本目录的 `nginx.location.conf`。上线后统一管理台入口为 `/`，旧书签 `/model-relay/admin` 跳转到首页，健康检查为 `/model-relay/health`。健康检查须返回服务名 `yeehe-model-relay` 和版本号 1。管理台使用服务器监控的同一份 HTTP Basic 登录，网关将凭据仅交给本机监控服务校验；翻译与审校接口验证网关令牌。

## MT 专用账号与 Agent Auto

在 `/#staff` 的「账号等级 · Hermes」列选择普通（Ark Auto）或高级（Astra）。已关联的员工从下一条飞书消息开始使用新模型，沿用同一份个人历史。仅切换等级不会重置密码、撤销 MT 登录、修改 memoQ 权限或改变 DLL 批量任务的选型。新增或编辑账号时也可以选择等级。未关联的账号需先选择对应的飞书成员，姓名相同时请核实身份后再绑定。

部署时先启用 Hermes 的通讯录同步和 `yeehe-mt-models.socket`，再启用账号管理接口。管理台通过本机套接字按稳定的员工 ID 关联飞书成员，删除账号会同时撤销其 Astra 资格。目录不可用时禁止切换，保留现有模型配置。并发修改遇到 409 时请刷新核对最新等级。

管理员可从 `/#staff` 按姓名或登录账号搜索、新增、编辑、改密及删除 MT 专用账号。「查看密码」只查询所选账号，沿用管理台鉴权和飞书私有表权限检查。仅当人员 ID、登录名、当前口令哈希均匹配且同步完成时显示。未同步、停用、无对应记录或飞书权限异常时不返回密码。改密可重新同步。弹窗在离开页面或 30 秒后关闭，复制到系统剪贴板的内容需自行清理。管理台登录应仅分配给获准查阅凭据的管理员。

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

重新拉取并发布模型目录后，网关会读取上游声明的输出 token 上限。基站未提供上限时，可以在私有 `RELAY_CONFIG` 里用 `specialist_output_limits` 按完整基站地址和实际上游模型 ID 登记已核实的值。默认批次请求沿用该线路已核实的最大输出，并为实际输入保留上下文空间。显式请求优先，超过已知上限时会在发起上游调用前提示错误。没有已知上限的 OpenAI 兼容线路使用上游默认值。修改网关配置后重启服务。

具名模型以非流式方式返回整批结果，单次上游请求最长等待 600 秒。部署时一并加载本目录的 Nginx 配置，使批处理入口的读取时限为 620 秒。桌面端等待 630 秒。若请求已发出但未收到有效回执，客户端暂停该批，管理员可在网关按人员、时间和模型核对用量。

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

### 按 runId 查 Auto 批次

在网关服务环境运行 `python -m services.model_relay.server trace --id <runId>`。按北京时间列出翻译和审校各次上游尝试，可以用 request_id 对照客户端的 auto_batch 日志。packet_id 区分多语种或续跑时重编号的包。主备切换共用 request_id，分别列出路由模型、上游回报的模型标识和结果。outcome 是网关观察到的传输结果；client_outcome 是客户端遇到最终失败时尽力回传的原因。两侧都只写诊断字段。缺少回执时按 request_id 查客户端日志。

先升级网关，再升级桌面桥和插件。旧客户端继续按 auto 计量，历史记录无法补分用途。

追踪仅用于诊断。追踪表不可写时，继续正常返回模型结果并结算，不会因追踪错误重发上游；相应查询记录可能缺失或未标记结束。

## 模型容量

model-capabilities.json 保存按基站和实际模型核实的上下文、最大输出及来源。模型发现接口返回的容量和私有配置 model_capabilities 可施加更小的线路限制。新增模型保留未知状态，不套用其他基站同名模型的容量。/v1/models 与公司鉴权后的 /agent/v1/models 返回可安全公开的容量字段，均不返回凭据。桌面 Auto 在模型解析和调用准备前读取并缓存能力数据。

ark-code-latest 的具体后端由方舟控制台决定，回复可能仍只标为 auto。本次方舟推理接口的参数校验明确给出最大输出 262144；上下文未披露，保持未知。默认 Auto 不采用主备共同容量，桌面移除 SDK 自动填入的输出额度，由网关按本次实际线路的已验证上限填入，避免省略参数后落入上游较低的默认值。主备切换会重新解析能力。原生 DSH 所需的未知上下文规划参考只用于安排压缩，不作为拒绝请求的硬上限。用户显式指定的数字额度保留（包括 8192、32768、与默认值相同的额度），由实际线路按其已核实的限制截取。默认额度通过省略参数表达，不向网关和上游发送私有策略字段。确认控制台固定具体后端后，可配置 alias_of 使用其已核实的容量。普通数字覆盖只能降低已知能力。

压缩使用模型声明的最大输出。摘要被截断后最多尝试一个更小且工具调用完整的历史前缀；再次失败保留原记录，当前轮内后续相同前缀的压力事件不会重新发送同一摘要。最大输出是请求允许生成的额度，正常短回复仍按模型自然结束。

具名调用另外保存 requested_model 与 reported_model。上游明确返回另一已发布模型时记录回执的 token、按请求线路费率记账，并以模型不一致错误返回，客户端停止重复计费重试。这些字段不含客户正文。

## 桌面分发

在网关目录用 venv/bin/python -m services.model_relay.releases 已核实的过渡清单.json 初始化，清单需包含完整安装包和历史补丁。下载缓存和版本索引位于 ~/.local/share/yeehe-releases，由同一运行账号维护。将本目录的 yeehe-release-sync.service 和 .timer 放入 ~/.config/systemd/user，运行 systemctl --user daemon-reload 和 systemctl --user enable --now yeehe-release-sync.timer。管理台使用现有管理员认证，公开下载只提供索引引用的文件。反馈使用已登录的公司会话和服务端飞书应用，应用需要内部问题反馈表读写和附件上传权限。
