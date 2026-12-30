"""The bridge's admin API, for the BFF behind the moderator page. Off unless BRIDGE_ADMIN_TOKEN is set; every
call needs `Authorization: Bearer <that token>`. It lists the servers (guilds) the bot is in with their text
channels and the link that adds the bot to another server, and adds or removes channel <-> room links. It
never returns a secret."""
import hmac

from .links import LinkError

TEXT = ("text", "news")

# What the bot needs in a server: View Channels (1 << 10), Send Messages (1 << 11), Read Message History (1 << 16).
# Nothing more, so a server owner who adds it grants no moderation or admin power.
INVITE_PERMISSIONS = (1 << 10) | (1 << 11) | (1 << 16)


def invite_url(application_id):
    """Discord's own page for adding this bot to a server the person manages, or None before the bot has signed in."""
    if not application_id:
        return None
    return (f"https://discord.com/oauth2/authorize?client_id={int(application_id)}"
            f"&scope=bot&permissions={INVITE_PERMISSIONS}")


def _text_channels(guild):
    return [{"id": str(c.id), "name": c.name} for c in getattr(guild, "channels", [])
            if str(getattr(c, "type", "")).split(".")[-1] in TEXT]


class AdminApi:
    def __init__(self, token, links, guilds, application_id=lambda: None, enter=None, room_state=None, bot_user=None):
        """enter(room) is a coroutine that puts the bot in the room; room_state maps a room to how that went."""
        self.enter, self.room_state, self.bot_user = enter, room_state if room_state is not None else {}, bot_user
        self.token, self.links, self.guilds, self.application_id = token, links, guilds, application_id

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

        async def remove(req):
            if not self.ok(req):
                return deny()
            try:
                self.links.remove(int(req.match_info["cid"]))
            except (ValueError, LinkError) as e:
                return web.json_response({"error": str(e)}, status=404 if "no such" in str(e) else 400)
            return web.json_response({"links": self.view()})

        return [web.get("/admin/v1/servers", guilds), web.get("/admin/v1/links", listing),
                web.post("/admin/v1/links", add), web.delete("/admin/v1/links/{cid}", remove)]
