"""Claude Code print mode. Only a separate, context-free search may use WebSearch."""
import base64
import json
import os
from pathlib import Path
import stat

from .request import Refused, encode_json, packet

BINARY = "claude"
NAME = "Claude Code"
PROVIDER = "Anthropic"
MODEL = "sonnet"
FAILED = "Claude Code 未能生成草稿。请检查版本、网络、API 密钥和模型权限。没有复制或发送。"


def credentials():
    key = os.getenv("ANTHROPIC_API_KEY")
    if key is None:
        path = Path.home() / ".config/hermes-wechat/anthropic.key"
        try:
            with open(path, "rb", opener=lambda p, f: os.open(p, f | os.O_NOFOLLOW | os.O_NONBLOCK)) as file:
                info = os.fstat(file.fileno())
                if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                        or stat.S_IMODE(info.st_mode) not in (0o400, 0o600)):
                    raise Refused("anthropic.key 必须是本人所有、权限 0600 或 0400 的普通文件。")
                key = file.read(4097).decode("ascii").removesuffix("\n")
        except (OSError, ValueError):
            raise Refused("无法读取 ~/.config/hermes-wechat/anthropic.key。请检查 Claude Code 凭据。") from None
    if not 1 <= len(key) <= 4095 or not key.isascii() or not key.isprintable() or " " in key:
        raise Refused("Anthropic API 密钥必须是单行非空文本。")
    return {"ANTHROPIC_API_KEY": key}


def prepare(binary, root, env, instruction, payload, photos, *, web):
    env.update(CLAUDE_CONFIG_DIR=str(root / ".claude"),
               CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1", DISABLE_AUTOUPDATER="1")
    args = [binary, "-p", "--restricted", "--no-session-persistence", "--setting-sources", "",
            "--settings", '{"disableAllHooks":true,"autoMemoryEnabled":false}', "--strict-mcp-config",
            "--permission-mode", "dontAsk", "--disable-slash-commands", "--disallowedTools", "mcp__*",
            "--verbose", "--output-format", "stream-json", "--input-format", "stream-json",
            "--model", MODEL, "--system-prompt", instruction]
    # In Claude Code 2.1.346 bare mode removes WebSearch even with an explicit allowlist.
    if web:
        args.extend(["--tools", "WebSearch", "--allowedTools", "WebSearch", "--max-turns", "4"])
    else:
        args.extend(["--bare", "--tools", "", "--max-turns", "1"])
    content = [{"type": "text", "text": encode_json(payload)}]
    for photo in photos:
        source = dict(type="base64", media_type="image/png", data=base64.b64encode(photo).decode("ascii"))
        content.append(dict(type="image", source=source))
    return args, packet(dict(type="user", message=dict(role="user", content=content))) + b"\n"


def parse(raw, *, web):
    """Accept a completed turn only. Never trust a URL from the answer or the search prompt."""
    started = False
    pending, sources, seen = {}, set(), set()
    final = result = None
    for event in map(json.loads, raw.splitlines()):
        if result is not None or event.get("parent_tool_use_id") or event.get("error"):
            raise Refused(FAILED)
        kind = event["type"]
        if kind == "system" and event["subtype"] == "ui_invalidate":
            continue
        if not started:
            if (kind != "system" or event["subtype"] != "init" or event.get("tools") != (["WebSearch"] if web else [])
                    or event.get("apiKeySource") != "ANTHROPIC_API_KEY" or event.get("permissionMode") != "dontAsk"
                    or event.get("mcp_servers") != [] or any(p.get("path") != "builtin" for p in event.get("plugins", []))):
                raise Refused(FAILED)
            started = True
        elif kind == "rate_limit_event":
            continue
        elif kind == "assistant":
            if (event["message"].get("role") != "assistant" or event["message"].get("stop_reason")
                    not in (None, "tool_use", "end_turn")):
                raise Refused(FAILED)
            for block in event["message"]["content"]:
                if block["type"] == "text":
                    if not web and final is not None:
                        raise Refused(FAILED)
                    final = block["text"]
                elif block["type"] in ("thinking", "redacted_thinking"):
                    continue
                elif (web and block["type"] == "tool_use" and block["name"] == "WebSearch"
                      and block["id"] and block["id"] not in seen):
                    seen.add(block["id"])
                    pending[block["id"]] = block["input"]["query"]
                    final = None
                else:
                    raise Refused(FAILED)
        elif web and kind == "user":
            block, = event["message"]["content"]
            data = event["tool_use_result"]
            if (block["type"] != "tool_result" or block.get("is_error") or block["tool_use_id"] not in pending
                    or pending.pop(block["tool_use_id"]) != data["query"]):
                raise Refused(FAILED)
            final = None
            for item in data["results"]:
                if isinstance(item, dict):
                    sources.update(hit["url"] for hit in item["content"] if isinstance(hit, dict))
        elif kind == "result":
            if (event.get("subtype") != "success" or event.get("is_error") is not False
                    or event.get("stop_reason") != "end_turn" or event.get("permission_denials") != []
                    or event.get("terminal_reason", "completed") != "completed"
                    or pending or (web and not seen) or final is None or event.get("result") != final):
                raise Refused(FAILED)
            result = final
        else:
            raise Refused(FAILED)
    if not result:
        raise Refused(FAILED)
    return result, sources
