import os, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from hugmesh_discord_bridge import relay


class T(unittest.TestCase):
    def test_discord_to_matrix_names_who_and_where(self):
        e = relay.discord_to_matrix("usiia", "general", "My Server", "hi")
        self.assertEqual(e["body"], "[Discord · #general on My Server] usiia: hi")
        self.assertIn("<strong>usiia</strong>", e["formatted_body"])
        self.assertIn("Discord · #general on My Server", e["formatted_body"])

    def test_html_is_escaped(self):
        e = relay.discord_to_matrix("<b>x</b>", "c", "s", "<script>alert(1)</script>")
        self.assertNotIn("<script>", e["formatted_body"])
        self.assertNotIn("<b>x</b>", e["formatted_body"])

    def test_matrix_to_discord_names_who_and_where(self):
        self.assertEqual(relay.matrix_to_discord("@magus:example.org", "Lounge", "hello"),
                         "**@magus:example.org** (Matrix · Lounge): hello")

    def test_no_mass_pings(self):
        out = relay.matrix_to_discord("a", "r", "@everyone and @here")
        self.assertNotIn("@everyone", out)
        self.assertNotIn("@here", out)

    def test_length_capped(self):
        self.assertLessEqual(len(relay.matrix_to_discord("a", "r", "x" * 5000)), 2000)

    def test_newline_in_name_cannot_forge_a_second_speaker(self):
        out = relay.matrix_to_discord("evil\n**admin**", "r", "t")
        self.assertNotIn("\n", out.split(":")[0])


if __name__ == "__main__":
    unittest.main()
