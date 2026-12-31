import asyncio, os, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from hugmesh_discord_bridge import bridge, config

CH, ROOM = 123456789012345678, "!r:example.org"
S = config.load({"BRIDGE_DISCORD_TOKEN": "t", "BRIDGE_MATRIX_HOMESERVER": "http://hs", "BRIDGE_MATRIX_AS_TOKEN": "a",
                 "BRIDGE_MATRIX_HS_TOKEN": "hs-secret", "BRIDGE_MATRIX_BOT_USER": "@bridge:example.org",
                 "BRIDGE_LINKS": f"{CH}={ROOM}"})


class Side:
    """Both sides at once: records what was asked of it and hands out ids."""
    def __init__(self): self.m, self.d, self.did, self.n, self.state = [], [], [], 100, "ok"
    def context(self, c): return ("general", "My Server")
    def _id(self): self.n += 1; return self.n


class M(Side):
    async def send(self, room, c): self.m.append((room, c)); return f"$e{self._id()}"
    async def redact(self, room, e): self.did.append(("redact", room, e)); return "$r"
    async def join(self, room): self.did.append(("join", room)); return self.state
    async def display(self, m): return m
    async def room_name(self, r): return "Lounge"


class D(Side):
    async def send(self, ch, text, reply=None):
        if "explode" in text: raise RuntimeError("discord said no")
        self.d.append((ch, text)); self.did.append(("reply", reply)); return self._id()
    async def edit(self, ch, i, text): self.did.append(("edit", ch, i, text))
    async def delete(self, ch, i): self.did.append(("delete", ch, i))


def make():
    m, d = M(), D()
    b = bridge.Bridge(S, m, d)
    return b, {"m": m.m, "d": d.d, "M": m, "D": d}


def msg(event_id, body, sender="@a:b", **content):
    return {"type": "m.room.message", "event_id": event_id, "room_id": ROOM, "sender": sender,
            "content": {"msgtype": "m.text", "body": body, **content}}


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
        ev = {"type": "m.room.message", "room_id": ROOM, "sender": "@alice:example.org", "content": {"msgtype": "m.text", "body": "hello"}}
        self.assertEqual(run(b.on_matrix_transaction("t1", [ev])), 1)
        self.assertEqual(out["d"], [(CH, "**@alice:example.org** (Matrix · Lounge): hello")])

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

    # --- edits, deletions, replies ---
    def test_discord_edit_delete_and_reply_reach_the_twin(self):
        b, out = make()
        run(b.on_discord_message(CH, "u", False, "one", message_id=1))
        run(b.on_discord_message(CH, "u", False, "two", message_id=2, reply_to=1))
        self.assertEqual(out["m"][1][1]["m.relates_to"], {"m.in_reply_to": {"event_id": "$e101"}})
        self.assertTrue(run(b.on_discord_edit(CH, 1, "u", "ONE")))
        e = out["m"][2][1]
        self.assertEqual(e["m.relates_to"], {"rel_type": "m.replace", "event_id": "$e101"})
        self.assertTrue(e["m.new_content"]["body"].endswith("ONE"))
        self.assertEqual(run(b.on_discord_delete(CH, [1, 777])), 1)
        self.assertEqual(out["M"].did, [("redact", ROOM, "$e101")])
        self.assertFalse(run(b.on_discord_edit(CH, 1, "u", "again")))

    def test_matrix_edit_delete_and_reply_reach_the_twin(self):
        b, out = make()
        run(b.on_matrix_transaction("1", [msg("$1", "one")]))
        run(b.on_matrix_transaction("2", [msg("$2", "> <@a:b> one\n\ntwo", **{"m.relates_to": {"m.in_reply_to": {"event_id": "$1"}}})]))
        self.assertTrue(out["d"][1][1].endswith(": two"))
        self.assertEqual(out["D"].did[1], ("reply", 101))
        edit = msg("$3", "* ONE", **{"m.new_content": {"msgtype": "m.text", "body": "ONE"},
                                     "m.relates_to": {"rel_type": "m.replace", "event_id": "$1"}})
        self.assertEqual(run(b.on_matrix_transaction("3", [edit])), 1)
        self.assertEqual(out["D"].did[2][:3], ("edit", CH, 101))
        gone = {"type": "m.room.redaction", "room_id": ROOM, "sender": "@mod:b", "content": {"redacts": "$1"}}
        self.assertEqual(run(b.on_matrix_transaction("4", [gone])), 1)
        self.assertEqual(out["D"].did[3], ("delete", CH, 101))
        self.assertEqual(len(out["d"]), 2)

    def test_nobody_edits_someone_elses_message(self):
        b, out = make()
        run(b.on_matrix_transaction("1", [msg("$1", "mine")]))
        run(b.on_discord_message(CH, "u", False, "theirs", message_id=5))
        for n, target in enumerate(("$1", "$e101", "$unknown")):
            forged = msg(f"$f{n}", "* x", sender="@evil:b", **{"m.new_content": {"msgtype": "m.text", "body": "x"},
                         "m.relates_to": {"rel_type": "m.replace", "event_id": target}})
            self.assertEqual(run(b.on_matrix_transaction(f"f{n}", [forged])), 0)
        self.assertEqual([x for x in out["D"].did if x[0] == "edit"], [])

    def test_a_matrix_deletion_never_deletes_a_discord_members_message(self):
        b, out = make()
        run(b.on_discord_message(CH, "u", False, "theirs", message_id=5))
        gone = {"type": "m.room.redaction", "room_id": ROOM, "sender": "@mod:b", "redacts": "$e101", "content": {}}
        self.assertEqual(run(b.on_matrix_transaction("1", [gone])), 0)
        self.assertEqual(out["D"].did, [])

    def test_one_failure_does_not_drop_the_rest(self):
        b, out = make()
        self.assertEqual(run(b.on_matrix_transaction("1", [msg("$1", "explode"), msg("$2", "fine")])), 1)

    def test_a_file_is_named_not_dropped(self):
        b, out = make()
        run(b.on_matrix_transaction("1", [msg("$1", "cat.png", msgtype="m.image")]))
        self.assertTrue(out["d"][0][1].endswith("[sent an image: cat.png]"))

    # --- entering rooms ---
    def test_joins_when_invited_to_a_bridged_room_only(self):
        b, out = make()
        inv = lambda room: {"type": "m.room.member", "room_id": room, "sender": "@a:b", "state_key": "@bridge:example.org",
                            "content": {"membership": "invite"}}
        run(b.on_matrix_transaction("1", [inv("!other:x"), inv(ROOM)]))
        self.assertEqual(out["M"].did, [("join", ROOM)])
        self.assertEqual(b.room_state, {ROOM: "ok"})


if __name__ == "__main__":
    unittest.main()
