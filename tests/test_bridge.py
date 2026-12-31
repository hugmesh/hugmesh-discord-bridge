import asyncio, os, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from hugmesh_discord_bridge import bridge, config, files
from hugmesh_discord_bridge.files import File
from hugmesh_discord_bridge.people import Person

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
    refuse = banned = False
    async def call(self, method, path, body=None, as_user=None):
        self.did.append(("call", method, path, as_user))
        return (400, {"errcode": "M_EXCLUSIVE"}) if self.refuse else (200, {})
    async def bring(self, room, user): self.did.append(("bring", user)); return "banned" if self.banned else "ok"
    async def leave(self, room, user): self.did.append(("left", room, user))
    async def send(self, room, c, kind="m.room.message", as_user=None):
        self.m.append((room, c)); self.by = getattr(self, "by", []) + [as_user]; kind == "m.sticker" and self.did.append(("type", kind)); return f"$e{self._id()}"
    async def copy_in(self, f): return None if "broken" in f.name else f"mxc://example.org/{f.name.split('.')[0]}"
    async def fetch(self, mxc): return b"bytes" if mxc and "gone" not in mxc else None
    async def redact(self, room, e, as_user=None): self.last = as_user; self.did.append(("redact", room, e)); return "$r"
    async def join(self, room): self.did.append(("join", room)); return self.state
    async def display(self, m): return m
    async def room_name(self, r): return "Lounge"


