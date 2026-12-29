"""Entry point: the Discord client and the Matrix appservice listener, joined by Bridge."""
import asyncio
import sys
import urllib.parse
import uuid

from . import config
from .bridge import Bridge
from .links import LinkStore
from .admin import AdminApi


class Names:
    def __init__(self, client):
        self.client = client

    def discord_context(self, channel_id):
        ch = self.client.get_channel(channel_id)
        return (getattr(ch, "name", str(channel_id)), getattr(getattr(ch, "guild", None), "name", "Discord"))

    def matrix_display(self, mxid):
        return mxid

    def matrix_room(self, room_id):
        return room_id


async def run(s):
    import aiohttp
    from aiohttp import web
    import discord

    intents = discord.Intents.default()
    intents.message_content = True
    client = discord.Client(intents=intents)
    http = aiohttp.ClientSession()

    async def send_matrix(room, event):
        url = (f"{s.matrix_homeserver}/_matrix/client/v3/rooms/{urllib.parse.quote(room, safe='')}"
               f"/send/m.room.message/{uuid.uuid4().hex}")
        async with http.put(url, json=event, headers={"Authorization": f"Bearer {s.matrix_as_token}"},
                            params={"user_id": s.matrix_bot_user}) as r:
            if r.status >= 300:
                print(f"hugmesh-discord-bridge: matrix send failed: HTTP {r.status}", file=sys.stderr)

    async def send_discord(channel_id, text):
        ch = client.get_channel(channel_id)
        if ch is None:
            print(f"hugmesh-discord-bridge: discord channel {channel_id} not visible", file=sys.stderr)
            return
        await ch.send(text, allowed_mentions=discord.AllowedMentions.none())

    links = LinkStore(s.links, s.state_file or None)
    bridge = Bridge(s, send_matrix, send_discord, Names(client), links)

    @client.event
    async def on_ready():
        seen = [l for l in s.links if client.get_channel(l.discord_channel_id)]
        print(f"hugmesh-discord-bridge: logged in; {len(seen)}/{len(s.links)} linked channels visible")

    @client.event
    async def on_message(m):
        await bridge.on_discord_message(m.channel.id, m.author.display_name, m.author.bot, m.content,
                                        [a.url for a in m.attachments])

    def token(req):
        h = req.headers.get("Authorization", "")
        return h[7:] if h.startswith("Bearer ") else req.query.get("access_token")

    async def txn(req):
        if not bridge.authorised(token(req)):
            return web.json_response({"errcode": "M_FORBIDDEN"}, status=403)
        body = await req.json()
        await bridge.on_matrix_transaction(req.match_info["txn"], body.get("events", []))
        return web.json_response({})

    async def not_ours(req):
        if not bridge.authorised(token(req)):
            return web.json_response({"errcode": "M_FORBIDDEN"}, status=403)
        return web.json_response({"errcode": "M_NOT_FOUND"}, status=404)

    api = AdminApi(s.admin_token, links, lambda: client.guilds, lambda: client.application_id)
    app = web.Application()
    app.add_routes(api.routes(web) + [web.get("/healthz", lambda r: web.Response(text="ok")),
                    web.put("/_matrix/app/v1/transactions/{txn}", txn),
                    web.get("/_matrix/app/v1/users/{u}", not_ours),
                    web.get("/_matrix/app/v1/rooms/{r}", not_ours)])
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", s.listen_port).start()
    await client.start(s.discord_token)


def main():
    try:
        s = config.load()
    except config.ConfigError as e:
        print(f"hugmesh-discord-bridge: {e}", file=sys.stderr)
        return 1
    asyncio.run(run(s))
    return 0


if __name__ == "__main__":
    sys.exit(main())
