"""The bridge's admin API, for the BFF behind the moderator page. Off unless BRIDGE_ADMIN_TOKEN is set; every
call needs `Authorization: Bearer <that token>`. It lists the servers (guilds) the bot is in with their text
channels and the link that adds the bot to another server, adds or removes channel <-> room links, lists the
Matrix rooms the bot can see so that a page can match them to channels by name, says
whether a person is a member of a server, and posts one message as the bot. It never returns a secret."""
import hmac
import re
import sys
import time

from .links import LinkError
from .pairs import Pairs

TEXT = ("text", "news")
ID = re.compile(r"[0-9]{1,20}", re.ASCII)

# What the bot needs in a server: View Channels (1 << 10), Send Messages (1 << 11),
# Attach Files (1 << 15), Read Message History (1 << 16).
# Nothing more, so a server owner who adds it grants no moderation or admin power.
INVITE_PERMISSIONS = (1 << 10) | (1 << 11) | (1 << 15) | (1 << 16)

ANNOUNCE_EVERY = 24 * 3600


def invite_url(application_id):
    """Discord's own page for adding this bot to a server the person manages, or None before the bot has signed in."""
    if not application_id:
        return None
    return (f"https://discord.com/oauth2/authorize?client_id={int(application_id)}"
            f"&scope=bot&permissions={INVITE_PERMISSIONS}")


def _sees(guild, channel):
    """Whether the bot may look into the channel. Discord also names the ones it may not (as "___hidden___")."""
    me, allowed = getattr(guild, "me", None), getattr(channel, "permissions_for", None)
    return allowed(me).view_channel if me and allowed else True


def _text_channels(guild):
    return [{"id": str(c.id), "name": c.name} for c in getattr(guild, "channels", [])
            if str(getattr(c, "type", "")).split(".")[-1] in TEXT and _sees(guild, c)]


