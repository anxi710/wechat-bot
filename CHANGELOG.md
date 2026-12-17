# 更新日志

本文件记录 WeChat Bot 的重要变更与当前开发分支的增量改动。版本号与行为说明以仓库源码、离线测试和[兼容性说明](COMPATIBILITY.md)为准。

## [Unreleased]

- `@hermes /status` 新增当前模型后端的异步连通性探测：最长等待 30 秒，启动后 60 秒内缓存结果，进行中的问答、意图判断或每日摘要优先。
- 宿主机监听新增脱敏跳过原因日志（`SYSLOG_IDENTIFIER=wechat-ask-skip`），仅记录请求编号、阶段、原因和可取得的退出码，不写入群消息、草稿、原始错误输出或凭据。
- `desktop/install-service.sh` 新增 `--cli-only`（仅更新监听 CLI 运行包，保留现有容器、登录状态、`wx-desk` 与群绑定）和 `--viewer-only`（运行期间仅替换查看器脚本）。
- 优化群内 `/status` 状态文案，并将 `ReplyQueue.busy` 与 `ReplyQueue.waiting` 的计数限定为实际待答问题，排除 `/chat`、`/stop` 和超时控制项。
- 区分自动登录查看器由 systemd 停止与连接异常退出（`wx-desk open` 仅在服务停用时接受 `SIGTERM` 退出）。
- 补充宿主机模型代理与系统校时的 systemd drop-in 说明及测试清单。

## [0.2.0] - 2026-12-15

- 新增 Claude Code 模型后端（`WX_HARNESS=claude` / `wx-desk harness claude`），固定使用 `sonnet` 与独立密钥文件权限校验（已通过本机模拟 API 隔离测试）。
- 常驻监听在连续两次探测到微信需要登录且本机图形桌面已解锁时，按需打开查看器并在登录后自动收起。
- 断线重连后支持空闲时分段复核并补读未接续历史（最多 3 次，延迟 10、30、90 秒），迟补历史只写入记录而不重放旧指令。
- 完善连聊与待机补答交接保护，区分同秒同文消息，并在紧邻联网答复 5 分钟内支持待机单问沿用已确认的公开检索词。

## [0.1.0] - 2026-12-13

- 首个可用版本：提供 Linux 微信选区起草（`clipboard` / `stdin`）、单次手工 MCP 交稿、Podman 私有桌面与 Codex CLI 群内自动答疑。
