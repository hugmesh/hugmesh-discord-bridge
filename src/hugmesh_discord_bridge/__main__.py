"""Entry point: the Discord client and the Matrix appservice listener, joined by Bridge."""
import asyncio
import dataclasses
import io
import os
import sys

from . import config
from .admin import AdminApi
from .bridge import Bridge
from .files import File
from .links import LinkStore
from .invite import InviteApi
from .manage import ManageApi
from .matrix import Matrix
from .pairs import Pairs
from .people import Person
from .roster import Roster


class NoDiscord:
    """Stands in for the Discord client while the mesh has no bot token: the admin API answers, nothing is relayed."""
    guilds, application_id = (), None

    def is_ready(self):
        return True

    def get_channel(self, _):
        return None

    async def start(self, _):
        print("hugmesh-discord-bridge: no Discord bot token yet; waiting. Set BRIDGE_DISCORD_TOKEN and restart.")
        await asyncio.Event().wait()


async def with_own_name(s, http):
    """The settings with the bridge's Matrix user filled in; asks the homeserver until it answers."""
    said = False
    while not s.matrix_bot_user:
        me = await Matrix(http, s).whoami()
        if me:
            print(f"hugmesh-discord-bridge: this bridge is {me}")
            return dataclasses.replace(s, matrix_bot_user=me)
        if not said:
            print("hugmesh-discord-bridge: the homeserver does not know this bridge yet; asking again", file=sys.stderr)
            said = True
        await asyncio.sleep(5)
    return s


class Discord:
    """What Bridge needs from discord.py."""
    def __init__(self, client):
        import discord
        self.client, self.lib = client, discord
        self.quiet = discord.AllowedMentions.none()
        self.refusals = (discord.HTTPException,)

    def context(self, channel_id):
        ch = self.client.get_channel(channel_id)
        return getattr(ch, "name", str(channel_id)), getattr(getattr(ch, "guild", None), "name", "Discord")

    def _channel(self, channel_id):
        ch = self.client.get_channel(channel_id)
        if ch is None:
            print(f"hugmesh-discord-bridge: discord channel {channel_id} not visible", file=sys.stderr)
        return ch

    async def send(self, channel_id, text, reply_to=None, file=None, tag=()):
        ch = self._channel(channel_id)
        if ch is None:
            return None
        ref = None
        if reply_to:
            ref = self.lib.MessageReference(message_id=reply_to, channel_id=channel_id, fail_if_not_exists=False)
        # Only the people named in the message are notified: never @everyone, a role, or the author of what is answered.
        quiet = self.lib.AllowedMentions(everyone=False, roles=False, replied_user=False,
                                         users=[self.lib.Object(i) for i in tag])
        more = {"file": self.lib.File(io.BytesIO(file[1]), filename=file[0])} if file else {}
        try:
            return (await ch.send(text, reference=ref, mention_author=False, allowed_mentions=quiet, **more)).id
        except self.lib.HTTPException as e:
            if not file:
                raise
            # No right to attach files here, or too large for this server: the words still go.
            print(f"hugmesh-discord-bridge: Discord refused a file: {e.status} {e.code}", file=sys.stderr)
            return (await ch.send(f"{text} [sent a file: {file[0]}]"[:2000], reference=ref, mention_author=False,
                                  allowed_mentions=quiet)).id

    async def account(self, user_id):
        """Anybody's public Discord profile, on a shared server or not; None when there is no such account."""
        try:
            return self.client.get_user(user_id) or await self.client.fetch_user(user_id)
        except self.lib.NotFound:
            return None

    def members(self, channel_id):
        """[(id, username, shown name)] of the people who can read the channel; empty when Discord does not let the
        bot know them (the Server Members Intent)."""
        return [(m.id, m.name, m.display_name) for m in getattr(self.client.get_channel(channel_id), "members", ())
                if not m.bot]

    def _emoji(self, ch, emoji):
        own = next((e for e in getattr(ch.guild, "emojis", ()) if f":{e.name}:" == emoji), None)
        return [own] if own else [emoji, emoji.replace("\ufe0f", "")]    # Matrix apps add a mark Discord may refuse

    async def react(self, channel_id, message_id, emoji):
        ch = self._channel(channel_id)
        for e in self._emoji(ch, emoji) if ch else ():
            try:
                await ch.get_partial_message(message_id).add_reaction(e)
                return True
            except (self.lib.HTTPException, TypeError):
                pass                            # not an emoji Discord knows, or the message is gone
        return False

    async def unreact(self, channel_id, message_id, emoji):
        ch = self._channel(channel_id)
        for e in self._emoji(ch, emoji) if ch else ():
            try:
                return await ch.get_partial_message(message_id).remove_reaction(e, self.client.user)
            except (self.lib.HTTPException, TypeError):
                pass

    async def is_member(self, guild, user_id):
        """Asks Discord itself, so it needs no member list. Someone who has not accepted the server's rules yet
        (membership screening) does not count."""
        try:
            return not (await guild.fetch_member(user_id)).pending
        except self.lib.NotFound:
            return False

    async def edit(self, channel_id, message_id, text):
        ch = self._channel(channel_id)
        if ch is not None:
            await ch.get_partial_message(message_id).edit(content=text, allowed_mentions=self.quiet)

    async def delete(self, channel_id, message_id):
        ch = self._channel(channel_id)
        if ch is not None:
            try:
                await ch.get_partial_message(message_id).delete()
            except self.lib.NotFound:
                pass                            # already gone, which is what was asked for


