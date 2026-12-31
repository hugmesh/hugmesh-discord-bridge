"""How a relayed message reads on each side: WHO said it and WHERE. Pure functions, no network."""
import html
import re

DISCORD_LIMIT = 2000
_MENTION = re.compile(r"@(everyone|here)\b")
_EMOJI = re.compile(r"<a?(:\w{1,64}:)\d{1,20}>")


def _clean(s, n):
    s = re.sub(r"[\r\n]+", " ", s or "").strip()
    return s[: n - 1] + "…" if len(s) > n else s


def emoji_names(text):
    """A server's own emoji as its name, :party_cat:, instead of Discord's code for it."""
    return _EMOJI.sub(r"\1", text)


def discord_to_matrix(author, channel, server, text):
    """A Discord message as a Matrix m.text event body: plain body plus an HTML body."""
    who, where = _clean(author, 64) or "unknown", f"#{_clean(channel, 64)} on {_clean(server, 64)}"
    body = f"[Discord · {where}] {who}: {text}"
    fbody = (f"<strong>{html.escape(who)}</strong> <sub>(Discord · {html.escape(where)})</sub>: "
             f"{html.escape(text).replace(chr(10), '<br>')}")
    return {"msgtype": "m.text", "body": body, "format": "org.matrix.custom.html", "formatted_body": fbody}


def replacement(event_id, content):
    """The Matrix edit that turns the event into this content."""
    marked = {k: "* " + content[k] for k in ("body", "formatted_body") if k in content}
    return {**content, **marked,
            "m.new_content": content, "m.relates_to": {"rel_type": "m.replace", "event_id": event_id}}


def without_quote(body):
    """A reply's own words, without the quoted lines older Matrix apps put before them."""
    lines = body.split("\n")
    if not lines[0].startswith("> <"):
        return body
    while lines and lines[0].startswith(">"):
        lines.pop(0)
    return "\n".join(lines).lstrip("\n")


def _plain(s):
    """A name as Discord shows it, so nobody can style themselves out of the bold name."""
    return re.sub(r"([\\*_~`|\[\]])", r"\\\1", s)


def matrix_to_discord(sender, room, text):
    """A Matrix message as Discord content. @everyone/@here are defanged; callers must also send
    allowed_mentions=none, so a Matrix user can never ping a Discord server."""
    who, where = _clean(sender, 64) or "unknown", _clean(room, 64) or "Matrix"
    head = f"**{_plain(who)}** (Matrix · {_plain(where)}): "
    head, safe = (_MENTION.sub(lambda m: "@\u200b" + m.group(1), t) for t in (head, text))
    room_left = DISCORD_LIMIT - len(head)
    if len(safe) > room_left:
        safe = safe[: room_left - 1] + "…"
    return head + safe
