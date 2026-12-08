# Yeehe Telemetry Worker

这个目录是 `译禾工具合集 / Yeehe Toolkit Suite` 的匿名埋点接收端。

## 作用

- 接收发布版发来的匿名事件批次
- 只累计次数，不保存文本内容、文件名、路径、账号或密钥
- 按 `日期 + 事件名 + 版本号` 聚合写入 D1

## 已接好的本地上报地址

- Worker URL: `https://yeehe-telemetry.willwong0908.workers.dev/collect`

## 小助手产品建议

`POST /feedback` 接收 `app_version` 和三行 `feedback` 文本，依次为 `[译禾产品建议 HASH]`、`功能：模块`、`建议：摘要`。客户端与服务端对模块、摘要分别做 NFKC 标准化、去首尾空白、将连续空白折叠为一个空格，并转换为小写。HASH 为两项按此顺序组成数组，经 `JSON.stringify` 后计算 UTF-8 字节的 SHA-256 小写十六进制。

服务按指纹搜索飞书反馈表，并在创建记录时使用同一幂等令牌。在表内保留原始建议的情况下，相同模块和摘要跨设备、跨版本复用同一条 `record_id`。回执中 `existing: true` 表示本次查到了已有记录。措辞不同的建议分开保存。

## 当前统计项

- `tool_open.home_guide`
- `tool_open.text_preprocess`
- `tool_open.ai_review`
- `tool_open.cross_excel`
- `task_start.ai_tool`
- `task_success.ai_tool`
- `task_fail.ai_tool`
- `model_mode.thinking_enabled`
- `model_tier.flash`
- `model_tier.pro`
- `task_start.text_preprocess`
- `task_success.text_preprocess`
- `task_fail.text_preprocess`
- `task_mode.term_extract`
- `task_mode.nontrans_only`
- `feature_used.nontrans_regex_generated`
- `feature_used.nontrans_regex_imported`
- `feature_used.nontrans_regex_discarded`
- `task_start.ai_review`
- `task_success.ai_review`
- `task_fail.ai_review`
- `task_mode.general_review`
- `task_mode.directional_review`
- `task_option.blocked_terms_enabled`
- `task_action.cross_excel_search`
- `task_action.cross_excel_merge`

## 当日使用总量规则

“当日使用总量” 不再统计当天所有埋点事件之和。
现在只统计“开始一次具体工具任务”的事件：

- `task_start.text_preprocess`
- `task_start.ai_review`
- `task_action.cross_excel_search`
- `task_action.cross_excel_merge`
- `diff.compare.start`

其他事件例如打开页签、成功/失败、模型档位、思考模式、跳转、导入规则等，都会继续保留为独立统计项，但不会再计入“当日使用总量”。

## 部署步骤

1. 进入本目录。
2. 首次建表：
   `wrangler d1 execute yeehe-telemetry --file=./schema.sql`
3. 发布 Worker：
   `wrangler deploy`

## 译禾小助手桌面更新

桌面端通过 `GET /assistant-update` 检查 Windows x64 更新，首次发布前返回 HTTP 204。支持仅发补丁的客户端加上 `?patch_only=1`，同时读取最新版本、完整安装包版本和补丁链。旧客户端通过原地址读取可直接安装的完整版本。D1 仅保存更新清单，客户端直接连接镜像或 GitHub 下载。旧合集继续使用 `/app-update`。

1. 在 GitHub 将公开安装包作为 `assistant-vX.Y.Z` 正式 Release 的附件发布。如果与旧合集共用仓库，创建 Release 时使用 `--latest=false` 保留旧合集的 Latest 标记。
2. 从仓库根目录运行下列命令。`--mirror-url` 接受已经存在的永久公开附件链接。`--dry-run` 匿名下载 GitHub 和镜像的完整文件，分别与本地安装包校验。可省略镜像参数以仅发布 GitHub 下载。

```powershell
python scripts/sync_assistant_release.py --tag assistant-v3.0.0 --installer ".\dist_clean\YeeheAssistant-3.0.0-x64.exe" --mirror-url "<镜像附件 HTTPS 直链>" --dry-run
```

3. 确认外放后提供环境变量 `YEEHE_WORKER_ADMIN_TOKEN`，移除 `--dry-run` 同步清单。若需同步上传 AtomGit 附件，提供 `ATOMGIT_TOKEN`，用 `--atomgit-repo OWNER/REPO` 代替 `--mirror-url`。目标仓库须可供同事匿名下载。此流程上传安装包，不同步仓库源码或提交历史。
4. 发布工具读取公开清单核对结果。相同版本可更新镜像和日志，更改安装包内容需要提升版本。失败时保留上一次已发布清单。

首次启用补丁发布时，先发布支持新清单的完整安装包，并在同步命令中加入 `--enable-patch-only`。此后日常发布仍在本机构建并留存版本化安装包，用相邻两版生成并回放校验补丁。GitHub Release 只上传补丁 ZIP，再用下面的命令同步国内镜像和客户端清单：

```powershell
python scripts/sync_assistant_release.py --tag assistant-v0.1.15 --patch-only --patch ".\dist_clean\YeeheAssistant-0.1.14-to-0.1.15.zip" --atomgit-repo WillWongz97/yeehe-assistant
```

建议每累计 5 至 8 个补丁版本更新一次完整安装包。DSH 运行时更新或补丁生成工具提示需要整包时，直接发布完整安装包。每个版本对应的源码和标签均同步 Git。

## 查看统计

可以直接查询 D1：

```sql
SELECT event_date, event_name, app_version, count
FROM event_counts
ORDER BY event_date DESC, event_name ASC;
```
