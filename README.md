# hugmesh-discord-bridge

A Discord bot that relays one Discord channel to one Matrix room, so people on both sides can talk.
Every relayed message says who spoke and where:

- on Matrix: `[Discord · #general on My Server] usiia: hello`
- on Discord: `**@magus:example.org** (Matrix · Lounge): hello`

Image: `ghcr.io/hugmesh/hugmesh-discord-bridge` (amd64, arm64; signed and attested).

## Status

Early. Done: settings validation (fails closed), the message formats with their tests, the image and
its release pipeline. **Not done yet:** the relaying itself (Discord gateway to Matrix appservice and
back), user ghosts, and the admin side. Tracked in hugmesh/hugmesh-generator#1669.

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
| `BRIDGE_LINKS` | comma-separated `<discord channel id>=<!matrix room id>` |
| `BRIDGE_PORT` | health port, default 8080 (`/healthz`) |

The bot needs the Message Content intent. Matrix users can never ping `@everyone`/`@here` on Discord.

    python3 -m unittest discover -s tests
