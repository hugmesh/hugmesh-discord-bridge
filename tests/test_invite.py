import asyncio, os, sys, types, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from hugmesh_discord_bridge import admin, invite
from hugmesh_discord_bridge.links import LinkStore

NS, TOKEN = types.SimpleNamespace, "t" * 24


class No(Exception):
    def __init__(self, status): self.status = status


class Web:
    @staticmethod
    def json_response(body, status=200): return NS(body=body, status=status)
    get = staticmethod(lambda p, h: ("GET", h))
    post = staticmethod(lambda p, h: ("POST", h))


class User:
    system = False
    def __init__(self, i, name, bot=False, says=None):
        self.id, self.name, self.display_name, self.bot, self.says, self.got = i, name.lower(), name, bot, says, []
        self.display_avatar = NS(replace=lambda size, static_format: NS(url=f"https://cdn/{i}.{static_format}?size={size}"))
    async def send(self, text):
        if self.says: raise No(self.says)
        self.got.append(text)


class T(unittest.TestCase):
    def setUp(self):
        self.nin, self.far, self.closed, self.ill = User(8, "Nin"), User(7, "Far"), User(6, "Closed", says=403), User(5, "Ill", says=503)
        every = {u.id: u for u in (self.nin, self.far, self.closed, self.ill, User(9, "Robot", True))}
        g = NS(id=1, name="S", get_member=lambda i: every.get(i) if i != 7 else None)
        async def find(i): return every.get(i)
        self.routes = dict(invite.InviteApi(admin.AdminApi(TOKEN, LinkStore(()), lambda: [g]), find, (No,)).routes(Web))

    def call(self, how, uid, body=None, token=TOKEN):
        async def js():
            if body is None: raise ValueError
            return body
        return asyncio.run(self.routes[how](NS(headers={"Authorization": "Bearer " + token}, match_info={"uid": uid}, json=js)))

    def test_looks_up_one_person_on_a_shared_server_or_not(self):
        self.assertEqual(self.call("GET", "8").body, {"id": "8", "name": "Nin", "username": "nin",
                                                       "avatar": "https://cdn/8.png?size=256", "servers": ["S"]})
        self.assertEqual(self.call("GET", "7").body["servers"], [])
        for nobody in ("9", "404"):
            self.assertEqual(self.call("GET", nobody).status, 404)
        self.assertEqual(self.call("GET", "@nin").status, 400)
        self.assertEqual(self.call("GET", "8", token="x").status, 403)

    def test_writes_to_that_person_only(self):
        self.assertEqual(self.call("POST", "8", {"text": " Come in "}).body, {"sent": True})
        self.assertEqual((self.nin.got, self.far.got), (["Come in"], []))

    def test_says_why_nothing_was_sent(self):
        for uid, body, status in (("7", {"text": "x"}, 422), ("6", {"text": "x"}, 422), ("5", {"text": "x"}, 502),
                                  ("9", {"text": "x"}, 404), ("8", {"text": " "}, 400), ("8", {"text": "x" * 1501}, 400), ("8", None, 400)):
            self.assertEqual(self.call("POST", uid, body).status, status, (uid, body))
        self.assertEqual(self.call("POST", "8", {"text": "x"}, token="x").status, 403)
        self.assertEqual(self.nin.got, [])


if __name__ == "__main__":
    unittest.main()
