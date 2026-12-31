import time
import asyncio, os, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from hugmesh_discord_bridge import admin
from hugmesh_discord_bridge.config import Link
from hugmesh_discord_bridge.links import LinkStore

TOKEN = "t" * 32
CH, ROOM = 123456789012345678, "!r:example.org"


class Resp:
    def __init__(self, body, status):
        self.body, self.status = body, status


class Web:
    """Just enough of aiohttp.web for the handlers: routes are (method, path, handler)."""
    @staticmethod
    def json_response(body, status=200):
        return Resp(body, status)

    @staticmethod
    def get(path, h): return ("GET", path, h)

    @staticmethod
    def post(path, h): return ("POST", path, h)

    @staticmethod
    def put(path, h): return ("PUT", path, h)

    @staticmethod
    def delete(path, h): return ("DELETE", path, h)


class Req:
    def __init__(self, token=TOKEN, body=None, match=None):
        self.headers = {"Authorization": f"Bearer {token}"} if token else {}
        self._body, self.match_info = body, match or {}

    async def json(self):
        return self._body


class Chan:
    def __init__(self, i, name, t="text"):
        self.id, self.name, self.type = i, name, t


class Guild:
    def __init__(self, i, name, channels):
        self.id, self.name, self.channels = i, name, channels


def api(app_id=None, pinned=()):
    g = Guild(1, "My Server", [Chan(CH, "general"), Chan(5, "voice", "voice")])
    a = admin.AdminApi(TOKEN, LinkStore(pinned), lambda: [g], lambda: app_id)
    return a, {(m, p): h for m, p, h in a.routes(Web)}


def call(routes, method, path, req):
    return asyncio.run(routes[(method, path)](req))


class InviteTest(unittest.TestCase):
    def test_invite_link_asks_only_for_what_the_bot_needs(self):
        _, r = api(app_id=987654321098765432)
        res = call(r, "GET", "/admin/v1/servers", Req())
        self.assertEqual(res.status, 200)
        self.assertEqual(res.body["invite_url"], "https://discord.com/oauth2/authorize?client_id=987654321098765432"
                                                 "&scope=bot&permissions=101376")

    def test_no_invite_before_the_bot_has_signed_in(self):
        _, r = api(app_id=None)
        res = call(r, "GET", "/admin/v1/servers", Req())
        self.assertEqual(res.status, 200)
        self.assertIsNone(res.body["invite_url"])

    def test_permissions_are_view_send_files_and_history_only(self):
        self.assertEqual(admin.INVITE_PERMISSIONS, 1024 | 2048 | 32768 | 65536)
        self.assertIsNone(admin.invite_url(0))


class AuthTest(unittest.TestCase):
    def test_every_call_needs_the_token(self):
        _, r = api(app_id=1)
        for (m, p) in r:
            with self.subTest(route=p, method=m):
                self.assertEqual(call(r, m, p, Req(token="wrong" * 6, match={"cid": str(CH)})).status, 403)
                self.assertEqual(call(r, m, p, Req(token=None, match={"cid": str(CH)})).status, 403)

    def test_no_admin_token_means_closed(self):
        a = admin.AdminApi("", LinkStore(), lambda: [], lambda: 1)
        r = {(m, p): h for m, p, h in a.routes(Web)}
        self.assertEqual(call(r, "GET", "/admin/v1/servers", Req(token="")).status, 403)