def web_app(s, bridge, client):
    from aiohttp import web

    def token(req):
        h = req.headers.get("Authorization", "")
        return h[7:] if h.startswith("Bearer ") else req.query.get("access_token")

    async def txn(req):
        if not bridge.authorised(token(req)):
            return web.json_response({"errcode": "M_FORBIDDEN"}, status=403)
        if not client.is_ready():               # not signed in to Discord yet: the homeserver tries again later
            return web.json_response({"errcode": "M_UNKNOWN", "error": "starting"}, status=503)
        body = await req.json()
        await bridge.on_matrix_transaction(req.match_info["txn"], body.get("events", []))
        return web.json_response({})

    async def not_ours(req):
        if not bridge.authorised(token(req)):
            return web.json_response({"errcode": "M_FORBIDDEN"}, status=403)
        return web.json_response({"errcode": "M_NOT_FOUND"}, status=404)

    api = AdminApi(s.admin_token, bridge.links, lambda: client.guilds, lambda: client.application_id,
                   bridge.enter, bridge.room_state, s.matrix_bot_user,
                   bridge.discord.is_member, bridge.discord.send, bridge.matrix.rooms, bridge.people.empty, bridge.pairs)
    app = web.Application(client_max_size=16 * 1024 * 1024)
    roster = Roster(api, client.get_channel, bridge.people, lambda: getattr(getattr(client, "intents", None), "presences", False))
    app.add_routes(api.routes(web) + ManageApi(api, bridge.discord.refusals).routes(web) + roster.routes(web)
                   + InviteApi(api, bridge.discord.account, bridge.discord.refusals).routes(web) + [web.get("/healthz", lambda r: web.Response(text="ok")),
                    web.put("/_matrix/app/v1/transactions/{txn}", txn),
                    web.get("/_matrix/app/v1/users/{u}", not_ours),
                    web.get("/_matrix/app/v1/rooms/{r}", not_ours)])
    return app


def files_of(m):
    """A Discord message's attachments and stickers. A Lottie sticker is a script, not a picture: only its name."""
    kinds = {"png": "image/png", "apng": "image/png", "gif": "image/gif"}
    return ([File(a.filename, a.url, a.size, (a.content_type or "").split(";")[0], a.width, a.height,
                  spoiler=a.is_spoiler()) for a in m.attachments]
            + [File(s.name, s.url if s.format.name in kinds else "", mimetype=kinds.get(s.format.name, ""), sticker=True)
               for s in m.stickers])