class AdminApi:
    def __init__(self, token, links, guilds, application_id=lambda: None, enter=None, room_state=None, bot_user=None,
                 is_member=None, say=None, rooms=None, left=None, pairs=None):
        """enter(room) is a coroutine that puts the bot in the room; room_state maps a room to how that went.
        is_member(server, user) and say(channel_id, text) are coroutines that ask and tell Discord. rooms() is a
        coroutine: the Matrix rooms the bridge can see, or None when the homeserver did not answer. left(room) is a
        coroutine for a room that is not bridged any more."""
        self.is_member, self.say, self.rooms, self.left = is_member, say, rooms, left
        self.pairs = pairs if pairs is not None else Pairs()
        self.enter, self.room_state, self.bot_user = enter, room_state if room_state is not None else {}, bot_user
        self.token, self.links, self.guilds, self.application_id = token, links, guilds, application_id

    def cooled(self, cid):
        """Whether a day has passed since the last announcement in the channel, so that nobody is pestered."""
        return time.time() - self.pairs.announced(cid) >= ANNOUNCE_EVERY

    def ok(self, req):
        h = req.headers.get("Authorization", "")
        return bool(self.token) and h.startswith("Bearer ") and hmac.compare_digest(h[7:], self.token)

    def view(self):
        names = {}
        for g in self.guilds():
            for c in _text_channels(g):
                names[int(c["id"])] = (c["name"], g.name)
        return [{"discord_channel_id": str(l.discord_channel_id), "matrix_room_id": l.matrix_room_id,
                 "room_state": self.room_state.get(l.matrix_room_id), "bot_user": self.bot_user,
                 "pinned": self.links.is_pinned(l.discord_channel_id),
                 "channel": names.get(l.discord_channel_id, (None, None))[0],
                 "server": names.get(l.discord_channel_id, (None, None))[1]} for l in self.links.all()]

    def routes(self, web):
        def deny():
            return web.json_response({"error": "forbidden"}, status=403)

        async def guilds(req):
            if not self.ok(req):
                return deny()
            return web.json_response({"servers": [{"id": str(g.id), "name": g.name, "channels": _text_channels(g)}
                                                  for g in self.guilds()],
                                      "invite_url": invite_url(self.application_id())})

        async def listing(req):
            if not self.ok(req):
                return deny()
            if self.enter:                     # a room that was not ready may be by now
                for l in self.links.all():
                    if self.room_state.get(l.matrix_room_id) != "ok":
                        await self.enter(l.matrix_room_id)
            return web.json_response({"links": self.view()})

        async def add(req):
            if not self.ok(req):
                return deny()
            try:
                body = await req.json()
                cid = int(body.get("discord_channel_id"))
            except (ValueError, TypeError):
                return web.json_response({"error": "discord_channel_id must be a number"}, status=400)
            visible = {int(c["id"]) for g in self.guilds() for c in _text_channels(g)}
            if cid not in visible:
                return web.json_response({"error": "the bot cannot see that channel; add the bot to the server first"},
                                         status=422)
            try:
                self.links.add(cid, body.get("matrix_room_id"))
            except LinkError as e:
                return web.json_response({"error": str(e)}, status=409 if "already" in str(e) else 400)
            if self.enter:
                await self.enter(body["matrix_room_id"])
            return web.json_response({"links": self.view()}, status=201)

        async def change(req):
            if not self.ok(req):
                return deny()
            try:
                cid, room = int(req.match_info["cid"]), (await req.json()).get("matrix_room_id")
            except (ValueError, TypeError, AttributeError):
                return web.json_response({"error": "the channel must be a number, and the body must name a room"}, status=400)
            if cid not in {int(c["id"]) for g in self.guilds() for c in _text_channels(g)}:
                return web.json_response({"error": "the bot cannot see that channel; add the bot to the server first"},
                                         status=422)
            old = self.links.by_channel(cid)
            try:
                self.links.set(cid, room)
            except LinkError as e:
                return web.json_response({"error": str(e)}, status=409 if "already" in str(e) else 400)
            if self.left and old and old.matrix_room_id != room:
                await self.left(old.matrix_room_id)
            if self.enter:
                await self.enter(room)
            return web.json_response({"links": self.view()})

        async def rooms(req):
            if not self.ok(req):
                return deny()
            found = await self.rooms() if self.rooms else None
            if found is None:
                return web.json_response({"error": "the chat server did not answer"}, status=502)
            return web.json_response({"rooms": found})

        async def remove(req):
            if not self.ok(req):
                return deny()
            try:
                old = self.links.by_channel(int(req.match_info["cid"]))
                self.links.remove(int(req.match_info["cid"]))
            except (ValueError, LinkError) as e:
                return web.json_response({"error": str(e)}, status=404 if "no such" in str(e) else 400)
            if self.left:
                await self.left(old.matrix_room_id)
            return web.json_response({"links": self.view()})

        async def member(req):
            if not self.ok(req):
                return deny()
            sid, uid = req.match_info["sid"], req.match_info["uid"]
            if not (ID.fullmatch(sid) and ID.fullmatch(uid)):
                return web.json_response({"error": "server and user must be Discord ids"}, status=400)
            server = next((g for g in self.guilds() if g.id == int(sid)), None)
            if server is None or not self.is_member:
                return web.json_response({"error": "the bot is not in that server"}, status=404)
            try:
                return web.json_response({"member": bool(await self.is_member(server, int(uid)))})
            except Exception as e:             # Discord did not answer: "unknown" must never read as "yes"
                print(f"hugmesh-discord-bridge: member check failed: {type(e).__name__}", file=sys.stderr)
                return web.json_response({"error": "Discord did not answer"}, status=502)

        async def message(req):
            if not self.ok(req):
                return deny()
            try:
                body = await req.json()
                cid, text = int(body.get("discord_channel_id")), body.get("text")
            except (ValueError, TypeError, AttributeError):
                return web.json_response({"error": "discord_channel_id must be a number"}, status=400)
            if not isinstance(text, str) or not text.strip() or len(text) > 2000:
                return web.json_response({"error": "text must have 1 to 2000 characters"}, status=400)
            if not self.say or cid not in {int(c["id"]) for g in self.guilds() for c in _text_channels(g)}:
                return web.json_response({"error": "the bot cannot see that channel"}, status=422)
            if not self.cooled(cid):
                return web.json_response({"error": "the bot already posted in that channel today"}, status=429)
            try:
                sent = await self.say(cid, text.strip())
            except Exception as e:
                print(f"hugmesh-discord-bridge: posting failed: {type(e).__name__}", file=sys.stderr)
                sent = None
            if not sent:
                return web.json_response({"error": "Discord refused the message; the bot may not be allowed to write there"},
                                         status=422)
            self.pairs.announce(cid, time.time())
            return web.json_response({"posted": True}, status=201)

        return [web.get("/admin/v1/servers/{sid}/members/{uid}", member), web.post("/admin/v1/messages", message),
                web.get("/admin/v1/servers", guilds), web.get("/admin/v1/links", listing),
                web.get("/admin/v1/rooms", rooms), web.put("/admin/v1/links/{cid}", change),
                web.post("/admin/v1/links", add), web.delete("/admin/v1/links/{cid}", remove)]
