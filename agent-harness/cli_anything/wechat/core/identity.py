"""Use the same validated nickname in the host and the private desktop."""
import os
import re

BOT_NAME = os.environ.get("WX_BOT_NAME", "hermes")
if (not re.fullmatch(r"[a-zA-Z0-9\u4e00-\u9fff][a-zA-Z0-9\u4e00-\u9fff_-]{0,23}", BOT_NAME)
        or BOT_NAME.lower() in {"所有人", "全体成员", "大家", "all", "everyone"}):
    raise SystemExit("Bot 名称须为 1 至 24 个汉字、英文字母或数字，中间或末尾可用 _ 和 -。请勿使用全体称呼。")

DISPLAY = "Hermes" if BOT_NAME == "hermes" else BOT_NAME
HEADER = "HERMES" if BOT_NAME == "hermes" else BOT_NAME
