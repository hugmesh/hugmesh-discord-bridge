"""The relay core: decides what to forward where. No network of its own: both sides are injected,
so it is tested without Discord or a homeserver."""
import asyncio
import collections
import hmac
import sys

from . import files, relay
from .links import LinkStore
from .pairs import Pairs

TEXT = ("m.text", "m.notice", "m.emote")


class Bridge:
    def __init__(self, settings, matrix, discord, links=None, pairs=None):
        """matrix: send(room, content, type) -> event id, copy_in(File) -> mxc or None, fetch(mxc) -> bytes or None, redact(room, event id), join(room) -> state, display(mxid),
        room_name(room). discord: send(channel, text, reply_to, file=(name, bytes) or None) -> message id, edit(channel, id, text),
        delete(channel, id), context(channel) -> (channel name, server name). All coroutines but context."""
        self.s = settings
        self.matrix = matrix
        self.discord = discord
        self.links = links if links is not None else LinkStore(settings.links)
        self.pairs = pairs if pairs is not None else Pairs()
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
    def _body(self, channel_id, author, text, links=()):
        body = "\n".join(filter(None, [relay.emoji_names(text), *links]))
        return relay.discord_to_matrix(author, *self.discord.context(channel_id), body) if body.strip() else None

    async def on_discord_message(self, channel_id, author_name, author_is_bot, text, attachments=(), message_id=None,
                                 reply_to=None):
        link = self.links.by_channel(channel_id)
        if link is None or author_is_bot:      # unlinked channel, or a bot (incl. ourselves): never relayed
            return False
        if not text.strip() and not attachments:
            return False
        async with self._locks[channel_id]:
            copied = [(f, await self.matrix.copy_in(f) if f.url else None) for f in attachments]
            # A file that could not be copied stays a link, and the message always says who sent what.
            links = [f.url for f, mxc in copied if not mxc and f.url]
            content = self._body(channel_id, author_name, text if text.strip() else files.spoken(attachments), links)
            twin = self.pairs.by_discord(channel_id, reply_to) if reply_to else None
            if twin:
                content["m.relates_to"] = {"m.in_reply_to": {"event_id": twin[0]}}
            event_id = await self.matrix.send(link.matrix_room_id, content)
            if event_id and message_id:
                self.pairs.add(channel_id, message_id, link.matrix_room_id, event_id, "d")
            for f, mxc in copied if event_id else ():
                if mxc:
                    kind, body = files.matrix_event(f, mxc)
                    extra = await self.matrix.send(link.matrix_room_id, body, kind)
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
            content = self._body(channel_id, author_name, text if text.strip() else files.spoken(attachments), links)
            if not twin or twin[1] != "d" or content is None:
                return False
            return bool(await self.matrix.send(link.matrix_room_id, relay.replacement(twin[0], content)))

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
                gone = [await self.matrix.redact(link.matrix_room_id, e) for e in (*self.pairs.files(mid), twin[0])]
                if all(gone):
                    self.pairs.forget(mid)
                    done += 1
        return done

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
        if sender == self.s.matrix_bot_user:
            return False
        if kind == "m.room.encryption":
            self.room_state[room] = "encrypted"
            return False
        channel = link.discord_channel_id
        async with self._locks[channel]:
            if kind == "m.room.redaction":
                twin = self.pairs.by_event(room, ev.get("redacts") or c.get("redacts"))
                if not twin or twin[1] != "m":
                    return False
                await self.discord.delete(channel, twin[0])
                self.pairs.forget(twin[0])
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
                await self.discord.edit(channel, twin[0], text)
                return True
            reply = (rel.get("m.in_reply_to") or {}).get("event_id")
            file, carried = None, files.from_matrix(kind, c)
            if carried:
                what, name, caption = carried
                data = await self.matrix.fetch(c.get("url"))
                if data:
                    file = (name or "file", data)
                text = await self._say(room, sender, caption if file else f"[sent {files.SPOKEN[what]}: {name or 'no name'}] {caption}".strip())
            else:
                text = await self._text(room, sender, c, bool(reply))
            if text is None:
                return False
            twin = self.pairs.by_event(room, reply) if reply else None
            mid = await self.discord.send(channel, text, twin[0] if twin else None, file)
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
