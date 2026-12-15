"""Foreground commands. The authorized background assistant uses wx-desk separately."""
import json
import select
import subprocess
import sys

import click

from . import __version__
from .core.identity import BOT_NAME

from .core.request import DEMO, LIMIT, TTL, Refused, Request, checked, exchange, now, reserve, mark_time


def emit(data):
    if click.get_current_context().find_root().obj:
        click.echo(json.dumps(data, ensure_ascii=False))
    else:
        click.echo("\n".join(f"{k}  {v}" for k, v in data.items()))


@click.group()
@click.version_option(__version__, prog_name="WeChat Bot", help="显示 WeChat Bot 版本并退出。")
@click.option("--json", "machine", is_flag=True, help="以 JSON 输出结果。")
@click.pass_context
def cli(ctx, machine):
    """微信选区起草与前台单群监听。真实微信默认仅复核。

    设置 WX_HARNESS 选择起草工具，可用 codex（默认）或 claude。
    """
    ctx.obj = machine


@cli.command()
def status():
    """查看起草工具、模型和环境能力，不读窗口或剪贴板。"""
    from .core.harness import HARNESS, MODEL
    from .utils import wechat_backend as backend
    emit(dict(backend.status(), harness=HARNESS, model=MODEL))


cli.add_command(status, "inspect")


@cli.command()
def mcp():
    """在隔离的 MCP 客户端内用标准输入输出交接一单。"""
    from .core.mcp import serve
    serve()


@cli.command()
def demo():
    """发布内置演练题，等待交稿。只用于合成数据。"""
    with Request(DEMO, "reply", now() + TTL, demo=True) as req:
        emit(dict(code=req.key, expires_in=TTL))
        while req.draft is None:
            select.select([req.server], [], [], 1)
            req.poll()
        emit(dict(draft=req.draft))


@cli.command()
@click.argument("code")
def take(code):
    """只领取内置演练题。真实选区用 clipboard 或 stdin。"""
    emit(exchange(code, "demo-take"))


@cli.command("return")
@click.argument("code")
def return_demo(code):
    """只为演练题交稿，从标准输入读取。"""
    emit(exchange(code, "return", draft=read_input(), demo_only=True))


def read_input():
    return checked(sys.stdin.buffer.read(LIMIT + 1).decode())


def terminal(tty, out, text, action, deadline, recent, file, manual):
    from .core.draft import MANUAL, NOTICE, WAIT, drafting

    def ask(prompt, answer):
        out.write(prompt + "\n")
        if not select.select([tty], [], [], max(0, deadline - now()))[0]:
            raise Refused("已过期。")
        return tty.readline().rstrip("\n") == answer

    label = "回复" if action == "reply" else "总结"
    out.write(f"【原文预览 · {label} · {len(text.encode())} 字节】\n{text}\n【原文结束】\n")
    if recent and not ask("五分钟内已提交过。新任务请输入 NEW，否则回车取消。", "NEW"):
        return "已取消"
    out.write((MANUAL if manual else NOTICE) + "\n")
    if not ask("确认选区和原群无误？输入 OK 提交，回车取消。", "OK"):
        return "已取消"
    req = Request(text, action, deadline)
    with drafting(req, manual) as poll:
        mark_time(file)
        out.write(f"只把取件码交给隔离的 MCP 客户端，回车取消等待。\n{req.key}\n"
                  if manual else WAIT + "回车取消等待。\n")
        # Direct model polling already blocks for up to 30 ms.
        readers, timeout = ([tty, req.server], 0.1) if manual else ([tty], 0)
        while req.draft is None:
            if tty in select.select(readers, [], [], timeout)[0]:
                tty.readline()
                return "已取消等待"
            poll()
    out.write(f"【原文】\n{text}\n【{label}草稿】\n{req.draft}\n【草稿结束】\n")
    if ask("请先核对原群。输入 COPY 复制草稿，回车结束。不会发送。", "COPY"):
        from .utils import wechat_backend as backend
        req.fresh()
        backend.copy(req.draft)
        return "已复制，请回原群核对后手动粘贴。"
    return "未复制"


@cli.command("stdin")
@click.option("--summary", is_flag=True, help="请求总结，默认起草回复。")
@click.option("--manual", is_flag=True, help="改用手动 MCP 取件码。")
def stdin_command(summary, manual):
    """从标准输入读取原文，在终端确认后起草回复或总结。"""
    text = read_input()
    with reserve() as file, open("/dev/tty") as tty, open("/dev/tty", "w", buffering=1) as out:
        recent = float(file.read() or 0) > now()
        result = terminal(tty, out, text, "summary" if summary else "reply", now() + TTL, recent, file, manual)
    emit(dict(result=result))


@cli.command()
@click.option("--manual", is_flag=True, help="改用手动 MCP 取件码。")
def clipboard(manual):
    """主动读取剪贴板，预览确认后起草回复或总结。"""
    from .utils.dialog import run
    emit(dict(result=run(manual=manual)))


@cli.command("test-ui")
def test_ui():
    """仅在隔离备用号就绪后，手动指定测试会话，检查一条选区。"""
    from .utils.dialog import run
    emit(dict(result=run(probe=True)))


@cli.command()
@click.option("--diagnose", is_flag=True, help="只读校准，输出脱敏的消息列表变化和能力，不提交。")
@click.option("--terminal", "terminal_setup", is_flag=True, help="在终端隐藏输入群标题和昵称，用于校准或一次口令测试。")
@click.option("--test-reply", is_flag=True, help=f"配合 --terminal，限时响应一次 @{BOT_NAME} /ask 八位码，只发固定文字，不调用模型。")
@click.option("--private-x11", is_flag=True, help="仅限私有 Podman Xvnc :9，授权一次经核对的 Send 鼠标点击。")
@click.option("--auto", is_flag=True, help="仅在隔离演练中，验证标记后自动回复一次。真实微信拒绝启用。")
@click.option("--simulate", is_flag=True, help="仅连接项目隔离测试窗口和模拟模型。")
def watch(diagnose, terminal_setup, test_reply, private_x11, auto, simulate):
    """监听唯一可见的备用号测试群，无需聚焦微信。默认复核一条疑似 @，确认后只起草。停止按钮或 Ctrl+C 退出。"""
    if private_x11 and not test_reply:
        raise Refused("--private-x11 只能配合 --terminal --test-reply。")
    if test_reply and (not terminal_setup or auto or diagnose):
        raise Refused("一次口令测试请单独使用 watch --terminal --test-reply。")
    if terminal_setup and not (diagnose or test_reply):
        raise Refused("--terminal 只用于 --diagnose 或 --test-reply。")
    if diagnose and auto:
        raise Refused("只读校准不能同时启用自动回复。")
    from .utils.watch import run
    emit(dict(result=run(diagnose, auto, simulate, emit, terminal_setup, test_reply, private_x11)))


def main():
    try:
        return cli(standalone_mode=False)
    except click.ClickException as e:
        error = e.format_message()
    except Refused as e:
        error = str(e)
    except (click.Abort, KeyboardInterrupt):
        error = "已取消"
    except (OSError, ValueError, ImportError, subprocess.SubprocessError):
        error = "本地后端、终端或取件码不可用，请检查 status 和输入。"
    if "--json" in sys.argv:
        click.echo(json.dumps(dict(error=error), ensure_ascii=False))
    else:
        click.echo(error, err=True)
    sys.exit(1)