class D(Side):
    tagged, known = (), {"👍", ":party:"}
    def members(self, ch): return [(7, "usiia", "Usi Diamond"), (8, "nin", "Nin"), (9, "ninja", "Ninja")]
    async def react(self, ch, i, e): self.did.append(("react", i, e)); return e in self.known
    async def unreact(self, ch, i, e): self.did.append(("unreact", i, e))
    async def send(self, ch, text, reply=None, file=None, tag=()):
        self.tagged = list(tag)
        if "explode" in text: raise RuntimeError("discord said no")
        self.d.append((ch, text)); self.did.append(("reply", reply)); file and self.did.append(("file", file)); return self._id()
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

    CAT = File("cat.png", "https://cdn.example/cat.png", 5, "image/png", 30, 20)

    def test_files_are_copied_after_the_words(self):
        b, out = make()
        doc = File("a.pdf", "https://cdn.example/a.pdf", 9, "application/pdf")
        self.assertTrue(run(b.on_discord_message(CH, "u", False, "look", [self.CAT, doc], 7)))
        words, cat, pdf = [c for _, c in out["m"]]
        self.assertTrue(words["body"].endswith("u: look"))
        self.assertEqual((cat["msgtype"], cat["url"], cat["info"]),
                         ("m.image", "mxc://example.org/cat", {"mimetype": "image/png", "size": 5, "w": 30, "h": 20}))
        self.assertEqual((pdf["msgtype"], pdf["filename"]), ("m.file", "a.pdf"))

    def test_a_file_without_words_still_says_who_sent_it(self):
        b, out = make()
        run(b.on_discord_message(CH, "u", False, "", [self.CAT]))
        self.assertTrue(out["m"][0][1]["body"].endswith("u: [sent an image: cat.png]"))
        self.assertFalse(run(b.on_discord_message(CH, "u", False, "  ", [])))

    def test_a_file_that_cannot_be_copied_stays_a_link(self):
        b, out = make()
        run(b.on_discord_message(CH, "u", False, "", [File("broken.png", "https://cdn.example/a.png", 5, "image/png")]))
        self.assertEqual(len(out["m"]), 1)
        self.assertIn("https://cdn.example/a.png", out["m"][0][1]["body"])

    def test_discord_stickers(self):
        b, out = make()
        run(b.on_discord_message(CH, "u", False, "", [File("Wave", "https://cdn.example/1.png", mimetype="image/png", sticker=True)]))
        self.assertIn(("type", "m.sticker"), out["M"].did)
        self.assertEqual(out["m"][1][1]["url"], "mxc://example.org/Wave")
        run(b.on_discord_message(CH, "u", False, "", [File("Lottie", sticker=True)]))
        self.assertEqual(len(out["m"]), 3)
        self.assertTrue(out["m"][2][1]["body"].endswith("[sent a sticker: Lottie]"))

    def test_a_spoiler_is_not_shown_and_svg_is_a_file(self):
        self.assertEqual(files.kind(File("x.png", "u", 1, "image/png", spoiler=True)), "m.file")
        self.assertEqual(files.kind(File("x.svg", "u", 1, "image/svg+xml")), "m.file")

    def test_deleting_takes_the_files_too_and_an_edit_keeps_them(self):
        b, out = make()
        run(b.on_discord_message(CH, "u", False, "look", [self.CAT], 7))
        self.assertTrue(run(b.on_discord_edit(CH, 7, "u", "look!", [self.CAT])))
        self.assertNotIn("https://", out["m"][-1][1]["body"])
        self.assertEqual(run(b.on_discord_delete(CH, [7])), 1)
        self.assertEqual([e for k, *e in out["M"].did if k == "redact"], [[ROOM, "$e102"], [ROOM, "$e101"]])

    def test_a_reply_to_a_copied_picture_is_a_reply_on_discord(self):
        b, out = make()
        run(b.on_discord_message(CH, "u", False, "", [self.CAT], 7))
        run(b.on_matrix_transaction("t", [msg("$x", "nice", **{"m.relates_to": {"m.in_reply_to": {"event_id": "$e102"}}})]))
        self.assertIn(("reply", 7), out["D"].did)

    def test_matrix_files_and_stickers_reach_discord(self):
        b, out = make()
        run(b.on_matrix_transaction("t", [msg("$1", "cat.png", msgtype="m.image", url="mxc://example.org/cat")]))
        self.assertIn(("file", ("cat.png", b"bytes")), out["D"].did)
        self.assertTrue(out["d"][-1][1].endswith("(Matrix · Lounge): "))
        run(b.on_matrix_transaction("t2", [msg("$2", "my cat", msgtype="m.image", filename="cat.png", url="mxc://example.org/cat")]))
        self.assertTrue(out["d"][-1][1].endswith(": my cat"))
        run(b.on_matrix_transaction("t3", [{"type": "m.sticker", "event_id": "$3", "room_id": ROOM, "sender": "@a:b",
            "content": {"body": "Party", "url": "mxc://example.org/p", "info": {"mimetype": "image/webp"}}}]))
        self.assertIn(("file", ("Party.webp", b"bytes")), out["D"].did)

    def test_a_drawing_goes_out_as_its_picture(self):
        info = {"mimetype": "image/svg+xml", "thumbnail_url": "mxc://example.org/png"}
        self.assertEqual(files.address({"url": "mxc://example.org/svg", "info": info}), "mxc://example.org/png")
        self.assertEqual(files.from_matrix("m.sticker", {"body": "Party", "info": info})[1], "Party.png")
        self.assertEqual(files.from_matrix("m.room.message", {"msgtype": "m.image", "body": "a.svg", "info": info})[1], "a.png")
        self.assertEqual(files.address({"url": "mxc://example.org/a", "info": {**info, "mimetype": "image/png"}}), "mxc://example.org/a")
        self.assertEqual(files.address({"url": "mxc://example.org/a", "info": 3}), "mxc://example.org/a")
        self.assertEqual(files.from_matrix("m.room.message", {"msgtype": "m.file", "body": "a.svg", "info": {"mimetype": "image/svg+xml"}})[1], "a.svg")

    def test_a_matrix_file_that_cannot_be_copied_is_named(self):
        b, out = make()
        run(b.on_matrix_transaction("t", [msg("$1", "cat.png", msgtype="m.image", url="mxc://example.org/gone")]))
        self.assertTrue(out["d"][-1][1].endswith("[sent an image: cat.png]"))

    def test_file_names_and_addresses_are_checked(self):
        self.assertEqual(files.from_matrix("m.room.message", {"msgtype": "m.file", "body": "../a\n/b"})[1], ".. a b")
        for bad in (None, 3, "https://x/y", "mxc://h/../x", "mxc://h/a?b=c", "mxc://h"): self.assertIsNone(files.mxc_parts(bad))

    def test_server_emoji_are_named(self):
        b, out = make()
        run(b.on_discord_message(CH, "u", False, "hi <:party_cat:123456> <a:wow:1>"))
        self.assertTrue(out["m"][0][1]["body"].endswith("hi :party_cat: :wow:"))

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


