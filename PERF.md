# WeChat Bot 离线性能测试

从仓库根目录运行。两项基准只用合成消息和临时目录，分别测量本地群记录处理和手动交稿的耗时。无需登录微信或 Codex。依赖见[开发说明](CONTRIBUTING.md)。

```sh
(
  set -eu
  tests=agent-harness/cli_anything/wechat/tests
  for script in bench_context.py test_cli_perf.py; do
    env -i PATH=/usr/bin LANG=C.UTF-8 HOME=/nonexistent PYTHONPATH="$PWD/agent-harness" \
      /usr/bin/python3 -B "$tests/$script"
  done
)
```

## 读取群记录

[`bench_context.py`](agent-harness/cli_anything/wechat/tests/bench_context.py) 在临时目录生成文字和摘要。输出的 `rows`、`h`、`day` 分别表示初始消息条数、原文覆盖的小时数和摘要天数。每一行对应一组输入规模。

| 输出列 | 每次计时的操作 | 样本数 |
| --- | --- | ---: |
| `open` | 在同一进程中重新打开记录并构建上下文 | 7 |
| `repeated` | 在同一实例上读取未变化的上下文 | 61 |
| `append+read` | 追加一条消息，再读取上下文并核对末条消息和摘要数量 | 61 |

每列按 `p50/p95` 输出，中位数在前，第 95 百分位数在后，单位为微秒。评估常驻监听器收到新消息时的本地开销，主要看 `append+read`。`open` 可能受操作系统文件缓存影响，样本也较少。

## 手动交稿

[`test_cli_perf.py`](agent-harness/cli_anything/wechat/tests/test_cli_perf.py) 用伪终端启动命令行进程。完成 MCP 初始化后，从发出 `take` 请求开始计时，调用 `submit_draft` 提交预设草稿，到终端显示复制确认提示时结束。脚本取消复制，输出 13 次测量的中位数和第 90 百分位数，单位为毫秒。

比较两次运行时，请保持系统 Python 版本、输入规模和机器负载接近。以上计时不含网络请求、模型生成、微信收发和人工确认。窗口切换、取消、恢复和发送保护另见[离线测试](agent-harness/cli_anything/wechat/tests/TEST.md)。
