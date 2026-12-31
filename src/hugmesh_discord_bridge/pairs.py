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
        self.db.commit()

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
        return self.db.execute("SELECT discord, origin, sender FROM pair WHERE event = ? AND room = ?",
                               (event_id, room)).fetchone()

    def forget(self, discord_id):
        self.db.execute("DELETE FROM pair WHERE discord = ?", (discord_id,))
        self.db.commit()
