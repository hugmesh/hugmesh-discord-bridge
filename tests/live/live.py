"""Runs inside the bridge image: the real bridge, a real homeserver, a stand-in for discord.py's client."""
import asyncio
import itertools
import types

import aiohttp
from aiohttp import web
from hugmesh_discord_bridge import __main__ as entry, config
from hugmesh_discord_bridge.files import File
from hugmesh_discord_bridge.people import Person

HS, ADMIN, CH = "http://tuwunel:8008", "a" * 32, 123456789012345678
ids = itertools.count(10**17)
PNG = bytes.fromhex("89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000d49444154789c6364f8cf500f00030601805a347d6b0000000049454e44ae426082")


class Guild(types.SimpleNamespace):
    async def fetch_member(self, uid):
        import discord
        if uid == 502: raise RuntimeError("Discord is down")
        if uid not in (7, 8): raise discord.NotFound(types.SimpleNamespace(status=404, reason="x"), "Unknown Member")
        return types.SimpleNamespace(pending=uid == 8)


class Partial:
    def __init__(self, ch, i): self.ch, self.i = ch, i
    async def edit(self, content, allowed_mentions): self.ch.log.append(("edit", self.i, content))
    async def delete(self): self.ch.log.append(("delete", self.i))
    async def add_reaction(self, e): self.ch.log.append(("react", self.i, e))
    async def remove_reaction(self, e, who): self.ch.log.append(("unreact", self.i, e))


class Channel:
    def __init__(self, i, guild): self.id, self.name, self.type, self.guild, self.log = i, "general", "text", guild, []
    members = [types.SimpleNamespace(id=77, name="nin", display_name="Nin", bot=False)]
    def get_partial_message(self, i): return Partial(self, i)
    async def send(self, text, reference=None, mention_author=None, allowed_mentions=None, file=None):
        self.tagged = [u.id for u in allowed_mentions.users] if allowed_mentions else []
        assert not allowed_mentions or not (allowed_mentions.everyone or allowed_mentions.roles or allowed_mentions.replied_user)
        i = next(ids)
        if file: self.log.append(("file", file.filename, file.fp.read()))
        self.log.append(("send", i, text, reference.message_id if reference else None))
        return types.SimpleNamespace(id=i)


class Client:
    application_id, user = 42, None
    def __init__(self):
        g = Guild(id=1, name="Test Server", channels=[]); self.ch = Channel(CH, g)
        g.channels.append(self.ch); self.guilds = [g]
    def is_ready(self): return True
    def get_channel(self, i): return self.ch if i == CH else None
    async def start(self, token): await asyncio.Event().wait()


async def until(what, f, seconds=20):
    for _ in range(seconds * 5):
        v = f()
        if asyncio.iscoroutine(v): v = await v
        if v: print("ok   " + what, flush=True); return v
        await asyncio.sleep(.2)
    raise SystemExit("FAIL " + what)