NIN = Person(8, "Nin", "https://cdn.example/nin.png")


class PeopleTest(unittest.TestCase):
    def says(self, b, text, mid, who=NIN, **k):
        return run(b.on_discord_message(CH, who.name, False, text, message_id=mid, author=who, **k))

    def test_someone_who_writes_is_themselves_in_the_room(self):
        b, out = make()
        self.assertEqual(out["M"].did, [])                                   # nobody is added before they write
        self.assertTrue(self.says(b, "hi", 1)); self.assertTrue(self.says(b, "again", 2))
        self.assertEqual(out["m"][0][1], {"msgtype": "m.text", "body": "hi"})
        self.assertEqual(out["M"].by, ["@discord_8:example.org"] * 2)
        self.assertEqual(len([d for d in out["M"].did if d[0] == "bring"]), 1)
        self.assertEqual(out["d"], [])                                       # and Discord hears nothing of it

    def test_an_old_registration_keeps_the_bot_speaking(self):
        b, out = make(); out["M"].refuse = True
        self.assertTrue(self.says(b, "hi", 1))
        self.assertIn("Nin: hi", out["m"][0][1]["body"]); self.assertEqual(out["M"].by, [None])

    def test_a_ban_on_matrix_counts(self):
        b, out = make(); out["M"].banned = True
        self.assertFalse(self.says(b, "hi", 1)); self.assertEqual(out["m"], [])

    def test_edits_and_deletions_are_their_own(self):
        b, out = make(); self.says(b, "hi", 1)
        self.assertTrue(run(b.on_discord_edit(CH, 1, "Nin", "hello")))
        self.assertEqual((out["m"][-1][1]["body"], out["M"].by[-1]), ("* hello", "@discord_8:example.org"))
        self.assertEqual(run(b.on_discord_delete(CH, [1])), 1); self.assertEqual(out["M"].last, "@discord_8:example.org")

    def test_a_picture_alone_needs_no_words_and_can_get_some_later(self):
        b, out = make(); self.says(b, "", 1, attachments=[T.CAT])
        self.assertEqual([c["msgtype"] for _, c in out["m"]], ["m.image"])
        self.assertTrue(run(b.on_discord_edit(CH, 1, "Nin", "my cat", [T.CAT])))
        self.assertEqual(out["m"][-1][1], {"msgtype": "m.text", "body": "my cat"})
        self.assertEqual(run(b.on_discord_delete(CH, [1])), 1)
        self.assertEqual(len([d for d in out["M"].did if d[0] == "redact"]), 2)

    def test_what_they_say_does_not_come_back(self):
        b, out = make()
        self.assertEqual(run(b.on_matrix_transaction("t", [msg("$x", "hi", "@discord_8:example.org")])), 0)
        self.assertEqual(run(b.on_matrix_transaction("u", [msg("$y", "hi", "@discord_8:evil.org")])), 1)

    def test_an_answer_to_a_matrix_member_names_them(self):
        b, out = make(); run(b.on_matrix_transaction("t", [msg("$x", "hi", "@a:b")]))
        self.says(b, "hello", 5, reply_to=101)
        self.assertEqual(out["m"][-1][1]["m.mentions"], {"user_ids": ["@a:b"]})

    def tag(self, b, body, n=[0], **c):
        n[0] += 1; run(b.on_matrix_transaction(f"tag{n[0]}", [msg(f"$tag{n[0]}", body, **c)]))

    def test_only_the_person_named_is_notified(self):
        b, out = make()
        self.tag(b, "hey @Nin, look"); self.assertEqual(out["D"].tagged, [8]); self.assertTrue(out["d"][-1][1].endswith("hey <@8>, look"))
        self.tag(b, "@usi diamond hi"); self.assertEqual(out["D"].tagged, [7])
        for quiet in ("Nin is nice", "mail me@nin", "@everyone", "@here", "<@8>", "<@&5>", "@nobody"):
            self.tag(b, quiet); self.assertEqual(out["D"].tagged, [], quiet)

    def test_a_tag_from_a_matrix_app(self):
        b, out = make(); self.says(b, "hi", 1)
        who = {"m.mentions": {"user_ids": ["@discord_8:example.org"]}}
        self.tag(b, "Nin (Discord): thanks", **who); self.assertEqual(out["D"].tagged, [8])
        self.tag(b, "thanks", **who); self.assertEqual(out["D"].tagged, [])  # apps add this to every answer

    def test_notifications_are_limited(self):
        from hugmesh_discord_bridge.people import MAX_TAGS, TAG_LIMIT, TAG_WINDOW, Tags
        now = [0]; t = Tags(None, lambda: now[0])
        self.assertEqual(len(t.notify("@a:b", list(range(50)))), MAX_TAGS)
        self.assertEqual(len(t.notify("@a:b", list(range(50)))), TAG_LIMIT - MAX_TAGS)
        self.assertEqual(t.notify("@a:b", [1]), []); self.assertEqual(t.notify("@c:d", [1]), [1])
        now[0] = TAG_WINDOW + 1; self.assertEqual(t.notify("@a:b", [1]), [1])

    def react(self, eid, sender, key, to="$x"):
        return {"type": "m.reaction", "event_id": eid, "room_id": ROOM, "sender": sender,
                "content": {"m.relates_to": {"rel_type": "m.annotation", "event_id": to, "key": key}}}

    def test_matrix_reactions(self):
        b, out = make(); self.says(b, "hi", 1); d = out["D"].did
        run(b.on_matrix_transaction("r1", [self.react("$r1", "@a:b", "👍", "$e101"), self.react("$r2", "@c:d", "👍", "$e101"),
                                           self.react("$r3", "@a:b", "nonsense", "$e101")]))
        off = lambda e: {"type": "m.room.redaction", "event_id": e + "x", "room_id": ROOM, "sender": "@a:b", "redacts": e}
        run(b.on_matrix_transaction("r2", [off("$r1")])); self.assertNotIn(("unreact", 1, "👍"), d)
        run(b.on_matrix_transaction("r3", [off("$r2")])); self.assertIn(("unreact", 1, "👍"), d)

    def test_discord_reactions(self):
        b, out = make(); run(b.on_matrix_transaction("t", [msg("$x", "hi")]))
        self.assertTrue(run(b.on_discord_reaction(CH, 101, "👍", NIN, True)))
        self.assertFalse(run(b.on_discord_reaction(CH, 101, "👍", NIN, True)))
        self.assertEqual(out["m"][-1][1]["m.relates_to"], {"rel_type": "m.annotation", "event_id": "$x", "key": "👍"})
        self.assertTrue(run(b.on_discord_reaction(CH, 101, "👍", NIN, False))); self.assertEqual(out["M"].last, "@discord_8:example.org")
        self.assertFalse(run(b.on_discord_reaction(CH, 555, "👍", NIN, True)))

    def test_leaving_the_server_or_the_bridge_leaves_the_room(self):
        b, out = make(); self.says(b, "hi", 1)
        run(b.on_discord_leave({CH}, 8)); self.assertIn(("left", ROOM, "@discord_8:example.org"), out["M"].did)
        self.says(b, "back", 2); run(b.people.empty(ROOM)); self.assertEqual(b.pairs.people_in(ROOM), [])


if __name__ == "__main__":
    unittest.main()
