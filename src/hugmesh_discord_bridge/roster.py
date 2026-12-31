"""Who on Discord can read the channel behind a Matrix room, whether or not they ever wrote there. Read-only: nobody
gets a Matrix user, is told or is added to anything by being listed. Status and devices need the bot's Presence Intent;
without it they are left out, because "unknown" must not read as "offline"."""
from .manage import Refused

MAX_PEOPLE = 1000
DEVICES = ("desktop", "mobile", "web")


def _word(status):
    return str(getattr(status, "value", status) or "offline")


def _doing(m):
    """What Discord shows under the name: the person's own words first, else what they play, watch or listen to."""
    found = [(str(getattr(getattr(a, "type", None), "name", "")), str(getattr(a, "name", "") or "")) for a in
             getattr(m, "activities", ()) or ()]
    kind, name = next((f for f in found if f[0] == "custom" and f[1]), next((f for f in found if f[1]), ("", "")))
    return {"kind": kind, "text": name[:128]} if name else None


def person(m, presence, mxid, in_room):
    out = {"id": str(m.id), "name": m.display_name, "username": m.name, "mxid": mxid if in_room else None,
           "in_room": in_room, "joined_at": m.joined_at.isoformat() if getattr(m, "joined_at", None) else None,
           "roles": [{"name": r.name, "color": f"#{r.color.value:06x}" if r.color.value else None}
                     for r in sorted(m.roles, key=lambda r: -r.position) if not r.is_default()]}
    if presence:
        out["status"] = _word(m.status)
        out["devices"] = [d for d in DEVICES if _word(getattr(m, d + "_status", None)) != "offline"]
        out["activity"] = _doing(m)
    return out


class Roster:
    def __init__(self, admin, channel, people, presence):
        """channel(id) finds a Discord channel; presence() says whether the bot may see who is online."""
        self.admin, self.channel, self.people, self.presence = admin, channel, people, presence

    def view(self, room):
        link = next((l for l in self.admin.links.all() if l.matrix_room_id == room), None)
        ch = self.channel(link.discord_channel_id) if link else None
        if ch is None:
            raise Refused(404, "that room is not connected to a Discord channel")
        presence = bool(self.presence())
        found = sorted((m for m in getattr(ch, "members", ()) if not m.bot), key=lambda m: m.display_name.casefold())
        inside = set(self.people.pairs.people_in(room))
        return {"channel": ch.name, "server": ch.guild.name, "presence": presence, "more_people": len(found) > MAX_PEOPLE,
                "people": [person(m, presence, self.people.mxid(m.id), m.id in inside) for m in found[:MAX_PEOPLE]]}

    def routes(self, web):
        async def people(req):
            if not self.admin.ok(req):
                return web.json_response({"error": "forbidden"}, status=403)
            try:
                return web.json_response(self.view(req.query.get("room", "")))
            except Refused as e:
                return web.json_response({"error": str(e)}, status=e.status)
        return [web.get("/admin/v1/people", people)]
