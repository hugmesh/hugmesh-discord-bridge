"""Pictures, videos, other files and stickers, as they are on each side. Pure functions, no network."""
import dataclasses
import re

DISCORD_MAX = 10 * 1000 * 1000      # what Discord takes from a bot in a server without boosts
MATRIX_MAX = 20 * 1024 * 1024       # tuwunel's own default is a little more
SPOKEN = {"m.image": "an image", "m.video": "a video", "m.audio": "a sound", "m.file": "a file", "m.sticker": "a sticker"}
_MXC = re.compile(r"mxc://([A-Za-z0-9.:\[\]-]{1,255})/([A-Za-z0-9_-]{1,255})")
_ENDING = {"image/png": ".png", "image/apng": ".png", "image/webp": ".webp", "image/gif": ".gif", "image/jpeg": ".jpg"}


@dataclasses.dataclass(frozen=True)
class File:
    """A file on Discord. A sticker whose format is only an animation script has no url."""
    name: str
    url: str = ""
    size: int = 0
    mimetype: str = ""
    width: int | None = None
    height: int | None = None
    sticker: bool = False
    spoiler: bool = False


def spoken(files):
    """What a message without words says it is: "sent a file: a.pdf"."""
    if len(files) == 1:
        f = files[0]
        return f"[sent {SPOKEN[kind(f)]}: {f.name}]"
    return f"[sent {len(files)} files]" if files else ""


def kind(f):
    """The Matrix type for a Discord file. A spoiler is a plain file, so that nobody sees it without opening it."""
    if f.sticker:
        return "m.sticker"
    top = f.mimetype.split("/")[0]
    return f"m.{top}" if top in ("image", "video", "audio") and not f.spoiler and "svg" not in f.mimetype else "m.file"


def matrix_event(f, mxc):
    """(event type, content) that shows the uploaded file in a room."""
    k = kind(f)
    info = {"mimetype": f.mimetype or "application/octet-stream", "size": f.size, "w": f.width, "h": f.height}
    content = {"body": f.name, "url": mxc, "info": {a: v for a, v in info.items() if v}}
    if k == "m.sticker":
        content["info"].setdefault("w", 160)
        content["info"].setdefault("h", 160)
        return k, content
    return "m.room.message", {"msgtype": k, "filename": f.name, **content}


def mxc_parts(url):
    """(server, media id) of a Matrix file, or None."""
    m = _MXC.fullmatch(url) if isinstance(url, str) else None
    return m.groups() if m else None


def _drawing_with_picture(content):
    """The picture that comes with a drawing (SVG), which Discord does not show; None for anything else."""
    info = content.get("info")
    return info.get("thumbnail_url") if isinstance(info, dict) and info.get("mimetype") == "image/svg+xml" else None


def address(content):
    """Where the file for Discord is."""
    return _drawing_with_picture(content) or content.get("url")


def from_matrix(ev_type, content):
    """(what it is, file name, caption) of a Matrix message that carries a file, else None."""
    k = "m.sticker" if ev_type == "m.sticker" else content.get("msgtype")
    if k not in SPOKEN:
        return None
    text = lambda v: v if isinstance(v, str) else ""
    body, name = text(content.get("body")), text(content.get("filename"))
    caption = body if name and name != body else ""
    name = re.sub(r"[\x00-\x1f/\\\\]+", " ", name or body).strip()[:120]
    info = content.get("info")
    ending = _ENDING.get(text(info.get("mimetype")) if isinstance(info, dict) else "", "")
    if _drawing_with_picture(content):
        name = (name[:-4] if name.lower().endswith(".svg") else name or "drawing") + ".png"
    if k == "m.sticker" and not name.lower().endswith(ending or ".png"):
        name = (name or "sticker") + (ending or ".png")       # Discord shows it as a picture only with an ending
    return k, name, caption
