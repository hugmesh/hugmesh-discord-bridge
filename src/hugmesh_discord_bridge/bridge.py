"""The relay core: decides what to forward where. No network of its own: both sides are injected,
so it is tested without Discord or a homeserver."""
import asyncio
import collections
import hmac
import sys

from . import files, moving, relay
from .links import LinkStore
from .pairs import Pairs
from .people import BANNED, People, Tags

TEXT = ("m.text", "m.notice", "m.emote")


class Bridge:
    def __init__(self, settings, matrix, discord, links=None, pairs=None):
        """matrix: send(room, content, type, as_user) -> event id, copy_in(File) -> mxc or None, fetch(mxc) -> bytes or None, redact(room, event id), join(room) -> state, display(mxid),
        room_name(room). discord: send(channel, text, reply_to, file=(name, bytes) or None, tag=ids) -> message id,
        members(channel) -> [(id, username, shown name)], react(channel, id, emoji) -> bool, unreact(channel, id, emoji), edit(channel, id, text),
        delete(channel, id), context(channel) -> (channel name, server name). All coroutines but context."""
        self.s = settings
        self.matrix = matrix
        self.discord = discord
        self.links = links if links is not None else LinkStore(settings.links)
        self.pairs = pairs if pairs is not None else Pairs()
        self.people = People(matrix, settings.matrix_bot_user, self.pairs)
        self.tags = Tags(self.people)
        self.room_state = {}
        self._seen = collections.OrderedDict()
        self._locks = collections.defaultdict(asyncio.Lock)     # per channel: an edit waits for its message

    # --- rooms ---------------------------------------------------------------
    async def enter(self, room):
        self.room_state[room] = await self.matrix.join(room)
        return self.room_state[room]

    async def enter_all(self):
        for l in self.links.all():
            await self.enter(l.matrix_room_id)

    # --- Discord -> Matrix -----------------------------------------------------
    def _body(self, channel_id, author, text, links=(), own=False):
        """own: the author has a Matrix user, so the text need not say who and where."""
        body = "\n".join(filter(None, [relay.emoji_names(text), *links]))
        if own:
            return {"msgtype": "m.text", "body": body} if body.strip() else None
        return relay.discord_to_matrix(author, *self.discord.context(channel_id), body) if body.strip() else None

    async def on_discord_message(self, channel_id, author_name, author_is_bot, text, attachments=(), message_id=None,
                                 reply_to=None, author=None):
        link = self.links.by_channel(channel_id)
        if link is None or author_is_bot:      # unlinked channel, or a bot (incl. ourselves): never relayed
            return False
        if not text.strip() and not attachments:
            return False
        async with self._locks[channel_id]:
            me = await self.people.enter(link.matrix_room_id, author)
            if me is BANNED:
                return False
            copied = [(f, await self.matrix.copy_in(f) if f.url else None) for f in attachments]
            # A file that could not be copied stays a link, and the message always says who sent what.
            links = [f.url for f, mxc in copied if not mxc and f.url]
            named = bool(me) and not text.strip() and not links and any(mxc for _, mxc in copied)
            content = self._body(channel_id, author_name, text if text.strip() else files.spoken(attachments), links, bool(me))
            if named:                       # a picture under someone's own name needs no words
                f, mxc = next(c for c in copied if c[1])
                copied.remove((f, mxc))
                kind, content = files.matrix_event(f, mxc)
            else:
                kind = "m.room.message"
            twin = self.pairs.by_discord(channel_id, reply_to) if reply_to else None
            if twin:
                content["m.relates_to"] = {"m.in_reply_to": {"event_id": twin[0]}}
                if twin[1] == "m" and twin[2]:
                    content["m.mentions"] = {"user_ids": [twin[2]]}
            event_id = await self.matrix.send(link.matrix_room_id, content, kind, me)
            if event_id and message_id:
                self.pairs.add(channel_id, message_id, link.matrix_room_id, event_id, "d", me or "")
                if named:
                    self.pairs.add_file(channel_id, message_id, link.matrix_room_id, event_id)
            for f, mxc in copied if event_id else ():
                if mxc:
                    kind, body = files.matrix_event(f, mxc)
                    extra = await self.matrix.send(link.matrix_room_id, body, kind, me)
                    if extra and message_id:
                        self.pairs.add_file(channel_id, message_id, link.matrix_room_id, extra)
        return bool(event_id)

    async def on_discord_edit(self, channel_id, message_id, author_name, text, attachments=()):
        link = self.links.by_channel(channel_id)
        if link is None:
            return False
        async with self._locks[channel_id]:
            twin = self.pairs.by_discord(channel_id, message_id)
            # Files are never added by an edit. Those that were copied stay as they are; the others stay links.
            links = [] if self.pairs.files(message_id) else [f.url for f in attachments if f.url]
            me = twin[2] if twin else None
            content = self._body(channel_id, author_name, text if text.strip() else files.spoken(attachments), links, bool(me))
            if not twin or twin[1] != "d" or content is None:
                return False
            if twin[0] in self.pairs.files(message_id):     # it was only a picture: its words are a message of their own
                if not text.strip():
                    return False
                event_id = await self.matrix.send(link.matrix_room_id, content, "m.room.message", me)
                if event_id:
                    self.pairs.add(channel_id, message_id, link.matrix_room_id, event_id, "d", me)
                return bool(event_id)
            return bool(await self.matrix.send(link.matrix_room_id, relay.replacement(twin[0], content), "m.room.message",
                                               me or None))

    async def on_discord_delete(self, channel_id, message_ids):
        link = self.links.by_channel(channel_id)
        if link is None:
            return 0
        done = 0
        async with self._locks[channel_id]:
            for mid in message_ids:
                twin = self.pairs.by_discord(channel_id, mid)
                if not twin or twin[1] != "d":
                    continue
                gone = [await self.matrix.redact(link.matrix_room_id, e, twin[2] or None)
                        for e in dict.fromkeys((*self.pairs.files(mid), twin[0]))]
                if all(gone):
                    self.pairs.forget(mid)
                    done += 1
        return done

    async def on_discord_reaction(self, channel_id, message_id, emoji, author, added):
        """Someone on Discord added or took back a reaction. Only a person with a Matrix user can react there."""
        link = self.links.by_channel(channel_id)
        if link is None:
            return False
        room = link.matrix_room_id
        async with self._locks[channel_id]:
            if not added:
                done = [await self.matrix.redact(room, e, self.people.mxid(author.id))
                        for e in self.pairs.reactions(message_id, emoji, "d", author.id)]
                for e in self.pairs.reactions(message_id, emoji, "d", author.id):
                    self.pairs.forget_reaction(e)
                return any(done)
            twin = self.pairs.by_discord(channel_id, message_id)
            if not twin or self.pairs.reactions(message_id, emoji, "d", author.id):
                return False
            me = await self.people.enter(room, author)
            if not me or me is BANNED:
                return False
            rel = {"rel_type": "m.annotation", "event_id": twin[0], "key": emoji}
            event_id = await self.matrix.send(room, {"m.relates_to": rel}, "m.reaction", me)
            if event_id:
                self.pairs.add_reaction(message_id, room, event_id, emoji, "d", author.id)
            return bool(event_id)

    async def on_discord_leave(self, channel_ids, uid):
        """Someone left the Discord server: they leave its rooms too."""
        for l in self.links.all():
            if l.discord_channel_id in channel_ids and self.pairs.in_room(uid, l.matrix_room_id):
                await self.people.leave(uid, l.matrix_room_id)

    # --- Matrix -> Discord (appservice transaction) -------------------------
    def authorised(self, presented_token):
        return bool(presented_token) and hmac.compare_digest(presented_token.encode(), self.s.matrix_hs_token.encode())

    async def on_matrix_transaction(self, txn_id, events):
        """Returns how many events were relayed. A repeated transaction id is acknowledged, not replayed, and one
        event that fails never holds up the others."""
        if txn_id in self._seen:
            return 0
        self._seen[txn_id] = True
        while len(self._seen) > 1000:
            self._seen.popitem(last=False)
        sent = 0
        for ev in events:
            try:
                sent += bool(await self._matrix_event(ev))
            except Exception as e:
                print(f"hugmesh-discord-bridge: a Matrix event was not relayed: {type(e).__name__}: {e}", file=sys.stderr)
        return sent

    async def _matrix_event(self, ev):
        room, sender, kind, c = ev.get("room_id"), ev.get("sender", ""), ev.get("type"), ev.get("content") or {}
        link = self.links.by_room(room)
        if link is None:
            return False
        if kind == "m.room.member" and ev.get("state_key") == self.s.matrix_bot_user:
            if c.get("membership") == "invite":
                await self.enter(room)
            elif c.get("membership") in ("leave", "ban"):
                self.room_state[room] = "invite"
            return False
        if kind == "m.room.member" and c.get("membership") in ("leave", "ban"):
            who = self.people.uid(ev.get("state_key"))
            if who:                         # removed by a Matrix moderator: checked again before they next speak
                self.pairs.left(who, room)
            return False
        if sender == self.s.matrix_bot_user or self.people.uid(sender):
            return False
        if kind == "m.room.encryption":
            self.room_state[room] = "encrypted"
            return False
        channel = link.discord_channel_id
        async with self._locks[channel]:
            if kind == "m.room.redaction":
                target = ev.get("redacts") or c.get("redacts")
                was = self.pairs.reaction(room, target)
                if was and was[2] == "m":
                    self.pairs.forget_reaction(target)
                    if not self.pairs.reactions(was[0], was[1], "m"):      # the bot reacts once for everyone on Matrix
                        await self.discord.unreact(channel, was[0], was[1])
                    return True
                twin = self.pairs.by_event(room, target)
                if not twin or twin[1] != "m":
                    return False
                await self.discord.delete(channel, twin[0])
                self.pairs.forget(twin[0])
                return True
            if kind == "m.reaction":
                rel = c.get("m.relates_to") or {}
                twin, emoji = self.pairs.by_event(room, rel.get("event_id")), rel.get("key")
                if not twin or not isinstance(emoji, str) or not 0 < len(emoji) <= 64:
                    return False
                if not await self.discord.react(channel, twin[0], emoji):
                    return False
                self.pairs.add_reaction(twin[0], room, ev.get("event_id"), emoji, "m", sender)
                return True
            if kind not in ("m.room.message", "m.sticker"):
                return False
            rel = c.get("m.relates_to") or {}
            if rel.get("rel_type") == "m.replace":
                twin = self.pairs.by_event(room, rel.get("event_id"))
                text = await self._text(room, sender, c.get("m.new_content") or {}, False)
                # A homeserver accepts an "edit" of someone else's message, so whose it was is checked here.
                if not twin or twin[1] != "m" or twin[2] != sender or text is None:
                    return False
                text, _ = self.tags.find(text, c.get("m.new_content") or {}, self.discord.members(channel))
                await self.discord.edit(channel, twin[0], text[:relay.DISCORD_LIMIT])
                return True
            reply = (rel.get("m.in_reply_to") or {}).get("event_id")
            file, carried = None, files.from_matrix(kind, c)
            if carried:
                what, name, caption = carried
                data = await self.matrix.fetch(files.address(c))
                if data:
                    file = await asyncio.to_thread(moving.for_discord, name or "file", data, files.DISCORD_MAX)
                text = await self._say(room, sender, caption if file else f"[sent {files.SPOKEN[what]}: {name or 'no name'}] {caption}".strip())
            else:
                text = await self._text(room, sender, c, bool(reply))
            if text is None:
                return False
            twin = self.pairs.by_event(room, reply) if reply else None
            text, named = self.tags.find(text, c, self.discord.members(channel))
            mid = await self.discord.send(channel, text[:relay.DISCORD_LIMIT], twin[0] if twin else None, file,
                                          self.tags.notify(sender, named))
            if mid and ev.get("event_id"):
                self.pairs.add(channel, mid, room, ev["event_id"], "m", sender)
            return bool(mid)

    async def _text(self, room, sender, c, is_reply):
        kind, body = c.get("msgtype"), c.get("body")
        body = body if isinstance(body, str) else ""
        carried = files.from_matrix("m.room.message", c)
        if carried:                                     # an edit of a file changes only the words with it
            body = carried[2] or f"[sent {files.SPOKEN[kind]}: {carried[1] or 'no name'}]"
        elif kind not in TEXT:
            return None
        elif is_reply:
            body = relay.without_quote(body)
        if not body.strip():
            return None
        if kind == "m.emote":
            body = "* " + body
        return await self._say(room, sender, body)

    async def _say(self, room, sender, body):
        return relay.matrix_to_discord(await self.matrix.display(sender), await self.matrix.room_name(room), body)
