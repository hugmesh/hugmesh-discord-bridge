"""One person at a time: look somebody up by their Discord id, and write them one personal message. The caller decides
whether somebody may be written to and keeps count; there is no way here to write to several people at once."""
from .admin import ID
from .manage import Refused, face

MAX_TEXT = 1500


class InviteApi:
    def __init__(self, admin, find, refusals=()):
        """find(id) is a coroutine: the Discord account, or None when there is none. refusals: how Discord says no."""
        self.admin, self.find, self.refusals = admin, find, tuple(refusals)

    async def person(self, uid):
        u = await self.find(int(uid))
        if u is None or u.bot or getattr(u, "system", False):
            raise Refused(404, "there is no person with that Discord id")
        return u

    async def view(self, uid):
        u = await self.person(uid)
        shared = [g.name for g in self.admin.guilds() if g.get_member(u.id)]
        return {"id": str(u.id), "name": u.display_name, "username": u.name, "avatar": face(u), "servers": shared}

    async def write(self, uid, text):
        if not isinstance(text, str) or not text.strip() or len(text) > MAX_TEXT:
            raise Refused(400, f"text must have 1 to {MAX_TEXT} characters")
        u = await self.person(uid)
        if not any(g.get_member(u.id) for g in self.admin.guilds()):
            raise Refused(422, "the bot shares no server with this person, so Discord does not let it write to them")
        await u.send(text.strip())
        return {"sent": True}

    def routes(self, web):
        def handler(act):
            async def run(req):
                if not self.admin.ok(req):
                    return web.json_response({"error": "forbidden"}, status=403)
                uid = req.match_info["uid"]
                if not ID.fullmatch(uid):
                    return web.json_response({"error": "the person must be a Discord id"}, status=400)
                try:
                    return web.json_response(await act(req, uid))
                except Refused as e:
                    return web.json_response({"error": str(e)}, status=e.status)
                except self.refusals as e:
                    if getattr(e, "status", 0) >= 500:     # it may have arrived all the same: not a "no"
                        return web.json_response({"error": "Discord did not answer properly"}, status=502)
                    return web.json_response({"error": "Discord refused it; this person may take no messages from the bot"},
                                             status=422)
            return run

        async def view(req, uid):
            return await self.view(uid)

        async def write(req, uid):
            try:
                body = await req.json()
            except ValueError:
                body = None
            return await self.write(uid, body.get("text") if isinstance(body, dict) else None)

        return [web.get("/admin/v1/users/{uid}", handler(view)), web.post("/admin/v1/users/{uid}/message", handler(write))]
