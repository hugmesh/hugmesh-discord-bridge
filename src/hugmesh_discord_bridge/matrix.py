"""The bridge's calls to the homeserver, made as its own appservice user."""
import asyncio
import sys
import time
import urllib.parse
import uuid

from . import files

NAME_TTL = 600
FILE_TIMEOUT = 25           # seconds for one file; the homeserver waits 35 for an answer
RETRY_AFTER = (1, 4, 10)     # seconds between tries when the homeserver fails or is restarting


def _file_time():
    import aiohttp
    return aiohttp.ClientTimeout(total=FILE_TIMEOUT)


def _q(s):
    return urllib.parse.quote(s, safe="")


class Matrix:
    def __init__(self, http, settings):
        self.http, self.s = http, settings
        self._names = {}

    async def call(self, method, path, body=None, as_user=None):
        """(status, JSON object); status 0 when the homeserver cannot be reached. as_user: the bridge's user to act as; "" is
        nobody, None the bot."""
        user = self.s.matrix_bot_user if as_user is None else as_user
        try:
            async with self.http.request(method, f"{self.s.matrix_homeserver}/_matrix/client/v3{path}", json=body,
                                         headers={"Authorization": f"Bearer {self.s.matrix_as_token}"},
                                         params={"user_id": user} if user else {}) as r:
                try:
                    data = await r.json(content_type=None)
                except ValueError:
                    data = {}
                return r.status, data if isinstance(data, dict) else {}
        except Exception as e:                       # aiohttp's connection errors and time-outs
            print(f"hugmesh-discord-bridge: homeserver not reached: {type(e).__name__}", file=sys.stderr)
            return 0, {}

    async def whoami(self):
        """The bridge's own user id, as the homeserver knows it from the appservice token; None if it does not."""
        status, data = await self.call("GET", "/account/whoami")
        return data.get("user_id") if status == 200 else None

    async def _put_event(self, what, path, body, as_user=None):
        path = f"{path}/{uuid.uuid4().hex}"      # the same id at every try, so the homeserver never posts it twice
        status, data = await self.call("PUT", path, body, as_user)
        for wait in RETRY_AFTER:
            if 0 < status < 500:
                break
            await asyncio.sleep(wait)
            status, data = await self.call("PUT", path, body, as_user)
        if status != 200:
            print(f"hugmesh-discord-bridge: matrix {what} failed: HTTP {status} {data.get('errcode', '')}", file=sys.stderr)
        return data.get("event_id") if status == 200 else None

    async def send(self, room, content, kind="m.room.message", as_user=None):
        return await self._put_event("send", f"/rooms/{_q(room)}/send/{_q(kind)}", content, as_user)

    async def _read(self, url, limit, **kw):
        """A file's bytes; None when it is missing or larger than the limit."""
        async with self.http.get(url, timeout=_file_time(), **kw) as r:
            if r.status != 200:
                raise ValueError(f"HTTP {r.status}")
            data = bytearray()
            async for part in r.content.iter_chunked(1 << 16):
                data += part
                if len(data) > limit:
                    raise ValueError("too large")
            return bytes(data)

    def _auth(self):
        return {"Authorization": f"Bearer {self.s.matrix_as_token}"}

    async def copy_in(self, f):
        """Copy a Discord file to the homeserver. Returns its mxc address, or None when that did not work."""
        if f.size > files.MATRIX_MAX:
            return None
        try:
            data = await self._read(f.url, files.MATRIX_MAX)
            async with self.http.post(f"{self.s.matrix_homeserver}/_matrix/media/v3/upload", data=data,
                                      params={"filename": f.name}, timeout=_file_time(),
                                      headers={**self._auth(), "Content-Type": f.mimetype or "application/octet-stream"}) as r:
                mxc = (await r.json(content_type=None)).get("content_uri") if r.status == 200 else None
                if not files.mxc_parts(mxc):
                    raise ValueError(f"upload: HTTP {r.status}")
                return mxc
        except Exception as e:
            print(f"hugmesh-discord-bridge: a Discord file was not copied: {type(e).__name__}: {e}", file=sys.stderr)
            return None

    async def fetch(self, mxc):
        """A Matrix file's bytes for Discord, or None: no address (encrypted), too large, or not there."""
        parts = files.mxc_parts(mxc)
        if not parts:
            return None
        try:
            return await self._read(f"{self.s.matrix_homeserver}/_matrix/client/v1/media/download/{_q(parts[0])}/{_q(parts[1])}",
                                    files.DISCORD_MAX, headers=self._auth())
        except Exception as e:
            print(f"hugmesh-discord-bridge: a Matrix file was not copied: {type(e).__name__}: {e}", file=sys.stderr)
            return None

    async def redact(self, room, event_id, as_user=None):
        return await self._put_event("redact", f"/rooms/{_q(room)}/redact/{_q(event_id)}",
                                     {"reason": "deleted on Discord"}, as_user)

    async def bring(self, room, user):
        """Put one of the bridge's own users in the room: "ok", "banned", or "no" when the bot may not invite there."""
        status, _ = await self.call("POST", f"/join/{_q(room)}", {}, user)
        if status in (0, 200) or status >= 500:
            return "ok" if status == 200 else "no"
        _, member = await self.call("GET", f"/rooms/{_q(room)}/state/m.room.member/{_q(user)}")
        if member.get("membership") == "ban":
            return "banned"
        await self.call("POST", f"/rooms/{_q(room)}/invite", {"user_id": user})
        status, _ = await self.call("POST", f"/join/{_q(room)}", {}, user)
        return "ok" if status == 200 else "no"

    async def leave(self, room, user):
        await self.call("POST", f"/rooms/{_q(room)}/leave", {}, user)

    async def join(self, room):
        """Enter the room (public, or already invited). Returns what a moderator needs to know:
        "ok", "invite" (the bot has to be invited), "encrypted" (it cannot read this room) or "unreachable"."""
        status, _ = await self.call("POST", f"/join/{_q(room)}", {})
        if status == 0 or status >= 500:
            return "unreachable"
        if status != 200:
            return "invite"
        status, _ = await self.call("GET", f"/rooms/{_q(room)}/state/m.room.encryption")
        return "encrypted" if status == 200 else "ok"

    async def _name(self, key, path, field, fallback):
        hit = self._names.get(key)
        if hit and hit[0] > time.monotonic():
            return hit[1]
        status, data = await self.call("GET", path)
        v = data.get(field)
        name = v if status == 200 and isinstance(v, str) and v.strip() else fallback
        if len(self._names) > 5000:
            self._names.clear()
        self._names[key] = (time.monotonic() + NAME_TTL, name)
        return name

    async def room_name(self, room):
        return await self._name(room, f"/rooms/{_q(room)}/state/m.room.name", "name", "Matrix room")

    async def rooms(self):
        """The rooms a channel can be bridged to by name: those the bot is in and those in the public directory, as
        [{id, name, alias, joined}]. None when the homeserver did not answer. A private room the bot is not in is not
        listed: the bridge cannot see it, and must not reveal it."""
        status, mine = await self.call("GET", "/joined_rooms")
        status2, public = await self.call("GET", "/publicRooms")
        if status != 200 or status2 != 200:
            return None
        joined = [r for r in mine.get("joined_rooms") or [] if isinstance(r, str)]
        out = {}
        for r in public.get("chunk") or []:
            rid, alias = r.get("room_id"), r.get("canonical_alias")
            if isinstance(rid, str) and r.get("room_type") != "m.space":
                name = r.get("name")
                out[rid] = {"id": rid, "name": name if isinstance(name, str) and name.strip() else alias or rid,
                            "alias": alias, "joined": rid in joined}
        for rid in joined:
            if rid not in out:
                name = await self._name(rid, f"/rooms/{_q(rid)}/state/m.room.name", "name", "")
                alias = await self._name((rid, "alias"), f"/rooms/{_q(rid)}/state/m.room.canonical_alias", "alias", "")
                out[rid] = {"id": rid, "name": name or alias or rid, "alias": alias or None, "joined": True}
        return sorted(out.values(), key=lambda r: (r["name"].casefold(), r["id"]))

    async def display(self, mxid):
        """The person's name with their full id, because a name alone can be anyone's."""
        local = mxid[1:].split(":")[0]
        name = await self._name(mxid, f"/profile/{_q(mxid)}/displayname", "displayname", local)
        return mxid if name == local else f"{name[:40]} ({mxid})"
