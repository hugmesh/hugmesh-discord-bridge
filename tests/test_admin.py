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
                                                 "&scope=bot&permissions=68608")

    def test_no_invite_before_the_bot_has_signed_in(self):
        _, r = api(app_id=None)
        res = call(r, "GET", "/admin/v1/servers", Req())
        self.assertEqual(res.status, 200)
        self.assertIsNone(res.body["invite_url"])

    def test_permissions_are_view_send_and_history_only(self):
        self.assertEqual(admin.INVITE_PERMISSIONS, 1024 | 2048 | 65536)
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


if __name__ == "__main__":
    unittest.main()
