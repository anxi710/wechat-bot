"""Codex CLI adapter. Restrict the bundled model before exposing group data."""
import json
import os
from pathlib import Path
import subprocess

from .request import Refused, encode_json, packet, revision

BINARY = "codex"
NAME = "Codex"
PROVIDER = "OpenAI"
MODEL = "gpt-6.3-astra"
FAILED = "Codex 未能生成草稿。请检查网络、ChatGPT 登录和模型可用性。没有复制或发送。"
DISABLED = ("apps plugins hooks shell_tool unified_exec shell_snapshot multi_agent multi_agent_v2 "
            "computer_use browser_use image_generation view_image memories goals code_mode "
            "code_mode_host skill_mcp_dependency_install sleep_tool").split()
_catalog = None, None


def credentials():
    return {"CODEX_HOME": str(Path.home() / ".codex")}


def prepare(binary, root, env, instruction, payload, photos, *, web):
    # Only immutable, tool-disabled catalog bytes survive between requests.
    global _catalog
    stamp = binary, MODEL, revision(os.stat(binary))
    previous, data = _catalog
    if previous != stamp:
        output = subprocess.run([binary, "debug", "models", "--bundled"], cwd=root, env=env,
                                capture_output=True, timeout=5, check=True)
        model = next(m for m in json.loads(output.stdout)["models"] if m["slug"] == MODEL)
        # The stock catalog can expose apply_patch even with shell_tool disabled.
        limits = dict(tool_mode="direct", shell_type="disabled", apply_patch_tool_type=None,
                      experimental_supported_tools=[], node_repl_disabled=True, supports_search_tool=False)
        if not limits.keys() <= model.keys() or revision(os.stat(binary)) != stamp[2]:
            raise Refused("当前 Codex 模型目录不支持本次工具限制。")
        data = packet({"models": [model | limits]})
        _catalog = stamp, data
    catalog = root / "catalog.json"
    catalog.write_bytes(data)
    args = [binary, "--no-daemon", "exec", "--skip-git-repo-check", "--ephemeral",
            "--ignore-user-config", "--strict-config", "--sandbox", "read-only", "--json", "-m", MODEL]
    for flag in DISABLED:
        args.extend(["--disable", flag])
    search = "live" if web else "disabled"
    for setting in (f"web_search={search}", "approval_policy=never", "agents.enabled=false",
                    "mcp_servers={}", "project_doc_max_bytes=0", "skills.include_instructions=false",
                    "skills.bundled.enabled=false", "include_environment_context=false",
                    "tools.update_plan.enabled=false", "tools.experimental_request_user_input.enabled=false",
                    "forced_login_method=chatgpt", "history.persistence=none", "model_reasoning_effort=low",
                    f"model_catalog_json={catalog}", f"sqlite_home={root}", f"log_dir={root}",
                    "developer_instructions=" + encode_json(instruction)):
        args.extend(["-c", setting])
    for index, photo in enumerate(photos, 1):
        image = root / f"question-{index}.png"
        image.write_bytes(photo)
        args.extend(["--image", str(image)])
    args.append("-")
    return args, packet(payload)


def parse(raw, *, web):
    lines = raw.splitlines()
    if not lines or json.loads(lines.pop())["type"] != "turn.completed":
        raise Refused(FAILED)
    final = None
    searches = set()
    searched = False
    sources = set()
    for event in map(json.loads, lines):
        kind = event["type"]
        if kind in ("thread.started", "turn.started"):
            continue
        if final:
            raise Refused(FAILED)
        item = event.get("item", {})
        if kind == "item.completed" and item.get("type") == "agent_message":
            if item.get("phase") == "final_answer":
                final = item["text"]
                if not final:
                    raise Refused(FAILED)
            elif not web or item.get("phase") != "commentary":
                raise Refused(FAILED)
        elif not web or item.get("type") != "web_search":
            raise Refused(FAILED)
        elif kind == "item.started":
            searches.add(item["id"])
        elif kind == "item.completed" and item["id"] in searches:
            searches.remove(item["id"])
            searched |= item["action"]["type"] == "search"
            sources.update(result["url"] for result in item.get("results") or ()
                           if isinstance(result, dict) and isinstance(result.get("url"), str))
        else:
            raise Refused(FAILED)
    if not final or searches or (web and not searched):
        raise Refused(FAILED)
    return final, sources
