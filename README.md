# hugmesh-discord-bridge

A Discord bot that relays one Discord channel to one Matrix room, so people on both sides can talk.
Every relayed message says who spoke and where:

- on Matrix: `[Discord · #general on My Server] usiia: hello`
- on Discord: `**@magus:example.org** (Matrix · Lounge): hello`

Image: `ghcr.io/hugmesh/hugmesh-discord-bridge` (amd64, arm64; signed and attested).

## Status

Early. Done: settings validation (fails closed), message formats, the relay (Discord to Matrix as the
bridge's appservice user, Matrix to Discord from appservice transactions, no echo of its own messages,
replayed transactions ignored, `@everyone` defanged), the image and its release pipeline, all with unit
tests. **Not live-tested** against a real Discord server and homeserver yet. **Not done:** per-user
Matrix ghosts (messages are posted by the bridge user, with the speaker named in the text), edits and
replies, and the admin side. Tracked in hugmesh/hugmesh-generator#1669.

Register it with the homeserver: `python3 scripts/registration.py <bridge url> <bot localpart> <as_token> <hs_token>`.

## Who may bridge a server

Adding a Discord server to a Matrix room is a moderator-and-above action, done from the domain's
web UI or Studio (not from this repository). This service only acts on links it is configured with.

## Settings

Secrets also read from `<NAME>_FILE`.

| Variable | Meaning |
| --- | --- |
| `BRIDGE_DISCORD_TOKEN` | the bot token (required) |
| `BRIDGE_MATRIX_HOMESERVER` | homeserver URL (required) |
| `BRIDGE_MATRIX_AS_TOKEN` | the Matrix appservice token (required) |
| `BRIDGE_MATRIX_HS_TOKEN` | the token the homeserver presents to the bridge (required) |
| `BRIDGE_MATRIX_BOT_USER` | the bridge's Matrix user, `@name:server` (required) |
| `BRIDGE_LINKS` | comma-separated `<discord channel id>=<!matrix room id>` |
| `BRIDGE_PORT` | health port, default 8080 (`/healthz`) |

The bot needs the Message Content intent. Matrix users can never ping `@everyone`/`@here` on Discord.

    python3 -m unittest discover -s tests
    python3 -m unittest discover -s tests
