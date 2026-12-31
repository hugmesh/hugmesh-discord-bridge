import asyncio, os, sys, types, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from hugmesh_discord_bridge import admin, manage
from hugmesh_discord_bridge.links import LinkStore

NS, TOKEN = types.SimpleNamespace, "t" * 24


class No(Exception): pass


class Web:
    @staticmethod
    def json_response(body, status=200): return NS(body=body, status=status)
    get = staticmethod(lambda p, h: (("GET", p), h))
    post = staticmethod(lambda p, h: (("POST", p), h))


class Role:
    def __init__(self, i, name, pos, managed=False, **perms):
        self.id, self.name, self.position, self.managed, self.permissions = i, name, pos, managed, NS(**perms)
    def is_default(self): return self.position == 0
    def __lt__(self, o): return self.position < o.position


class Member:
    def __init__(self, i, name, roles, bot=False):
        self.id, self.name, self.display_name, self.roles, self.bot, self.log = i, name.lower(), name, roles, bot, []
        self.display_avatar = NS(replace=lambda size, static_format: NS(url=f"https://cdn/{i}?{size}"))
    async def add_roles(self, r, reason): self.log.append(("add", r.id, reason))
    async def remove_roles(self, r, reason):
        if r.name == "refused": raise No()
        self.log.append(("remove", r.id, reason))


class Channel:
    type, topic, slowmode_delay = "text", None, 0
    def __init__(self, i, name, may=True): self.id, self.name, self.may = i, name, may
    def permissions_for(self, me): return NS(view_channel=True, manage_channels=self.may)
    async def edit(self, reason, **k): self.reason, self.change = reason, k; self.__dict__.update(k)


class T(unittest.TestCase):
    def setUp(self):
        every, art, mod, bots, top, bad = (Role(1, "@everyone", 0), Role(2, "Artist", 1), Role(3, "Mod", 2, kick_members=True),
                                           Role(4, "Bridge", 5, True), Role(5, "Owner", 9), Role(6, "refused", 3))
        self.nin = Member(8, "Nin", [every, art])
        me = NS(top_role=bots, guild_permissions=NS(manage_roles=True, manage_channels=True))
        self.ch, self.locked = Channel(20, "general"), Channel(21, "rules", False)
        g = self.g = NS(id=1, name="S", me=me, roles=[every, art, mod, bots, top, bad], members=[self.nin, Member(9, "Robot", [every], True)],
                        channels=[self.ch, self.locked])
        g.get_role = lambda i: next((r for r in g.roles if r.id == i), None)
        g.get_member = lambda i: next((m for m in g.members if m.id == i), None)
        a = admin.AdminApi(TOKEN, LinkStore(()), lambda: [g], lambda: 42)
        self.r = dict(manage.ManageApi(a, (No,)).routes(Web))

    def call(self, method, path, body=None, token=TOKEN, **match):
        async def js(): return dict(body) if isinstance(body, dict) else body
        req = NS(headers={"Authorization": f"Bearer {token}"}, match_info=match, json=js)
        r = asyncio.run(self.r[(method, "/admin/v1/servers/{sid}" + path)](req))
        return r.status, r.body

    def role(self, rid, uid="8", **b):
        return self.call("POST", "/members/{uid}/roles/{rid}", {"give": True, "by": "alice", **b}, sid="1", uid=uid, rid=str(rid))

    def test_view(self):
        st, v = self.call("GET", "/manage", sid="1")
        self.assertEqual((st, v["people"]), (200, [{"id": "8", "name": "Nin", "username": "nin", "avatar": "https://cdn/8?256", "roles": ["2"]}]))
        self.assertEqual({r["name"]: (r["assignable"], r["powerful"]) for r in v["roles"]},
                         {"Owner": (False, False), "Bridge": (False, False), "refused": (True, False), "Mod": (True, True), "Artist": (True, False)})
        self.assertIn(f"permissions={admin.INVITE_PERMISSIONS | 268435456 | 16}&guild_id=1", v["grant_url"])

    def test_give_and_take_a_role(self):
        self.assertEqual(self.role(2, give=False), (200, {"id": "8", "roles": []}))
        self.assertEqual(self.nin.log, [("remove", 2, "by alice on the mesh")])

    def test_only_an_administrator_gives_power(self):
        self.assertEqual(self.role(3)[0], 403); self.assertEqual(self.role(3, may_give_power="yes")[0], 403)
        self.assertEqual(self.role(3, give=False)[0], 403); self.assertEqual(self.nin.log, [])
        self.assertEqual(self.role(3, may_give_power=True), (200, {"id": "8", "roles": ["2", "3"]}))

    def test_what_is_refused(self):
        for rid, uid, want in ((1, "8", 422), (4, "8", 422), (5, "8", 422), (99, "8", 404), (2, "77", 404), (2, "9", 404), ("x", "8", 400)):
            self.assertEqual(self.role(rid, uid, may_give_power=True)[0], want, (rid, uid))
        self.assertEqual(self.role(6, give=False)[0], 422)
        self.assertEqual(self.role(2, by=" ")[0], 400); self.assertEqual(self.role(2, give=1)[0], 400)
        self.g.me.guild_permissions.manage_roles = False; self.assertEqual(self.role(2)[0], 422)
        self.assertEqual(self.call("GET", "/manage", token="no", sid="1")[0], 403)
        self.assertEqual(self.call("GET", "/manage", sid="2")[0], 404)

    def test_channel_settings(self):
        go = lambda cid="20", **b: self.call("POST", "/channels/{cid}", {"by": "alice\nx", **b}, sid="1", cid=cid)
        self.assertEqual(go(name=" chat ", topic="Hi", slowmode=5)[0], 200)
        self.assertEqual((self.ch.change, self.ch.reason), ({"name": "chat", "topic": "Hi", "slowmode_delay": 5}, "by alice x on the mesh"))
        go(topic=""); self.assertEqual(self.ch.change, {"topic": ""})
        for bad in ({}, {"name": " "}, {"name": "x" * 101}, {"topic": "x" * 1025}, {"slowmode": -1}, {"slowmode": True}, {"nsfw": True}):
            self.assertEqual(go(**bad)[0], 400, bad)
        self.assertEqual(go("21", topic="x")[0], 422); self.assertEqual(go("22", topic="x")[0], 404)


if __name__ == "__main__":
    unittest.main()