def person(u):
    return Person(u.id, u.display_name, u.display_avatar.replace(size=128, static_format="png").url)


def make_client(get_bridge, members=True, presences=False):
    import discord

    intents = discord.Intents.default()
    intents.message_content = True
    intents.members, intents.presences = members, presences
    client = discord.Client(intents=intents)

    @client.event
    async def on_ready():
        bridge = get_bridge()
        await bridge.enter_all()
        every = bridge.links.all()
        seen = [l for l in every if client.get_channel(l.discord_channel_id)]
        print(f"hugmesh-discord-bridge: logged in; {len(seen)}/{len(every)} linked channels visible")

    @client.event
    async def on_message(m):
        await get_bridge().on_discord_message(m.channel.id, m.author.display_name, m.author.bot, m.clean_content,
                                              files_of(m), m.id,
                                              m.reference.message_id if m.reference else None,
                                              None if m.author.bot else person(m.author))

    @client.event
    async def on_raw_message_edit(p):
        m = p.message
        if m.edited_at and not m.author.bot:    # without edited_at it is only a link preview being added
            await get_bridge().on_discord_edit(p.channel_id, p.message_id, m.author.display_name, m.clean_content,
                                               files_of(m))

    @client.event
    async def on_raw_message_delete(p):
        await get_bridge().on_discord_delete(p.channel_id, [p.message_id])

    @client.event
    async def on_raw_bulk_message_delete(p):
        await get_bridge().on_discord_delete(p.channel_id, sorted(p.message_ids))

    def emoji(e):
        return f":{e.name}:" if e.id else e.name

    @client.event
    async def on_raw_reaction_add(p):
        if p.member and not p.member.bot:
            await get_bridge().on_discord_reaction(p.channel_id, p.message_id, emoji(p.emoji), person(p.member), True)

    @client.event
    async def on_raw_reaction_remove(p):
        await get_bridge().on_discord_reaction(p.channel_id, p.message_id, emoji(p.emoji), Person(p.user_id, ""), False)

    @client.event
    async def on_raw_member_remove(p):
        g = client.get_guild(p.guild_id)
        await get_bridge().on_discord_leave({c.id for c in g.channels} if g else set(), p.user.id)

    return client


async def run(s, client=None, members=True, presences=False):
    import aiohttp
    from aiohttp import web

    box = {}
    client = client or (make_client(lambda: box["bridge"], members, presences) if s.discord_token else NoDiscord())
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20)) as http:
        s = await with_own_name(s, http)
        pairs = Pairs(os.path.join(os.path.dirname(s.state_file) or ".", "messages.db") if s.state_file else None)
        bridge = box["bridge"] = Bridge(s, Matrix(http, s), Discord(client), LinkStore(s.links, s.state_file or None), pairs)
        runner = web.AppRunner(web_app(s, bridge, client))
        await runner.setup()
        await web.TCPSite(runner, "0.0.0.0", s.listen_port).start()
        try:
            await client.start(s.discord_token)
        finally:
            await runner.cleanup()


def main():
    try:
        s = config.load()
    except config.ConfigError as e:
        print(f"hugmesh-discord-bridge: {e}", file=sys.stderr)
        return 1
    import discord
    try:
        try:
            asyncio.run(run(s, presences=True))
        except discord.PrivilegedIntentsRequired:
            print("hugmesh-discord-bridge: without Presence Intent, nobody's status or device can be shown")
            try:
                asyncio.run(run(s))
            except discord.PrivilegedIntentsRequired:
                print("hugmesh-discord-bridge: without Server Members Intent, only people who wrote or reacted can be tagged")
                asyncio.run(run(s, members=False))
    except discord.LoginFailure:
        print("hugmesh-discord-bridge: Discord refused BRIDGE_DISCORD_TOKEN", file=sys.stderr)
        return 1
    except discord.PrivilegedIntentsRequired:
        print("hugmesh-discord-bridge: turn on Message Content Intent for the bot in Discord's developer portal",
              file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
