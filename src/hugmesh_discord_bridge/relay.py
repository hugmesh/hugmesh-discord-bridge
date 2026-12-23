"""How a relayed message reads on each side: WHO said it and WHERE. Pure functions, no network."""
import html
import re

DISCORD_LIMIT = 2000
_MENTION = re.compile(r"@(everyone|here)\b")


def _clean(s, n):
    s = re.sub(r"[\r\n]+", " ", s or "").strip()
    return s[: n - 1] + "…" if len(s) > n else s


def discord_to_matrix(author, channel, server, text):
    """A Discord message as a Matrix m.text event body: plain body plus an HTML body."""
    who, where = _clean(author, 64) or "unknown", f"#{_clean(channel, 64)} on {_clean(server, 64)}"
    body = f"[Discord · {where}] {who}: {text}"
    fbody = (f"<strong>{html.escape(who)}</strong> <sub>(Discord · {html.escape(where)})</sub>: "
             f"{html.escape(text).replace(chr(10), '<br>')}")
    return {"msgtype": "m.text", "body": body, "format": "org.matrix.custom.html", "formatted_body": fbody}


def matrix_to_discord(sender, room, text):
    """A Matrix message as Discord content. @everyone/@here are defanged; callers must also send
    allowed_mentions=none, so a Matrix user can never ping a Discord server."""
    who, where = _clean(sender, 64) or "unknown", _clean(room, 64) or "Matrix"
    head = f"**{who}** (Matrix · {where}): "
    safe = _MENTION.sub(lambda m: "@\u200b" + m.group(1), text)
    room_left = DISCORD_LIMIT - len(head)
    if len(safe) > room_left:
        safe = safe[: room_left - 1] + "…"
    return head + safe
