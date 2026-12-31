import os, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from hugmesh_discord_bridge import config, links, pairs, relay


class T(unittest.TestCase):
    def test_survives_a_restart_and_is_bound_to_its_room_and_channel(self):
        with tempfile.TemporaryDirectory() as d:
            f = os.path.join(d, "m.db")
            p = pairs.Pairs(f); p.add(1, 10, "!r", "$e", "m", "@a:b"); p.db.close()
            p = pairs.Pairs(f)
            self.assertEqual(p.by_discord(1, 10), ("$e", "m", "@a:b"))
            self.assertEqual(p.by_event("!r", "$e"), (10, "m", "@a:b"))
            self.assertIsNone(p.by_event("!other", "$e")); self.assertIsNone(p.by_discord(2, 10))
            p.db.close()

    def test_keeps_only_the_newest(self):
        old, pairs.MAX = pairs.MAX, 3
        try:
            p = pairs.Pairs()
            for i in range(1, 6): p.add(1, i, "!r", f"${i}", "d")
            self.assertIsNone(p.by_discord(1, 2)); self.assertIsNotNone(p.by_discord(1, 3))
        finally: pairs.MAX = old

    def test_room_ids_with_and_without_a_server(self):
        for r in ("!abc:example.org", "!31hneApxJ_1o-63DmFrpeqnkFfWppnzWso1JvH3ogLM"):
            self.assertEqual(links.LinkStore().add(123456789012345678, r).matrix_room_id, r)
        for r in ("#general:example.org", "!a b:c", "", None):
            with self.assertRaises(links.LinkError): links.LinkStore().add(123456789012345678, r)

    def test_names_cannot_style_or_ping(self):
        t = relay.matrix_to_discord("**Boss** @everyone", "R", "hi")
        self.assertIn("\\*\\*Boss\\*\\*", t); self.assertNotIn("@everyone", t)


if __name__ == "__main__":
    unittest.main()
