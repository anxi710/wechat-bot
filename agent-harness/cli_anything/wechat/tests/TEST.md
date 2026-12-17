# WeChat Bot 离线测试

以下命令从仓库根目录运行。测试使用合成消息、模拟模型和临时用户目录，无需登录微信或 Codex，也无需提供 Anthropic API 密钥。测试依赖和系统要求见[开发说明](../../../../CONTRIBUTING.md)。

实机适配范围为 **Fedora 45 和官方 Linux 微信 4.1.13.29**。Ubuntu 上的 CI 仅验证离线测试。其他系统或微信版本请按[版本边界与 Agent Harness 适配指南](../../../../COMPATIBILITY.md)自行适配，并为界面差异补充模拟窗口和回归测试。

## 单元、子进程和服务测试

```sh
(
  set -eu
  env -i PATH=/usr/bin LANG=C.UTF-8 HOME=/nonexistent PYTHONPATH="$PWD/agent-harness" \
    /usr/bin/python3 -B -m unittest discover -s agent-harness/cli_anything/wechat/tests -v
  env -i PATH=/usr/bin LANG=C.UTF-8 HOME=/nonexistent ./desktop/test-package
  env -i PATH=/usr/bin LANG=C.UTF-8 HOME=/nonexistent ./desktop/test-service
  env -i PATH=/usr/bin LANG=C.UTF-8 HOME=/nonexistent ./desktop/test-install
)
```

只复测某个模块时，在 `discover` 的参数末尾加上 `-p 'test_memory.py'` 等文件名。以命令退出状态和本次运行的汇总为准。桌面服务测试使用临时目录中的模拟命令和 Unix 套接字，不会启动真实容器或用户服务。

| 场景 | 相关测试 | 要验证的行为 |
| --- | --- | --- |
| 选区与交稿 | [输入校验](test_core.py)、[命令行](test_full_e2e.py) | 预览后取消不调用模型。手动交稿拒绝重复领取、错码和过期请求，审核时取消不复制。 |
| 模型选择 | [命令行](test_full_e2e.py)、[常驻安装](../../../../desktop/test-install)、[服务](../../../../desktop/test-service) | 校验两种服务的预览提示和取消行为。手动交稿无需模型密钥。检查暂停后切换、绑定告知、无效配置和临时监听的服务选择。 |
| 监听与计时 | [监听](test_watch.py)、[定时器](test_guest_speed.py) | 隐藏敏感属性，检查触发前缀和消息衔接，写入前重新核对停止指令。 |
| 群绑定与昵称 | [绑定](test_bind.py)、[昵称](test_identity.py) | 绑定时不切换群或写入消息，目标不唯一时停止。修改昵称后使用新名称识别群指令。 |
| 对话控制 | [命令](test_ask.py)、[连续消息](test_burst.py)、[意图判断](test_intent_races.py)、[撤回](test_recall.py) | 默认昵称下，待机时 `@hermes /ask 问题` 只回答一次。帮助和状态不续时。切换话题、停止或撤回后丢弃失效的结果。 |
| 连聊状态 | [续时与交接](test_chat_transitions.py) | 核对满队列、迟到的回答、超时后单问、立即重新唤醒及已确认回答的识别。 |
| 自然接话 | [批次状态与上下文](test_batch_context.py) | 核对等待、限流、历史缺失、旧批替换和重复领取。多问共用一份历史，每问只取此前的内容。 |
| 任务队列与取消 | [桌面事件交错](test_queue_races.py)、[宿主机任务](test_jobs.py) | 核对修改后重算、撤回优先、查询与回答交错及取消信号隔离。队列已满或问题编号重复时，宿主机不能提前领取候选问题或消耗补答记录。 |
| 桌面复核 | [模拟列表变化](test_recall.py) | 重绘后核对补充撤回、位置变化和连续照片。重复回显不能确认发送。写入状态回复前收到新的补充时，原问题能继续重算。 |
| 监听协议 | [请求校验和终止事件](test_jobs.py)、[照片限制](test_photo.py) | 按顺序核对问题编号、补充、频率和图片。照片无效时不调用模型，收到终止事件后不再受理下一条消息。 |
| 群记录与恢复 | [群记忆](test_memory.py)、[增量读取](test_memory_perf.py) | 模拟时钟变化、文件替换、摘要损坏和断线。保留无法核实摘要的原文，已允许写入的回答不重新排队。 |
| 断线交接 | [断线和确认](test_recovery_transitions.py)、[桌面校验](test_burst.py) | 核对同秒同文、旧记录歧义、交接中断和新增提问。验证待机单问的位置，覆盖写入许可回包丢失、断线期间停止和历史不唯一。 |
| 照片与模型隔离 | [图片](test_photo.py)、[模型配置](test_model_perf.py)、[模拟 Codex](fixture_codex.py) | 核对图片顺序、数量和大小。拒绝用文件路径代替图片。模型配置变动后重新核对工具限制。 |
| 模型后端 | [客户端协议和凭据](test_harness.py) | 模拟 Claude Code 事件流，验证多图、密钥权限、检索来源和异常停发。拒绝未知后端和额外工具。 |
| 诊断与探测 | [跳过日志与连通探测](test_diagnostics.py) | 核对 `wechat-ask-skip` 脱敏字段，验证 `/status` 30 秒模型探测、缓存与问答抢占。 |
| 公开检索 | [检索范围](test_web.py)、[Exa](test_exa.py) | 核对连续单问的上下文、关键词来源、日期、站点和引用。覆盖换题、插话、过期、隐私隔离及检索异常。 |
| 桌面端 | [打包](../../../../desktop/test-package)、[服务](../../../../desktop/test-service) | 在临时目录验证打包文件清单和重复构建。检查登录等待、重复启动、暂停恢复、群绑定不符和发送结果不明。 |

## 隔离桌面测试

在装好桌面测试依赖的 Linux 环境运行 `./test`。脚本先执行 Python 测试，再用独立的 D-Bus 会话、临时主目录和虚拟显示运行以下场景。请通过这个入口运行图形测试，避免把模拟窗口连接到日常使用的桌面。图形演练固定使用模拟 Codex，`--simulate` 拒绝调用 Claude Code。

- [Qt 选区](qt_fixture.py) 用 Xvfb 检查 AT-SPI 角色、窗口标题、焦点和单项选择。
- [监听与私有 X11](watch_fixture.py) 在模拟微信窗口中检查消息追加、群切换和按钮点击。分别验证正常回显、无回显和模型问答。发送结果不明时必须保留尝试记录且不得重复点击。
- [Wayland 剪贴板](wayland_fixture.py) 使用虚拟 KWin 会话与 `wl-copy`、`wl-paste`，检查取消后剪贴板不变，以及确认复制后的文本。

这些测试能检查模拟窗口中的操作和回显，无法证明真实微信的发信人、原生提及、群身份或消息送达。遇到失败时请用合成数据复现，不要上传聊天记录、取件码或登录材料。耗时测量见[离线性能测试](../../../../PERF.md)。
