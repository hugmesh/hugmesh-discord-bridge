"""Entry point. Relaying is the next slice: today this validates its settings, serves /healthz
and, once logged in, reports which linked channels it can see."""
import http.server
import sys
import threading

from . import config


class _Health(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        ok = self.path == "/healthz"
        self.send_response(200 if ok else 404)
        self.end_headers()
        if ok:
            self.wfile.write(b"ok")

    def log_message(self, *a):
        pass


def main():
    try:
        s = config.load()
    except config.ConfigError as e:
        print(f"hugmesh-discord-bridge: {e}", file=sys.stderr)
        return 1
    srv = http.server.ThreadingHTTPServer(("0.0.0.0", s.listen_port), _Health)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    import discord  # imported late so a config error never needs the library
    intents = discord.Intents.default()
    intents.message_content = True
    client = discord.Client(intents=intents)

    @client.event
    async def on_ready():
        seen = [l.discord_channel_id for l in s.links if client.get_channel(l.discord_channel_id)]
        print(f"hugmesh-discord-bridge: logged in; {len(seen)}/{len(s.links)} linked channels visible")

    client.run(s.discord_token, log_handler=None)
    return 0


if __name__ == "__main__":
    sys.exit(main())
