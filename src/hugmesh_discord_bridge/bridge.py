"""The relay core: decides what to forward where. No network of its own: the two senders are injected,
so it is tested without Discord or a homeserver."""
import hmac

from . import relay


class Bridge:
    def __init__(self, settings, send_matrix, send_discord, names):
        """send_matrix(room_id, event_dict) / send_discord(channel_id, text) are coroutines;
        names.matrix_display(mxid) / names.discord_context(channel_id) -> (channel, server)."""
        self.s = settings
        self.send_matrix = send_matrix
        self.send_discord = send_discord
        self.names = names
        self._by_channel = {l.discord_channel_id: l for l in settings.links}
        self._by_room = {l.matrix_room_id: l for l in settings.links}
        self._seen = set()

    # --- Discord -> Matrix -------------------------------------------------
    async def on_discord_message(self, channel_id, author_name, author_is_bot, text, attachments=()):
        link = self._by_channel.get(channel_id)
        if link is None or author_is_bot:      # unlinked channel, or a bot (incl. ourselves): never relayed
            return False
        channel, server = self.names.discord_context(channel_id)
        body = text
        if attachments:
            body = (body + "\n" if body else "") + "\n".join(attachments)
        if not body.strip():
            return False
        await self.send_matrix(link.matrix_room_id, relay.discord_to_matrix(author_name, channel, server, body))
        return True

    # --- Matrix -> Discord (appservice transaction) -------------------------
    def authorised(self, presented_token):
        return bool(presented_token) and hmac.compare_digest(presented_token, self.s.matrix_hs_token)

    async def on_matrix_transaction(self, txn_id, events):
        """Returns how many events were relayed. A repeated transaction id is acknowledged, not replayed."""
        if txn_id in self._seen:
            return 0
        self._seen.add(txn_id)
        sent = 0
        for ev in events:
            if ev.get("type") != "m.room.message" or ev.get("sender") == self.s.matrix_bot_user:
                continue
            link = self._by_room.get(ev.get("room_id"))
            c = ev.get("content") or {}
            if link is None or c.get("msgtype") not in ("m.text", "m.notice", "m.emote"):
                continue
            body = c.get("body") or ""
            if not body.strip():
                continue
            if c["msgtype"] == "m.emote":
                body = "* " + body
            sender = ev.get("sender", "")
            await self.send_discord(link.discord_channel_id,
                                    relay.matrix_to_discord(self.names.matrix_display(sender), self.names.matrix_room(link.matrix_room_id), body))
            sent += 1
        return sent