class LinksTest(unittest.TestCase):
    def test_servers_list_text_channels_only(self):
        _, r = api()
        res = call(r, "GET", "/admin/v1/servers", Req())
        self.assertEqual(res.body["servers"], [{"id": "1", "name": "My Server",
                                                "channels": [{"id": str(CH), "name": "general"}]}])

    def test_a_channel_moves_to_another_room_and_a_refusal_keeps_the_old_one(self):
        a, r = api()
        put = lambda room, cid=CH: call(r, "PUT", "/admin/v1/links/{cid}",
                                        Req(match={"cid": str(cid)}, body={"matrix_room_id": room}))
        self.assertEqual(put(ROOM).body["links"][0]["matrix_room_id"], ROOM)
        self.assertEqual(put("!new:example.org").status, 200)
        self.assertEqual([l.matrix_room_id for l in a.links.all()], ["!new:example.org"])
        self.assertEqual(put("!new:example.org").status, 200)
        self.assertEqual(put("#alias:example.org").status, 400)
        a.links._added[99] = Link(99, "!taken:example.org")
        self.assertEqual(put("!taken:example.org").status, 409)
        self.assertEqual(a.links.by_channel(CH).matrix_room_id, "!new:example.org")
        self.assertEqual(put("!x:example.org", 77).status, 422)

    def test_a_channel_the_bot_may_not_see_is_not_offered(self):
        a, r = api()
        g = a.guilds()[0]
        g.me = object()
        class Hidden(Chan):
            def permissions_for(self, me): return type("P", (), {"view_channel": self.name != "___hidden___"})
        g.channels = [Hidden(CH, "general"), Hidden(CH + 1, "___hidden___")]
        a.guilds = lambda: [g]
        self.assertEqual([c["name"] for c in call(r, "GET", "/admin/v1/servers", Req()).body["servers"][0]["channels"]], ["general"])
        self.assertEqual(call(r, "PUT", "/admin/v1/links/{cid}",
                              Req(match={"cid": str(CH + 1)}, body={"matrix_room_id": ROOM})).status, 422)

    def test_a_pinned_bridge_cannot_be_moved(self):
        a, r = api(pinned=(Link(CH, ROOM),))
        res = call(r, "PUT", "/admin/v1/links/{cid}", Req(match={"cid": str(CH)}, body={"matrix_room_id": "!x:example.org"}))
        self.assertEqual(res.status, 400)
        self.assertEqual(a.links.by_channel(CH).matrix_room_id, ROOM)

    def test_rooms_or_a_plain_failure(self):
        a, r = api()
        async def some(): return [{"id": ROOM, "name": "General", "alias": None, "joined": False}]
        async def none(): return None
        a.rooms = some
        self.assertEqual(call(r, "GET", "/admin/v1/rooms", Req()).body["rooms"][0]["name"], "General")
        a.rooms = none
        self.assertEqual(call(r, "GET", "/admin/v1/rooms", Req()).status, 502)

    def test_add_then_remove(self):
        _, r = api()
        res = call(r, "POST", "/admin/v1/links", Req(body={"discord_channel_id": str(CH), "matrix_room_id": ROOM}))
        self.assertEqual(res.status, 201)
        self.assertEqual(res.body["links"][0]["channel"], "general")
        self.assertEqual(call(r, "POST", "/admin/v1/links",
                              Req(body={"discord_channel_id": str(CH), "matrix_room_id": "!o:example.org"})).status, 409)
        res = call(r, "DELETE", "/admin/v1/links/{cid}", Req(match={"cid": str(CH)}))
        self.assertEqual((res.status, res.body["links"]), (200, []))

    def test_a_channel_the_bot_cannot_see_is_refused(self):
        _, r = api()
        res = call(r, "POST", "/admin/v1/links", Req(body={"discord_channel_id": "42", "matrix_room_id": ROOM}))
        self.assertEqual(res.status, 422)

    def test_pinned_link_cannot_be_removed(self):
        _, r = api(pinned=[Link(CH, ROOM)])
        res = call(r, "DELETE", "/admin/v1/links/{cid}", Req(match={"cid": str(CH)}))
        self.assertEqual(res.status, 400)
        self.assertTrue(call(r, "GET", "/admin/v1/links", Req()).body["links"][0]["pinned"])


class ServerMembers(unittest.TestCase):
    MEMBER, SAY = ("GET", "/admin/v1/servers/{sid}/members/{uid}"), ("POST", "/admin/v1/messages")

    def setUp(self):
        self.said = []

        async def is_member(guild, uid):
            if uid == 502:
                raise RuntimeError("discord is down")
            return uid == 7

        async def say(cid, text):
            self.said.append((cid, text))
            return None if text == "refused" else 1
        g = Guild(1, "My Server", [Chan(CH, "general")])
        a = self.api = admin.AdminApi(TOKEN, LinkStore(()), lambda: [g], is_member=is_member, say=say)
        self.r = {(m, p): h for m, p, h in a.routes(Web)}

    def member(self, sid, uid, token=TOKEN):
        r = call(self.r, *self.MEMBER, Req(token, match={"sid": sid, "uid": uid}))
        return r.status, r.body.get("member")

    def test_says_who_is_a_member(self):
        self.assertEqual(self.member("1", "7"), (200, True))
        self.assertEqual(self.member("1", "8"), (200, False))

    def test_never_says_yes_when_it_does_not_know(self):
        self.assertEqual(self.member("2", "7"), (404, None))
        self.assertEqual(self.member("1", "502"), (502, None))
        self.assertEqual(self.member("1", "7x"), (400, None))
        self.assertEqual(self.member("1", "7", token="wrong"), (403, None))

    def post(self, body, token=TOKEN):
        return call(self.r, *self.SAY, Req(token, body)).status

    def test_posts_only_where_the_bot_is(self):
        self.assertEqual(self.post({"discord_channel_id": "5", "text": "x"}), 422)
        self.assertEqual(self.post({"discord_channel_id": str(CH), "text": "refused"}), 422)
        self.said.clear()
        self.assertEqual(self.post({"discord_channel_id": str(CH), "text": " Join us "}), 201)
        self.assertEqual(self.post({"discord_channel_id": str(CH), "text": "Join us!"}), 429)   # once a day at most
        self.assertEqual(self.said, [(CH, "Join us")])
        self.api.pairs.announce(CH, time.time() - 25 * 3600)
        self.assertEqual(self.post({"discord_channel_id": str(CH), "text": "Join us!"}), 201)
        for bad in ({"discord_channel_id": "x", "text": "x"}, {"discord_channel_id": str(CH), "text": " "},
                    {"discord_channel_id": str(CH), "text": "x" * 2001}, {"discord_channel_id": str(CH)}, []):
            self.assertEqual(self.post(bad), 400, bad)
        self.assertEqual(self.post({"discord_channel_id": str(CH), "text": "x"}, token=None), 403)


if __name__ == "__main__":
    unittest.main()
