# 飞书文件传输服务

服务运行在广州主机的 `~/apps/feishu-transfer`，Compose 服务名为 `gateway`，监听回环端口 18512。HTTPS 入口为 `/feishu-transfer/`。可用 `docker compose ps` 查看进程，或请求该入口下的 `health` 检查连通性。

服务器以 yeehe 用户运行 `bin/lark-cli`，使用名为 `file-transfer` 的专用 profile。本机验证 memoQ 后从服务领取临时用户和机器人令牌，直接访问飞书。服务器保存每群的文档 ID 与并发创建租约，文件内容不经过服务器。

首次配置时用 CLI 的 `--app-secret-stdin` 传入密钥。更换传输账号或用户授权需要续期时，在该目录运行：

```sh
bin/lark-cli --profile file-transfer auth login --domain all
bin/lark-cli --profile file-transfer auth status --verify
```

应用身份另需飞书的机器人发消息和上传资源权限。机器人和用户的应用必须与 `feishu-transfer.json` 中的 `bot_app_id` 一致。服务需要访问公司 memoQ 服务器及飞书开放平台。服务用 memoQ 令牌验证访问，只短时缓存令牌指纹。

### 广州网关自动续签

在宿主机的服务目录保留 `renewal.py`。它使用同一份 `file-transfer` 授权，以用户身份调用只读接口，由 CLI 在需要时刷新凭据，再检查离线权限和刷新期限。手动检查可用 `/usr/bin/python3 ~/apps/feishu-transfer/renewal.py`。最近检查时间、连续失败次数和提醒投递状态保存在 `data/renewal-state.json`，时间为 UTC。

广州宿主机使用 UTC。在 `yeehe` 用户的 crontab 中保留以下任务，每天北京时间 08:00 和 20:00 各运行一次。

```cron
0 0,12 * * * /usr/bin/python3 /home/yeehe/apps/feishu-transfer/renewal.py 2>&1 | /usr/bin/logger -t yeehe-feishu-renewal
```

将经确认的飞书接收方 ID 存入宿主机的 `data/renewal-recipient`，文件权限设为 `0600`。群聊使用 `oc_` 开头的群 ID，私聊需使用信鸽可私聊的 `ou_` 开头的用户 ID。连续两次检查失败或距离原始授权满 365 天还剩 14 天时，信鸽通过机器人身份发送提醒。收到飞书消息回执后标记为已提醒，投递失败且问题仍存在时，下次检查会再次尝试。

部署时将本目录的 Dockerfile、.dockerignore、compose.yaml 、server.py 和 direct_auth.py 放入服务目录，提供对应平台的官方 CLI 到 `bin/lark-cli`，创建可由容器用户写入的 `data` 目录，运行 `docker compose up -d --build`。群与文档的对应关系保存在 data 中，请保留此目录。发送回执在客户端保存。首次安装现有 HTTPS 站点的路由，可由管理员检查并运行同目录的 `install_route.py`。

客户端构建需要在仓库根目录放置已被 Git 忽略的 `feishu-transfer.json` 和 `feishu-transfer-ca.pem`。JSON 只含 `bot_app_id` 和 `gateway_url`，PEM 为公司 HTTPS 服务的公开证书。构建脚本将两者打入程序。飞书应用密钥及用户授权数据由服务器上的 CLI 管理。
