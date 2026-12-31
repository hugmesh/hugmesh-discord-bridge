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
        """(event id, origin) or None."""
        return self.db.execute("SELECT event, origin FROM pair WHERE discord = ? AND channel = ?",
                               (discord_id, channel)).fetchone()

    def by_event(self, room, event_id):
        """(discord message id, origin, matrix sender) or None."""
        return self.db.execute("SELECT discord, origin, sender FROM pair WHERE event = ? AND room = ? UNION ALL "
                               "SELECT discord, 'd', '' FROM file WHERE event = ? AND room = ?",
                               (event_id, room, event_id, room)).fetchone()

    def forget(self, discord_id):
        self.db.execute("DELETE FROM pair WHERE discord = ?", (discord_id,))
        self.db.execute("DELETE FROM file WHERE discord = ?", (discord_id,))
        self.db.commit()
