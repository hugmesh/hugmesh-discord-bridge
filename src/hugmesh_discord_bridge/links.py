"""The channel <-> room links the bridge relays over. Seeded from BRIDGE_LINKS (pinned: the admin API cannot
remove them), plus links added at run time and kept in a small JSON file so they survive a restart.

One Discord channel bridges to exactly one Matrix room and the other way round, so a message never fans out
or loops: adding a link that reuses either side is refused with the name of what already holds it."""
import json
import os
import re
import tempfile

from .config import Link

ROOM = re.compile(r"![^\s]+")   # "!id:server", or "!id" alone from room version 12 on


class LinkError(Exception):
    pass


class LinkStore:
    def __init__(self, pinned=(), path=None):
        self._pinned = {l.discord_channel_id: l for l in pinned}
        self._added = {}
        self._path = path
        if path and os.path.exists(path):
            try:
                with open(path, encoding="utf-8") as fh:
                    for d in json.load(fh).get("links", []):
                        l = Link(int(d["discord_channel_id"]), str(d["matrix_room_id"]))
                        if l.discord_channel_id not in self._pinned:
                            self._added[l.discord_channel_id] = l
            except (OSError, ValueError, KeyError, TypeError) as e:
                raise LinkError(f"cannot read the links file {path}: {e}")

    def all(self):
        return list(self._pinned.values()) + list(self._added.values())

    def by_channel(self, channel_id):
        return self._pinned.get(channel_id) or self._added.get(channel_id)

    def by_room(self, room_id):
        return next((l for l in self.all() if l.matrix_room_id == room_id), None)

    def is_pinned(self, channel_id):
        return channel_id in self._pinned

    def add(self, channel_id, room_id):
        if self.by_channel(channel_id):
            raise LinkError("that Discord channel is already bridged")
        return self.set(channel_id, room_id)

    def set(self, channel_id, room_id):
        """Bridge the channel to this room, in place of the room it had. A refusal leaves the old bridge alone."""
        if not isinstance(channel_id, int) or not 10**14 <= channel_id < 10**26:
            raise LinkError("discord_channel_id must be a Discord channel id")
        if not isinstance(room_id, str) or not ROOM.fullmatch(room_id) or len(room_id) > 255:
            raise LinkError("matrix_room_id must look like !room:server (not #alias)")
        if channel_id in self._pinned:
            raise LinkError("that link is set in the bridge's own settings and cannot be changed here")
        holder = self.by_room(room_id)
        if holder and holder.discord_channel_id != channel_id:
            raise LinkError("that Matrix room is already bridged to another channel")
        self._added[channel_id] = Link(channel_id, room_id)
        self._save()
        return self._added[channel_id]

    def remove(self, channel_id):
        if channel_id in self._pinned:
            raise LinkError("that link is set in the bridge's own settings and cannot be removed here")
        if channel_id not in self._added:
            raise LinkError("no such link")
        del self._added[channel_id]
        self._save()

    def _save(self):
        if not self._path:
            return
        d = os.path.dirname(self._path) or "."
        os.makedirs(d, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=d, prefix=".links-")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump({"links": [{"discord_channel_id": l.discord_channel_id, "matrix_room_id": l.matrix_room_id}
                                 for l in self._added.values()]}, fh)
        os.chmod(tmp, 0o600)
        os.replace(tmp, self._path)
