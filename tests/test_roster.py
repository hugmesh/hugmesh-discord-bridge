import asyncio, datetime, os, sys, types, unittest
from unittest import mock
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from hugmesh_discord_bridge import __main__ as main, admin, roster
from hugmesh_discord_bridge.links import LinkStore, Link
from hugmesh_discord_bridge.pairs import Pairs
from hugmesh_discord_bridge.people import People

NS, TOKEN, ROOM = types.SimpleNamespace, "t" * 24, "!a:hs"


class Web:
    json_response = staticmethod(lambda body, status=200: NS(body=body, status=status))
    get = staticmethod(lambda p, h: (p, h))


def role(name, pos, color=0):
    return NS(name=name, position=pos, color=NS(value=color), is_default=lambda: pos == 0)


def member(i, name, bot=False, **k):
    base = dict(status="offline", desktop_status="offline", mobile_status="offline", web_status="offline", activities=())
    return NS(id=i, name=name.lower(), display_name=name, bot=bot, roles=[role("@everyone", 0), role("Artist", 2, 0xFF0000), role("Plain", 3)],
              joined_at=datetime.datetime(2026, 1, 2, tzinfo=datetime.timezone.utc), **{**base, **k})


class T(unittest.TestCase):
    def setUp(self):
        self.pairs, self.on = Pairs(), True
        self.pairs.set_room(8, ROOM)
        ch = NS(name="art", guild=NS(name="S"), members=[
            member(9, "Quiet"), member(7, "Robot", True),
            member(8, "Nin", status="dnd", mobile_status="dnd", web_status="idle", activities=[
                NS(type=NS(name="playing"), name="Chess"), NS(type=NS(name="custom"), name="drawing")])])
        a = admin.AdminApi(TOKEN, LinkStore((Link(20, ROOM),)), lambda: [], lambda: 42)
        self.r = roster.Roster(a, {20: ch}.get, People(None, "@bot:hs", self.pairs), lambda: self.on)

    def ask(self, room=ROOM, token=TOKEN):
        r = asyncio.run(self.r.routes(Web)[0][1](NS(headers={"Authorization": "Bearer " + token}, query={"room": room})))
        return r.status, r.body

    def test_lists_people_who_never_wrote_and_makes_nobody_a_member(self):
        status, b = self.ask()
        self.assertEqual((status, [p["name"] for p in b["people"]]), (200, ["Nin", "Quiet"]))
        nin, quiet = b["people"]
        self.assertEqual((nin["in_room"], nin["mxid"], quiet["in_room"], quiet["mxid"]), (True, "@discord_8:hs", False, None))
        self.assertEqual(self.pairs.people_in(ROOM), [8])

    def test_status_devices_and_roles(self):
        nin = self.ask()[1]["people"][0]
        self.assertEqual((nin["status"], nin["devices"], nin["activity"]), ("dnd", ["mobile", "web"], {"kind": "custom", "text": "drawing"}))
        self.assertEqual(nin["roles"], [{"name": "Plain", "color": None}, {"name": "Artist", "color": "#ff0000"}])

    def test_without_the_intent_nothing_is_said_about_status(self):
        self.on = False
        b = self.ask()[1]
        self.assertFalse(b["presence"])
        self.assertFalse({"status", "devices", "activity"} & set(b["people"][0]))

    def test_refuses_strangers_and_other_rooms(self):
        self.assertEqual(self.ask(token="x")[0], 403)
        self.assertEqual(self.ask("!other:hs")[0], 404)

    def test_starts_with_what_discord_allows(self):
        class No(Exception): pass
        class Bad(Exception): pass
        fake, tried = NS(PrivilegedIntentsRequired=No, LoginFailure=Bad), []
        async def run(s, members=True, presences=False):
            tried.append((members, presences))
            if len(tried) < 3: raise No()
        with mock.patch.dict(sys.modules, discord=fake), mock.patch.object(main, "run", run), mock.patch.object(main.config, "load", lambda: NS()):
            self.assertEqual(main.main(), 0)
        self.assertEqual(tried, [(True, True), (True, False), (False, False)])


if __name__ == "__main__":
    unittest.main()
