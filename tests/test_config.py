import os, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from hugmesh_discord_bridge import config

BASE = {"BRIDGE_DISCORD_TOKEN": "t", "BRIDGE_MATRIX_HOMESERVER": "http://hs:8008/", "BRIDGE_MATRIX_AS_TOKEN": "a",
        "BRIDGE_MATRIX_HS_TOKEN": "h", "BRIDGE_MATRIX_BOT_USER": "@bridge:example.org"}


class T(unittest.TestCase):
    def test_ok(self):
        s = config.load({**BASE, "BRIDGE_LINKS": "123456789012345678=!room:example.org"})
        self.assertEqual(s.matrix_homeserver, "http://hs:8008")
        self.assertEqual(s.links[0].discord_channel_id, 123456789012345678)
        self.assertEqual(s.listen_port, 8080)

    def test_refuses(self):
        for bad, name in [({"BRIDGE_DISCORD_TOKEN": ""}, "DISCORD_TOKEN"),
                          ({"BRIDGE_MATRIX_HOMESERVER": "ftp://x"}, "MATRIX_HOMESERVER"),
                          ({"BRIDGE_LINKS": "nope"}, "LINKS"),
                          ({"BRIDGE_LINKS": "123456789012345678=!a:b,123456789012345678=!c:d"}, "twice"),
                          ({"BRIDGE_PORT": "0"}, "PORT"), ({"BRIDGE_MATRIX_BOT_USER": "bridge"}, "MATRIX_BOT_USER"), ({"BRIDGE_MATRIX_HS_TOKEN": ""}, "MATRIX_HS_TOKEN")]:
            with self.assertRaises(config.ConfigError, msg=name) as c:
                config.load({**BASE, **bad})
            self.assertIn(name, str(c.exception))

    def test_secret_from_file(self):
        with tempfile.NamedTemporaryFile("w", delete=False) as f:
            f.write("filetoken\n")
        env = {**BASE, "BRIDGE_DISCORD_TOKEN_FILE": f.name}
        del env["BRIDGE_DISCORD_TOKEN"]
        self.assertEqual(config.load(env).discord_token, "filetoken")
        os.unlink(f.name)

    def test_missing_file_refused(self):
        with self.assertRaises(config.ConfigError):
            config.load({**BASE, "BRIDGE_DISCORD_TOKEN_FILE": "/nonexistent"})

    def test_idles_without_a_token_only_when_told_to(self):
        for t in ("", "REPLACE_WITH_DISCORD_BOT_TOKEN"):
            with self.assertRaises(config.ConfigError):
                config.load({**BASE, "BRIDGE_DISCORD_TOKEN": t})
            self.assertEqual(config.load({**BASE, "BRIDGE_DISCORD_TOKEN": t, "BRIDGE_IDLE_WITHOUT_TOKEN": "true"}).discord_token, "")

    def test_own_name_may_be_left_to_the_homeserver(self):
        self.assertEqual(config.load({**BASE, "BRIDGE_MATRIX_BOT_USER": ""}).matrix_bot_user, "")


if __name__ == "__main__":
    unittest.main()
