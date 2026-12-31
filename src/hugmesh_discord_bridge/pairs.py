"""Which Discord message and which Matrix event are the same message, so an edit, a deletion or a reply reaches its
twin. Keeps ids and the Matrix sender only, never what was said, and only the newest MAX pairs."""
import sqlite3

MAX = 50_000


class Pairs:
    def __init__(self, path=None):
        self.db = sqlite3.connect(path or ":memory:")
        # origin: 'd' = written on Discord, 'm' = written on Matrix
        self.db.execute("CREATE TABLE IF NOT EXISTS pair (n INTEGER PRIMARY KEY AUTOINCREMENT, channel INTEGER, "
                        "discord INTEGER, room TEXT, event TEXT, origin TEXT, sender TEXT)")
        self.db.execute("CREATE UNIQUE INDEX IF NOT EXISTS pair_discord ON pair (discord)")
        self.db.execute("CREATE UNIQUE INDEX IF NOT EXISTS pair_event ON pair (event)")
        # The files of a Discord message are Matrix events of their own, next to the one with its words.
        self.db.execute("CREATE TABLE IF NOT EXISTS file (n INTEGER PRIMARY KEY AUTOINCREMENT, channel INTEGER, "
                        "discord INTEGER, room TEXT, event TEXT UNIQUE)")
        self.db.execute("CREATE INDEX IF NOT EXISTS file_discord ON file (discord)")
        self.db.commit()

        # Who has a Matrix user, the rooms it is in, and reactions, which can be taken back.
        self.db.execute("CREATE TABLE IF NOT EXISTS announced (channel INTEGER PRIMARY KEY, at REAL)")
        self.db.execute("CREATE TABLE IF NOT EXISTS person (discord INTEGER PRIMARY KEY, name TEXT, avatar TEXT)")
        self.db.execute("CREATE TABLE IF NOT EXISTS person_room (discord INTEGER, room TEXT, PRIMARY KEY (discord, room))")
        self.db.execute("CREATE TABLE IF NOT EXISTS reaction (n INTEGER PRIMARY KEY AUTOINCREMENT, discord INTEGER, "
                        "room TEXT, event TEXT UNIQUE, emoji TEXT, origin TEXT, who TEXT)")
        self.db.commit()

    def announced(self, channel):
        """When the bot last posted a moderator's announcement in the channel (0: never)."""
        return (self.db.execute("SELECT at FROM announced WHERE channel = ?", (channel,)).fetchone() or (0,))[0]

    def announce(self, channel, at):
        self._write("INSERT OR REPLACE INTO announced VALUES (?,?)", channel, at)

    def _write(self, sql, *args):
        cur = self.db.execute(sql, args)
        self.db.commit()
        return cur

    def person(self, uid):
        """(name, avatar address) as last given to the homeserver, or None."""
        return self.db.execute("SELECT name, avatar FROM person WHERE discord = ?", (uid,)).fetchone()

    def set_person(self, uid, name, avatar):
        self._write("INSERT OR REPLACE INTO person VALUES (?,?,?)", uid, name, avatar)

    def in_room(self, uid, room):
        return bool(self.db.execute("SELECT 1 FROM person_room WHERE discord = ? AND room = ?", (uid, room)).fetchone())

    def set_room(self, uid, room):
        self._write("INSERT OR IGNORE INTO person_room VALUES (?,?)", uid, room)

    def left(self, uid, room):
        self._write("DELETE FROM person_room WHERE discord = ? AND room = ?", uid, room)

    def people_in(self, room):
        return [u for u, in self.db.execute("SELECT discord FROM person_room WHERE room = ?", (room,))]

    def add_reaction(self, discord_id, room, event_id, emoji, origin, who):
        cur = self._write("INSERT OR REPLACE INTO reaction (discord, room, event, emoji, origin, who) VALUES (?,?,?,?,?,?)",
                          discord_id, room, event_id, emoji, origin, str(who))
        self._write("DELETE FROM reaction WHERE n <= ?", cur.lastrowid - MAX)

    def reaction(self, room, event_id):
        """(discord message id, emoji, origin) or None."""
        return self.db.execute("SELECT discord, emoji, origin FROM reaction WHERE room = ? AND event = ?",
                               (room, event_id)).fetchone()

    def reactions(self, discord_id, emoji, origin, who=None):
        """The Matrix events of the reactions with this emoji from one side, or of one person."""
        return [e for e, w in self.db.execute("SELECT event, who FROM reaction WHERE discord = ? AND emoji = ? AND origin = ?",
                                              (discord_id, emoji, origin)) if who is None or w == str(who)]

    def forget_reaction(self, event_id):
        self._write("DELETE FROM reaction WHERE event = ?", event_id)

    def add_file(self, channel, discord_id, room, event_id):
        cur = self.db.execute("INSERT OR REPLACE INTO file (channel, discord, room, event) VALUES (?,?,?,?)",
                              (channel, discord_id, room, event_id))
        self.db.execute("DELETE FROM file WHERE n <= ?", (cur.lastrowid - MAX,))
        self.db.commit()

    def files(self, discord_id):
        """The Matrix events that carry this Discord message's files."""
        return [e for e, in self.db.execute("SELECT event FROM file WHERE discord = ? ORDER BY n", (discord_id,))]

    def add(self, channel, discord_id, room, event_id, origin, sender=""):
        cur = self.db.execute("INSERT OR REPLACE INTO pair (channel, discord, room, event, origin, sender) "
                              "VALUES (?,?,?,?,?,?)", (channel, discord_id, room, event_id, origin, sender))
        self.db.execute("DELETE FROM pair WHERE n <= ?", (cur.lastrowid - MAX,))
        self.db.commit()

    def by_discord(self, channel, discord_id):
        """(event id, origin, matrix sender) or None."""
        return self.db.execute("SELECT event, origin, sender FROM pair WHERE discord = ? AND channel = ?",
                               (discord_id, channel)).fetchone()

    def by_event(self, room, event_id):
        """(discord message id, origin, matrix sender) or None."""
        return self.db.execute("SELECT discord, origin, sender FROM pair WHERE event = ? AND room = ? UNION ALL "
                               "SELECT discord, 'd', '' FROM file WHERE event = ? AND room = ?",
                               (event_id, room, event_id, room)).fetchone()

    def forget(self, discord_id):
        self.db.execute("DELETE FROM pair WHERE discord = ?", (discord_id,))
        self.db.execute("DELETE FROM file WHERE discord = ?", (discord_id,))
        self.db.execute("DELETE FROM reaction WHERE discord = ?", (discord_id,))
        self.db.commit()
