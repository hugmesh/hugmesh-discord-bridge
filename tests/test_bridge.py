import asyncio, os, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from hugmesh_discord_bridge import bridge, config

CH, ROOM = 123456789012345678, "!r:example.org"
S = config.load({"BRIDGE_DISCORD_TOKEN": "t", "BRIDGE_MATRIX_HOMESERVER": "http://hs", "BRIDGE_MATRIX_AS_TOKEN": "a",
                 "BRIDGE_MATRIX_HS_TOKEN": "hs-secret", "BRIDGE_MATRIX_BOT_USER": "@bridge:example.org",
                 "BRIDGE_LINKS": f"{CH}={ROOM}"})


class Names:
    def discord_context(self, c): return ("general", "My Server")
    def matrix_display(self, m): return m
    def matrix_room(self, r): return "Lounge"


def make():
    out = {"m": [], "d": []}
    async def sm(room, ev): out["m"].append((room, ev))
    async def sd(ch, text): out["d"].append((ch, text))
    return bridge.Bridge(S, sm, sd, Names()), out


def run(c): return asyncio.run(c)


class T(unittest.TestCase):
    def test_discord_to_matrix(self):
        b, out = make()
        self.assertTrue(run(b.on_discord_message(CH, "usiia", False, "hi")))
        self.assertEqual(out["m"][0][0], ROOM)
        self.assertIn("[Discord · #general on My Server] usiia: hi", out["m"][0][1]["body"])

    def test_unlinked_channel_and_bots_not_relayed(self):
        b, out = make()
        self.assertFalse(run(b.on_discord_message(999, "x", False, "hi")))
        self.assertFalse(run(b.on_discord_message(CH, "bot", True, "hi")))
        self.assertEqual(out["m"], [])

    def test_matrix_to_discord(self):
        b, out = make()
        ev = {"type": "m.room.message", "room_id": ROOM, "sender": "@magus:example.org", "content": {"msgtype": "m.text", "body": "hello"}}
        self.assertEqual(run(b.on_matrix_transaction("t1", [ev])), 1)
        self.assertEqual(out["d"], [(CH, "**@magus:example.org** (Matrix · Lounge): hello")])

    def test_no_echo_of_our_own_messages_and_other_rooms(self):
        b, out = make()
        mine = {"type": "m.room.message", "room_id": ROOM, "sender": "@bridge:example.org", "content": {"msgtype": "m.text", "body": "x"}}
        other = {"type": "m.room.message", "room_id": "!other:example.org", "sender": "@a:b", "content": {"msgtype": "m.text", "body": "x"}}
        self.assertEqual(run(b.on_matrix_transaction("t2", [mine, other])), 0)

    def test_replayed_transaction_is_not_replayed(self):
        b, out = make()
        ev = {"type": "m.room.message", "room_id": ROOM, "sender": "@a:b", "content": {"msgtype": "m.text", "body": "x"}}
        run(b.on_matrix_transaction("t3", [ev])); run(b.on_matrix_transaction("t3", [ev]))
        self.assertEqual(len(out["d"]), 1)

    def test_token_check(self):
        b, _ = make()
        self.assertTrue(b.authorised("hs-secret"))
        self.assertFalse(b.authorised("")); self.assertFalse(b.authorised(None)); self.assertFalse(b.authorised("nope"))

    def test_attachments_are_listed(self):
        b, out = make()
        run(b.on_discord_message(CH, "u", False, "", ["https://cdn.example/a.png"]))
        self.assertIn("https://cdn.example/a.png", out["m"][0][1]["body"])


if __name__ == "__main__":
    unittest.main()