async def main():
    s = config.load({"BRIDGE_DISCORD_TOKEN": "x", "BRIDGE_MATRIX_HOMESERVER": HS, "BRIDGE_MATRIX_AS_TOKEN": "live-as-token",
                     "BRIDGE_MATRIX_HS_TOKEN": "live-hs-token", 
                     "BRIDGE_ADMIN_TOKEN": ADMIN, "BRIDGE_STATE_FILE": "/tmp/links.json"})
    client, log = Client(), None
    log = client.ch.log
    made = []
    class Spy(entry.Bridge):
        def __init__(self, *a): super().__init__(*a); made.append(self)
    entry.Bridge = Spy
    task = asyncio.create_task(entry.run(s, client))
    async with aiohttp.ClientSession() as h:
        async def up():
            try:
                async with h.get(f"{HS}/_matrix/client/versions") as r: return r.status == 200
            except aiohttp.ClientError: return False
        await until("homeserver is up", up)
        await until("bridge is up", lambda: made)
        bridge = made[0]
        assert bridge.s.matrix_bot_user == "@discordbridge:live.test", bridge.s.matrix_bot_user; print("ok   the bridge learned its own name")
        async with h.post(f"{HS}/_matrix/client/v3/register", json={"username": "alice", "password": "live-only-pw",
                          "auth": {"type": "m.login.dummy"}}) as r: tok = (await r.json())["access_token"]
        async def cs(method, path, body=None):
            async with h.request(method, f"{HS}/_matrix/client/v3{path}", json=body, headers={"Authorization": f"Bearer {tok}"}) as r:
                return r.status, await r.json()
        async def admin(method, path, body=None):
            async with h.request(method, f"http://127.0.0.1:8080/admin/v1{path}", json=body, headers={"Authorization": f"Bearer {ADMIN}"}) as r:
                return r.status, await r.json()
        async def room(**kw): return (await cs("POST", "/createRoom", {"name": "Lounge", "preset": "private_chat", **kw}))[1]["room_id"]
        n = itertools.count()
        async def say(rid, body, **c):
            st, d = await cs("PUT", f"/rooms/{rid}/send/m.room.message/t{next(n)}", {"msgtype": "m.text", "body": body, **c})
            assert st == 200, d
            return d["event_id"]

        rid = await room(); print("room id:", rid)
        st, d = await admin("POST", "/links", {"discord_channel_id": str(CH), "matrix_room_id": rid})
        assert st == 201 and d["links"][0]["room_state"] == "invite", (st, d); print("ok   a private room asks for an invitation")
        await cs("POST", f"/rooms/{rid}/invite", {"user_id": "@discordbridge:live.test"})
        await until("the invited bot enters by itself", lambda: bridge.room_state.get(rid) == "ok")

        first = await say(rid, "hello")
        a = await until("Matrix message reaches Discord", lambda: next((x for x in log if x[0] == "send"), None))
        assert a[2] == "**@alice:live.test** (Matrix · Lounge): hello", a
        await say(rid, "* hello!", **{"m.new_content": {"msgtype": "m.text", "body": "hello!"}, "m.relates_to": {"rel_type": "m.replace", "event_id": first}})
        await until("Matrix edit reaches Discord", lambda: any(x[0] == "edit" and x[1] == a[1] and x[2].endswith(": hello!") for x in log))
        await say(rid, "answer", **{"m.relates_to": {"m.in_reply_to": {"event_id": first}}})
        await until("Matrix reply is a Discord reply", lambda: any(x[0] == "send" and x[3] == a[1] for x in log))
        await cs("PUT", f"/rooms/{rid}/redact/{first}/r1", {})
        await until("Matrix deletion reaches Discord", lambda: ("delete", a[1]) in log)

        assert await bridge.on_discord_message(CH, "bob", False, "from discord", message_id=7)
        assert await bridge.on_discord_message(CH, "bob", False, "a reply", message_id=8, reply_to=7)
        assert await bridge.on_discord_edit(CH, 7, "bob", "from discord, edited")
        async def events(): return (await cs("GET", f"/rooms/{rid}/messages?dir=b&limit=30"))[1]["chunk"]
        async def original(): return next((e for e in await events() if e["content"].get("body") == "[Discord · #general on Test Server] bob: from discord"), None)
        o = await until("Discord message reaches Matrix", original)
        async def rel(k, f): return any(f(e["content"].get("m.relates_to") or {}) for e in await events())
        await until("Discord edit reaches Matrix", lambda: rel(0, lambda r: r.get("rel_type") == "m.replace" and r["event_id"] == o["event_id"]))
        await until("Discord reply is a Matrix reply", lambda: rel(0, lambda r: (r.get("m.in_reply_to") or {}).get("event_id") == o["event_id"]))
        assert await bridge.on_discord_delete(CH, [7]) == 1
        async def gone(): return (await cs("GET", f"/rooms/{rid}/event/{o['event_id']}"))[1].get("content") == {}
        await until("Discord deletion empties the Matrix message", gone)

        cdn = web.Application()                      # stands in for Discord's file server
        cdn.add_routes([web.get("/cat.png", lambda r: web.Response(body=PNG, content_type="image/png"))])
        runner = web.AppRunner(cdn); await runner.setup(); await web.TCPSite(runner, "127.0.0.1", 9009).start()
        cat = "http://127.0.0.1:9009/cat.png"
        assert await bridge.on_discord_message(CH, "bob", False, "", [File("cat.png", cat, len(PNG), "image/png", 1, 1),
                                               File("Wave", cat, mimetype="image/png", sticker=True)], 9)
        async def shown(kind, **c):
            return next((e for e in await events() if e["type"] == kind and all(e["content"].get(k) == v for k, v in c.items())), None)
        async def bytes_of(e):
            u = e["content"]["url"].removeprefix("mxc://")
            async with h.get(f"{HS}/_matrix/client/v1/media/download/{u}", headers={"Authorization": f"Bearer {tok}"}) as r: return await r.read()
        img = await until("a Discord picture reaches Matrix", lambda: shown("m.room.message", msgtype="m.image"))
        stk = await until("a Discord sticker is a Matrix sticker", lambda: shown("m.sticker", body="Wave"))
        assert await bytes_of(img) == PNG and await bytes_of(stk) == PNG; print("ok   both have the same bytes as on Discord")
        assert await bridge.on_discord_delete(CH, [9]) == 1
        async def no_files(): return all([(await cs("GET", f"/rooms/{rid}/event/{e['event_id']}"))[1].get("content") == {} for e in (img, stk)])
        await until("deleting on Discord removes the picture and the sticker", no_files)
        async with h.post(f"{HS}/_matrix/media/v3/upload", data=PNG, params={"filename": "dog.png"},
                          headers={"Authorization": f"Bearer {tok}", "Content-Type": "image/png"}) as r: dog = (await r.json())["content_uri"]
        await say(rid, "dog.png", msgtype="m.image", url=dog)
        await until("a Matrix picture reaches Discord", lambda: ("file", "dog.png", PNG) in log)
        st, _ = await cs("PUT", f"/rooms/{rid}/send/m.sticker/s1", {"body": "Party", "url": dog, "info": {"mimetype": "image/png"}}); assert st == 200
        await until("a Matrix sticker reaches Discord", lambda: ("file", "Party.png", PNG) in log)

        nin, me = Person(77, "Nin", cat), "@discord_77:live.test"
        async def who(): return set((await cs("GET", f"/rooms/{rid}/joined_members"))[1]["joined"])
        assert me not in await who(); quiet = len(log)
        assert await bridge.on_discord_message(CH, "Nin", False, "hi, it is me", message_id=20, author=nin)
        hi = await until("someone on Discord is a member of the room once they write", lambda: shown("m.room.message", body="hi, it is me"))
        prof = (await cs("GET", f"/profile/{me}"))[1]
        assert hi["sender"] == me and me in await who() and prof["displayname"] == "Nin (Discord)" and prof["avatar_url"], (hi, prof)
        assert len(log) == quiet; print("ok   with their name and picture, and nothing was posted on Discord for it")
        assert await bridge.on_discord_edit(CH, 20, "Nin", "hi, it is me!")
        await until("their edit is an edit by them", lambda: rel(0, lambda r: r.get("rel_type") == "m.replace" and r["event_id"] == hi["event_id"]))
        await say(rid, "thanks, Nin (Discord)", **{"m.mentions": {"user_ids": [me]}})
        await until("a tag from Matrix notifies that one person", lambda: client.ch.tagged == [77] and log[-1][2].endswith("thanks, <@77>"))
        st, rx = await cs("PUT", f"/rooms/{rid}/send/m.reaction/x1", {"m.relates_to": {"rel_type": "m.annotation", "event_id": hi["event_id"], "key": "👍"}})
        await until("a Matrix reaction reaches Discord", lambda: ("react", 20, "👍") in log)
        await cs("PUT", f"/rooms/{rid}/redact/{rx['event_id']}/r9", {})
        await until("and is taken back there", lambda: ("unreact", 20, "👍") in log)
        assert await bridge.on_discord_reaction(CH, 20, "❤️", nin, True)
        r = await until("a Discord reaction reaches Matrix", lambda: shown("m.reaction"))
        assert r["sender"] == me and r["content"]["m.relates_to"]["key"] == "❤️", r
        assert await bridge.on_discord_reaction(CH, 20, "❤️", nin, False)
        await cs("POST", f"/rooms/{rid}/ban", {"user_id": me})
        await until("the bridge sees a ban", lambda: not bridge.pairs.in_room(77, rid))
        assert not await bridge.on_discord_message(CH, "Nin", False, "let me in", message_id=21, author=nin)
        print("ok   someone banned on Matrix is not relayed")
        await cs("POST", f"/rooms/{rid}/unban", {"user_id": me})
        assert await bridge.on_discord_message(CH, "Nin", False, "back", message_id=22, author=nin)
        await runner.cleanup()
        count = len(log); await asyncio.sleep(1.5)
        assert len(log) == count, log[count:]; print("ok   nothing the bridge posted came back to Discord")

        assert (await admin("DELETE", f"/links/{CH}"))[0] == 200
        async def left(): return me not in await who()
        await until("without the link, people from Discord leave the room", left)
        rid = await room(preset="public_chat")
        st, d = await admin("POST", "/links", {"discord_channel_id": str(CH), "matrix_room_id": rid})
        assert d["links"][0]["room_state"] == "ok", d; print("ok   a public room is entered at once")
        hidden = await room(name="Hidden")
        listed = await room(name="Town Square", preset="public_chat", visibility="public")
        st, d = await admin("GET", "/rooms"); seen = {r["id"]: r for r in d["rooms"]}
        assert st == 200 and seen[rid]["joined"] and seen[listed]["name"] == "Town Square" and not seen[listed]["joined"], d
        assert hidden not in seen, d; print("ok   the room list has the bot's rooms and the public ones, not a private one")
        st, d = await admin("PUT", f"/links/{CH}", {"matrix_room_id": listed})
        assert st == 200 and [(l["matrix_room_id"], l["room_state"]) for l in d["links"]] == [(listed, "ok")], d
        print("ok   a channel moves to another room")
        assert (await admin("DELETE", f"/links/{CH}"))[0] == 200
        rid = await room(preset="public_chat", initial_state=[{"type": "m.room.encryption", "state_key": "", "content": {"algorithm": "m.megolm.v1.aes-sha2"}}])
        st, d = await admin("POST", "/links", {"discord_channel_id": str(CH), "matrix_room_id": rid})
        assert d["links"][0]["room_state"] == "encrypted", d; print("ok   an encrypted room is reported")
        st = [(await admin("GET", f"/servers/1/members/{u}")) for u in (7, 8, 9, 502)] + [await admin("GET", "/servers/2/members/7")]
        assert [(a, b.get("member")) for a, b in st] == [(200, True), (200, False), (200, False), (502, None), (404, None)], st
        print("ok   only a real member of the server counts as one")
        st, _ = await admin("POST", "/messages", {"discord_channel_id": str(CH), "text": "Join us"})
        assert st == 201 and log[-1][0] == "send" and log[-1][2] == "Join us", log[-1]; print("ok   the bot posts the join message")
    task.cancel()
    print("PASS")


asyncio.run(main())
