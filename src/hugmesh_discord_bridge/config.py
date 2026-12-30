"""Settings from the environment. Secrets also come from `<NAME>_FILE`. Fails closed: a bad
or missing setting stops the process with a message naming the variable."""
import os
import re
from dataclasses import dataclass

PFX = "BRIDGE_"


class ConfigError(Exception):
    pass


def _get(env, name, required=False):
    f = env.get(PFX + name + "_FILE")
    if f:
        try:
            with open(f, encoding="utf-8") as fh:
                v = fh.read().strip()
        except OSError as e:
            raise ConfigError(f"{PFX}{name}_FILE: cannot read {f}: {e.strerror}")
    else:
        v = env.get(PFX + name, "").strip()
    if required and not v:
        raise ConfigError(f"{PFX}{name} is required (or {PFX}{name}_FILE)")
    return v


@dataclass(frozen=True)
class Link:
    discord_channel_id: int
    matrix_room_id: str


@dataclass(frozen=True)
class Settings:
    discord_token: str
    matrix_homeserver: str
    matrix_as_token: str
    matrix_hs_token: str
    matrix_bot_user: str
    links: tuple
    listen_port: int
    admin_token: str = ""
    state_file: str = ""


def load(env=None):
    env = os.environ if env is None else env
    token = _get(env, "DISCORD_TOKEN")
    if token.startswith("REPLACE_WITH"):    # a mesh's placeholder until its operator has a bot
        token = ""
    if not token and _get(env, "IDLE_WITHOUT_TOKEN") != "true":
        raise ConfigError(f"{PFX}DISCORD_TOKEN is required (or {PFX}DISCORD_TOKEN_FILE)")
    hs = _get(env, "MATRIX_HOMESERVER", True).rstrip("/")
    if not re.match(r"^https?://[^\s/]+", hs):
        raise ConfigError(f"{PFX}MATRIX_HOMESERVER must be an http(s) URL, got {hs!r}")
    as_token = _get(env, "MATRIX_AS_TOKEN", True)
    hs_token = _get(env, "MATRIX_HS_TOKEN", True)
    bot = _get(env, "MATRIX_BOT_USER")
    if bot and not re.fullmatch(r"@[^\s:]+:[^\s]+", bot):
        raise ConfigError(f"{PFX}MATRIX_BOT_USER must look like @name:server, got {bot!r}")
    links = []
    for item in filter(None, (s.strip() for s in _get(env, "LINKS").split(","))):
        m = re.fullmatch(r"(\d{15,25})=(![^\s]+)", item)
        if not m:
            raise ConfigError(f"{PFX}LINKS entry {item!r} must be <discord channel id>=<!matrix room id>")
        links.append(Link(int(m.group(1)), m.group(2)))
    if len({l.discord_channel_id for l in links}) != len(links):
        raise ConfigError(f"{PFX}LINKS names a Discord channel twice")
    port = _get(env, "PORT") or "8080"
    if not port.isdigit() or not 0 < int(port) < 65536:
        raise ConfigError(f"{PFX}PORT must be 1-65535, got {port!r}")
    admin = _get(env, "ADMIN_TOKEN")
    if admin and len(admin) < 24:
        raise ConfigError(f"{PFX}ADMIN_TOKEN must be at least 24 characters")
    return Settings(token, hs, as_token, hs_token, bot, tuple(links), int(port), admin, _get(env, "STATE_FILE"))
