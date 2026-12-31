"""The people on Discord as members of a Matrix room. Someone gets a Matrix user of their own (@discord_<id>) the
first time they write or react in a bridged channel, never before, and needs no account for it. Nobody on Discord is
told or asked anything by this. Without the user namespace in the bridge's registration, the bot speaks for everyone."""
import collections
import dataclasses
import re
import sys
import time

from .files import File

MAX_TAGS = 5                    # people one message can notify
TAG_LIMIT, TAG_WINDOW = 10, 600  # people one Matrix member can notify in this many seconds
SUFFIX = " (Discord)"           # so that nobody on Discord can pass for a member of the mesh
BANNED = object()


@dataclasses.dataclass(frozen=True)
class Person:
    id: int
    name: str
    avatar: str = ""


class People:
    def __init__(self, matrix, bot_user, pairs):
        self.matrix, self.pairs = matrix, pairs
        self.server = bot_user.partition(":")[2]
        self.on = True

    def mxid(self, uid):
        return f"@discord_{uid}:{self.server}"

    def uid(self, mxid):
        m = re.fullmatch(r"@discord_(\d{1,20}):(.+)", mxid, re.ASCII) if isinstance(mxid, str) else None
        return int(m[1]) if m and m[2] == self.server else None

    async def enter(self, room, p):
        """The person's Matrix user, in the room and up to date; None when the bot has to speak for them; BANNED when
        a Matrix moderator has banned them from the room."""
        if not self.on or p is None:
            return None
        me, known = self.mxid(p.id), self.pairs.person(p.id)
        if known is None:
            status, data = await self.matrix.call("POST", "/register", {"type": "m.login.application_service",
                                                  "username": f"discord_{p.id}", "inhibit_login": True}, as_user="")
            if data.get("errcode") == "M_EXCLUSIVE":
                self.on = False
                print("hugmesh-discord-bridge: the registration has no users namespace; the bot speaks for everyone",
                      file=sys.stderr)
                return None
            if status != 200 and data.get("errcode") != "M_USER_IN_USE":
                return None
            known = ("", "")
        if known != (p.name, p.avatar):
            ok, _ = await self.matrix.call("PUT", f"/profile/{me}/displayname", {"displayname": p.name + SUFFIX}, as_user=me)
            if p.avatar and p.avatar != known[1]:
                mxc = await self.matrix.copy_in(File("avatar.png", p.avatar, mimetype="image/png"))
                if mxc:
                    await self.matrix.call("PUT", f"/profile/{me}/avatar_url", {"avatar_url": mxc}, as_user=me)
            if ok == 200:
                self.pairs.set_person(p.id, p.name, p.avatar)
        if self.pairs.in_room(p.id, room):
            return me
        how = await self.matrix.bring(room, me)
        if how == "ok":
            self.pairs.set_room(p.id, room)
            return me
        return BANNED if how == "banned" else None

    async def leave(self, uid, room):
        self.pairs.left(uid, room)
        await self.matrix.leave(room, self.mxid(uid))

    async def empty(self, room):
        """The room is not bridged any more: everyone from Discord leaves it."""
        for uid in self.pairs.people_in(room):
            await self.leave(uid, room)


class Tags:
    """Turns the names in a Matrix message into Discord tags, and decides who is notified. Only someone named in the
    message is, and never more than the limits allow; the rest of the tags are shown without a notification."""
    def __init__(self, people, clock=time.monotonic):
        self.people, self.clock, self.used = people, clock, collections.defaultdict(collections.deque)

    def find(self, body, content, members):
        """(text, ids of the people named). members: [(id, username, shown name)] of the channel."""
        named, shown = [], {m[0]: m[2] for m in members}
        mentions = content.get("m.mentions")
        wanted = mentions.get("user_ids") if isinstance(mentions, dict) else None
        names = [(uid, shown.get(uid) or (self.people.pairs.person(uid) or ("",))[0])
                 for uid in map(self.people.uid, wanted if isinstance(wanted, list) else ()) if uid]
        pairs = [(n + SUFFIX, uid, "@?") for uid, n in names if n]
        pairs += [(n, uid, "@") for uid, user, display in members for n in (user, display) if n]
        for name, uid, at in sorted(pairs, key=lambda x: -len(x[0])):
            body, hits = re.subn(rf"(?<![\w@<]){at}{re.escape(name)}(?!\w)", f"<@{uid}>", body, flags=re.I)
            if hits and uid not in named:
                named.append(uid)
        return body, named

    def notify(self, sender, ids):
        q, now = self.used[sender], self.clock()
        while q and q[0] < now - TAG_WINDOW:
            q.popleft()
        out = ids[:max(0, min(MAX_TAGS, TAG_LIMIT - len(q)))]
        q.extend([now] * len(out))
        if len(self.used) > 5000:
            self.used.clear()
        return out
