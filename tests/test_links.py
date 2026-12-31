import asyncio, json, os, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from hugmesh_discord_bridge import admin, bridge, config, links

A, B, C = 111111111111111111, 222222222222222222, 333333333333333333


class Ch:
    def __init__(self, i, n): self.id, self.name, self.type = i, n, "text"


class G:
    def __init__(self, i, n, chs): self.id, self.name, self.channels = i, n, chs


class Req:
    def __init__(self, token=None, body=None, cid=None):
        self.headers = {"Authorization": f"Bearer {token}"} if token else {}
        self._b, self.match_info, self.query = body, {"cid": str(cid)}, {}
    async def json(self): return self._b


class FakeWeb:
    class _R:
        def __init__(self, data, status=200): self.data, self.status = data, status
    @staticmethod
    def json_response(d, status=200): return FakeWeb._R(d, status)
    get = post = put = delete = staticmethod(lambda path, h: (path, h))


class T(unittest.TestCase):
    def test_pinned_cannot_be_removed_and_duplicates_are_refused(self):
        s = links.LinkStore([config.Link(A, "!a:x.org")])
        s.add(B, "!b:x.org")
        with self.assertRaises(links.LinkError): s.add(B, "!c:x.org")          # channel already bridged
        with self.assertRaises(links.LinkError): s.add(C, "!b:x.org")          # room already bridged
        with self.assertRaises(links.LinkError): s.remove(A)                   # pinned
        s.remove(B)
        self.assertIsNone(s.by_channel(B))

    def test_bad_ids_are_refused(self):
        s = links.LinkStore()
        for ch, room in ((5, "!a:x.org"), (A, "not a room"), ("1", "!a:x.org")):
            with self.assertRaises(links.LinkError): s.add(ch, room)

    def test_links_survive_a_restart(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "links.json")
            links.LinkStore(path=p).add(A, "!a:x.org")
            self.assertEqual(links.LinkStore(path=p).by_channel(A).matrix_room_id, "!a:x.org")
            self.assertEqual(oct(os.stat(p).st_mode & 0o777), "0o600")

    def test_relay_follows_a_link_added_while_running(self):
        s = config.load({"BRIDGE_DISCORD_TOKEN": "t", "BRIDGE_MATRIX_HOMESERVER": "http://hs", "BRIDGE_MATRIX_AS_TOKEN": "a",
                         "BRIDGE_MATRIX_HS_TOKEN": "h", "BRIDGE_MATRIX_BOT_USER": "@b:x.org"})
        sent = []
        class M:
            async def send(self, room, ev, *_): sent.append(room); return "$e"
        class D:
            def context(self, c): return ("g", "S")
        b = bridge.Bridge(s, M(), D())
        self.assertFalse(asyncio.run(b.on_discord_message(A, "u", False, "hi")))
        b.links.add(A, "!a:x.org")
        self.assertTrue(asyncio.run(b.on_discord_message(A, "u", False, "hi")))
        self.assertEqual(sent, ["!a:x.org"])

    def test_admin_api_needs_the_token_and_a_visible_channel(self):
        store = links.LinkStore()
        api = admin.AdminApi("t" * 24, store, lambda: [G(1, "Srv", [Ch(A, "general"), Ch(B, "off")])])
        calls = {}
        class W(FakeWeb):
            get = staticmethod(lambda p, h: calls.__setitem__(("GET", p), h) or p)
            post = staticmethod(lambda p, h: calls.__setitem__(("POST", p), h) or p)
            put = staticmethod(lambda p, h: calls.__setitem__(("PUT", p), h) or p)
            delete = staticmethod(lambda p, h: calls.__setitem__(("DELETE", p), h) or p)
        api.routes(W)
        run = lambda c: asyncio.run(c)
        self.assertEqual(run(calls[("GET", "/admin/v1/servers")](Req())).status, 403)
        self.assertEqual(run(calls[("GET", "/admin/v1/servers")](Req("wrong" * 5))).status, 403)
        r = run(calls[("GET", "/admin/v1/servers")](Req("t" * 24)))
        self.assertEqual(r.data["servers"][0]["channels"][0], {"id": str(A), "name": "general"})
        post = calls[("POST", "/admin/v1/links")]
        self.assertEqual(run(post(Req("t" * 24, {"discord_channel_id": str(C), "matrix_room_id": "!r:x.org"}))).status, 422)
        r = run(post(Req("t" * 24, {"discord_channel_id": str(A), "matrix_room_id": "!r:x.org"})))
        self.assertEqual((r.status, r.data["links"][0]["channel"], r.data["links"][0]["server"]), (201, "general", "Srv"))
        self.assertEqual(run(post(Req("t" * 24, {"discord_channel_id": str(A), "matrix_room_id": "!q:x.org"}))).status, 409)
        r = run(calls[("DELETE", "/admin/v1/links/{cid}")](Req("t" * 24, cid=A)))
        self.assertEqual(r.data["links"], [])

    def test_admin_off_without_a_token(self):
        api = admin.AdminApi("", links.LinkStore(), lambda: [])
        self.assertFalse(api.ok(Req("anything")))


if __name__ == "__main__":
    unittest.main()
