"""What moderators can change on a Discord server from the mesh: who has which role, and a channel's name, topic and
slow mode. The server's owner allows it by giving the bot Manage Roles and Manage Channels; Discord itself keeps the bot
below its own highest role. Every change is in the server's audit log with the name of the person who made it."""
from .admin import ID, TEXT, _sees, invite_url

# A role with any of these gives power over others. Only an administrator of the mesh hands those out.
POWER = ("administrator", "manage_guild", "manage_roles", "manage_channels", "manage_webhooks", "manage_messages",
         "manage_threads", "manage_nicknames", "manage_expressions", "manage_events", "kick_members", "ban_members",
         "moderate_members", "mute_members", "deafen_members", "move_members", "mention_everyone", "view_audit_log")
MANAGE = (1 << 28) | (1 << 4)       # Manage Roles, Manage Channels
MAX_PEOPLE = 1000
SLOWEST = 21600


class Refused(Exception):
    def __init__(self, status, why):
        super().__init__(why)
        self.status = status


def face(u):
    return u.display_avatar.replace(size=256, static_format="png").url


def powerful(role):
    return any(getattr(role.permissions, p, False) for p in POWER)


def assignable(guild, role):
    return not role.managed and not role.is_default() and role < guild.me.top_role


class ManageApi:
    def __init__(self, admin, refusals=()):
        """refusals: the exceptions with which Discord says no (discord.Forbidden, discord.HTTPException)."""
        self.admin, self.refusals = admin, tuple(refusals)

    def server(self, sid):
        g = next((g for g in self.admin.guilds() if str(g.id) == sid), None)
        if g is None:
            raise Refused(404, "the bot is not in that server")
        return g

    def view(self, g):
        mine, base = g.me.guild_permissions, invite_url(self.admin.application_id())
        roles = sorted((r for r in g.roles if not r.is_default()), key=lambda r: -r.position)
        people = sorted((m for m in g.members if not m.bot), key=lambda m: m.display_name.casefold())
        return {"can_roles": mine.manage_roles, "can_channels": mine.manage_channels,
                "grant_url": self.grant(base, g) if base else None, "more_people": len(people) > MAX_PEOPLE,
                "roles": [{"id": str(r.id), "name": r.name, "assignable": assignable(g, r), "powerful": powerful(r)}
                          for r in roles],
                "people": [{"id": str(m.id), "name": m.display_name, "username": m.name, "avatar": face(m),
                            "roles": [str(r.id) for r in m.roles if not r.is_default()]} for m in people[:MAX_PEOPLE]],
                "channels": [{"id": str(c.id), "name": c.name, "topic": c.topic or "", "slowmode": c.slowmode_delay,
                              "editable": c.permissions_for(g.me).manage_channels}
                             for c in g.channels if str(c.type).split(".")[-1] in TEXT and _sees(g, c)]}

    @staticmethod
    def grant(base, g):
        head, _, now = base.rpartition("=")
        return f"{head}={int(now) | MANAGE}&guild_id={g.id}&disable_guild_select=true"

    async def role(self, sid, uid, rid, give, by, may_give_power):
        g = self.server(sid)
        role = g.get_role(int(rid))
        member = g.get_member(int(uid))
        if role is None or member is None or member.bot:
            raise Refused(404, "that person or role is not on the server")
        if not g.me.guild_permissions.manage_roles or not assignable(g, role):
            raise Refused(422, "the bot may not change that role")
        if powerful(role) and not may_give_power:
            raise Refused(403, "only an administrator can change a role that has power over others")
        await (member.add_roles if give else member.remove_roles)(role, reason=f"by {by} on the mesh")
        return {"id": uid, "roles": sorted({str(r.id) for r in member.roles if not r.is_default() and r.id != role.id}
                                           | ({rid} if give else set()))}

    async def channel(self, sid, cid, body, by):
        g = self.server(sid)
        c = next((c for c in g.channels if str(c.id) == cid and str(c.type).split(".")[-1] in TEXT and _sees(g, c)), None)
        if c is None:
            raise Refused(404, "the bot does not see that channel")
        name, topic, slow = body.get("name"), body.get("topic"), body.get("slowmode")
        if set(body) - {"name", "topic", "slowmode"} or not body \
                or name is not None and not (isinstance(name, str) and 0 < len(name.strip()) <= 100) \
                or topic is not None and not (isinstance(topic, str) and len(topic) <= 1024) \
                or slow is not None and not (type(slow) is int and 0 <= slow <= SLOWEST):
            raise Refused(400, "a name has 1 to 100 characters, a topic up to 1024, and slow mode is 0 to 21600 seconds")
        if not c.permissions_for(g.me).manage_channels:
            raise Refused(422, "the bot may not change that channel")
        change = {k: v for k, v in (("name", name and name.strip()), ("topic", topic), ("slowmode_delay", slow)) if v is not None}
        c = await c.edit(**change, reason=f"by {by} on the mesh") or c
        return {"id": cid, "name": c.name, "topic": c.topic or "", "slowmode": c.slowmode_delay, "editable": True}

    def routes(self, web):
        def handler(act):
            async def run(req):
                if not self.admin.ok(req):
                    return web.json_response({"error": "forbidden"}, status=403)
                m = req.match_info
                if not all(ID.fullmatch(m[k]) for k in ("sid", "uid", "rid", "cid") if k in m):
                    return web.json_response({"error": "ids must be Discord ids"}, status=400)
                try:
                    return web.json_response(await act(req, m))
                except Refused as e:
                    return web.json_response({"error": str(e)}, status=e.status)
                except self.refusals:
                    return web.json_response({"error": "Discord refused the change"}, status=422)
            return run

        async def body(req):
            try:
                b = await req.json()
            except ValueError:
                b = None
            by = b.pop("by", None) if isinstance(b, dict) else None
            if not isinstance(by, str) or not by.strip():
                raise Refused(400, "the change must name who makes it")
            return b, " ".join(by.split())[:80]

        async def people(req, m):
            return self.view(self.server(m["sid"]))

        async def role(req, m):
            b, by = await body(req)
            if type(b.get("give")) is not bool:
                raise Refused(400, "give must be true or false")
            return await self.role(m["sid"], m["uid"], m["rid"], b["give"], by, b.get("may_give_power") is True)

        async def channel(req, m):
            b, by = await body(req)
            return await self.channel(m["sid"], m["cid"], b, by)

        return [web.get("/admin/v1/servers/{sid}/manage", handler(people)),
                web.post("/admin/v1/servers/{sid}/members/{uid}/roles/{rid}", handler(role)),
                web.post("/admin/v1/servers/{sid}/channels/{cid}", handler(channel))]
