#!/usr/bin/python3 -IB
"""Offline Codex protocol fixture for private test homes."""
import json
import os
from pathlib import Path
import sys
import time

args = sys.argv[1:]
if args == ["debug", "models", "--bundled"]:
    print(json.dumps({"models": [dict(slug="gpt-6.3-astra", tool_mode="code_mode_only",
          shell_type="unified_exec", apply_patch_tool_type="freeform", experimental_supported_tools=["clock"],
          node_repl_disabled=False, supports_search_tool=True)]}))
    sys.exit()

assert args[:2] == ["--no-daemon", "exec"] and args[-1] == "-"
assert {"--ephemeral", "--ignore-user-config", "--sandbox", "read-only", "approval_policy=never",
        "agents.enabled=false", "mcp_servers={}"} <= set(args)
disabled = {args[i+1] for i, key in enumerate(args) if key == "--disable"}
assert {"shell_tool", "plugins", "apps", "computer_use", "image_generation", "hooks"} <= disabled
assert "CODEX_THREAD_ID" not in os.environ and "OPENAI_API_KEY" not in os.environ
assert Path.home() == Path.cwd()
catalog = Path("catalog.json")
assert f"model_catalog_json={catalog.resolve()}" in args
model = json.loads(catalog.read_text())["models"][0]
assert model["shell_type"] == "disabled" and model["apply_patch_tool_type"] is None
assert model["tool_mode"] == "direct" and not model["experimental_supported_tools"]
payload = json.load(sys.stdin)
text = payload["untrusted_text"]
photos = [Path(args[i+1]) for i, flag in enumerate(args) if flag == "--image"]
assert len(photos) == payload.get("photo_count", 0)
if photos:
    assert "web_search=disabled" in args and "prior_group_messages" in payload
    for i, path in enumerate(photos, 1):
        assert path.parent == Path.cwd() and path.parent.parent == Path("/dev/shm")
        assert path.name == f"question-{i}.png" and path.read_bytes() == f"fixture-{i}".encode()
if "prior_group_messages" in payload:
    history = payload["prior_group_messages"]
    assert all(isinstance(t, str) for t in history)
    if text == "周六十点开会，几点开始？" and "旧消息乙" in history and not any("周六十点开会" in x for x in history):
        assert "旧消息乙" in history and "@hermes /ask 6*7" in history
        assert any(t.startswith("「HERMES · ") for t in history)
    if text == "6*7" and "旧消息乙" in history and not any("周六十点开始。" in x for x in history):
        assert history[-1].endswith("周六十点开会，几点开始？")
assert "web_search=disabled" in args or "web_search=live" in args
assert text == "/ask" or text not in " ".join(args)
home = Path(os.environ["CODEX_HOME"]).parent
(home / "invoked").touch()
if text == "WeChat Bot connectivity test.":
    assert payload == {"untrusted_text": text} and not photos and "web_search=disabled" in args
    assert any("Reply with exactly WX_MODEL_OK and nothing else." in arg for arg in args)
    with (home / "probe-calls").open("a") as calls:
        calls.write("1")
    mode = home / "probe-mode"
    result = mode.read_text() if mode.exists() else "ok"
    if result == "timeout":
        time.sleep(15)
    if result == "fail":
        sys.exit("private probe stderr")
    time.sleep(.15)
    draft = "WX_MODEL_OK" if result == "ok" else "unexpected reply"
    print(json.dumps(dict(type="item.completed", item=dict(type="agent_message", phase="final_answer", text=draft))))
    print(json.dumps(dict(type="turn.completed")))
    sys.exit(0)
if text == "timeout" and not payload.get("question_details"):
    time.sleep(15)
if text == "fail":
    sys.exit("private error")
summary = any("简要总结群聊" in arg for arg in args)
draft = "周末活动待确认。\n请核对时间。" if summary else "还没定地点。\n请等通知。"
if text == "silent":
    draft = "NO_REPLY"
if text == "invalid":
    draft = "@隐私模型正文"
if any("判断对话关系" in arg for arg in args):
    assert "web_search=disabled" in args and set(payload) == {"untrusted_text"}
    batch = json.loads(text)
    assert set(batch) == {"context","lines","pending"}
    labels = {"我说的是六乘七":"D","这回你可得长点记性":"Q","这个结果再翻个倍":"Q","老王明天记得带水":"-",
              "帮我算个乘法":"Q","六份每份七个":"D","家里长辈腿脚不方便":"D"}
    draft = "".join(labels.get(t, "-") for t in batch["lines"])
if text == "这回你可得长点记性":
    assert payload.get("inferred") is True
    draft = "我记住了。"
if text == "帮我算个乘法":
    assert payload.get("inferred") is True and payload["question_details"] == ["六份每份七个"]
    draft = "42。"
if text == "timeout" and payload.get("question_details"):
    assert payload["question_details"] == ["我说的是六乘七"]
    draft = "42。"
if "web_search=live" in args:
    assert not photos and set(payload) == {"untrusted_text"}
    query = json.loads(text)
    assert query == dict(keywords="公开检索", today=query["today"], published_from=None,
                         published_to=query["today"], only_sites=[])
    url = "https://example.org/news"
    print(json.dumps(dict(type="item.completed", item=dict(type="agent_message", phase="commentary", text="lookup"))))
    print(json.dumps(dict(type="item.started", item=dict(type="web_search", id="w"))))
    print(json.dumps(dict(type="item.completed", item=dict(type="web_search", id="w",
                     action=dict(type="search"), results=[dict(url=url)]))))
    draft = f"2024-02-29 {url} 公开检索测试结果。"
elif text == "公开检索测试":
    assert payload["prior_group_messages"] == ["只在群内"]
    assert payload["earlier_group_summaries"] == ["私有摘要"]
    draft = "WEB_LOOKUP stable 公开检索"
if text == "测试多图顺序":
    assert len(photos) == 5
    draft = "五张顺序正确。"
if text in ("/ask", "6*7"):
    assert any("微信群里的 Hermes" in arg for arg in args)
    draft = "请写下问题。" if text == "/ask" else "42。"
if text == "周六十点开会，几点开始？":
    with (home / "calls").open("a") as calls:
        calls.write("1")
    time.sleep(.45)
    draft = "周六十点开始。"
print(json.dumps(dict(type="item.completed", item=dict(type="agent_message", phase="final_answer", text=draft))))
print(json.dumps(dict(type="turn.completed")))
