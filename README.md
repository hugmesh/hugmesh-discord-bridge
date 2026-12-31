# hugmesh-discord-bridge

A Discord bot that relays one Discord channel to one Matrix room, so people on both sides can talk.
Every relayed message says who spoke and where:

- on Matrix: `[Discord · #general on My Server] usiia: hello`
- on Discord: `**Alice (@alice:example.org)** (Matrix · Lounge): hello`

Image: `ghcr.io/hugmesh/hugmesh-discord-bridge` (amd64, arm64; signed and attested).

## Status

Done: messages, edits, deletions and replies both ways; pictures, videos, other files and stickers both ways; the bot
entering bridged rooms; managing bridges at run time; the image and its release pipeline. CI runs the image
against a real homeserver, with a stand-in for Discord. **Not live-tested** against Discord itself yet.

## People on Discord

Someone who writes or reacts in a bridged channel appears in the Matrix room under their own name and picture, as
`@discord_<id>`. They need no account, and are not asked or told anything. Members of the room can answer them, react
to them, and tag them (`@name`, also for people who have not written yet). This needs the `users` namespace that
`scripts/registration.py` prints; with an older registration the bot speaks for everyone, with names in the text.

The bridge does not pester anyone:

- it sends no private messages, and never notifies `@everyone`, `@here` or a role;
- only someone named in a message is notified: at most 5 people per message, and 10 in ten minutes per sender.
  Answers, edits and reactions notify nobody;
- a moderator's announcement, such as an offer to join the mesh, is posted at most once a day in a channel;
- a ban in the Matrix room also stops that person's messages from Discord.

What it does not do:

- **Encrypted rooms:** the bot cannot read them, so nothing said there reaches Discord. The admin API says so.
- **Large files:** up to 20 MB are copied from Discord to Matrix and up to 10 MB the other way. A larger one from
  Discord becomes a link, and one from Matrix is named (`[sent a video: party.mp4]`). The bot needs the
  **Attach Files** permission on Discord.
- **Drawings (SVG)** go to Discord as the picture that came with them (`info.thumbnail_url`); Discord shows no SVG.
- **Moving PNG pictures** go to Discord as a GIF, because Discord shows only their first picture.
- **Animated Lottie stickers** (Discord's own packs) are named, because they are scripts and not pictures.
- **Deleting for the other side:** deleting removes the copy of a message only from where the message was
  written. A Matrix moderator cannot delete a Discord member's message, or the other way round.

Register it with the homeserver: `python3 scripts/registration.py <bridge url> <bot localpart> <as_token> <hs_token>`.
With tuwunel, put the output in a file in its `appservice_dir`.

## Who may bridge a server

Adding a Discord server to a Matrix room is a moderator-and-above action, done from the domain's
web UI or Studio (not from this repository). This service only acts on links it is configured with.

## Roles and channel settings

Moderators can give and take roles, and set a channel's name, topic and slow mode, from the domain's web UI. The bot
needs **Manage Roles** and **Manage Channels** on Discord for that; the page has the link that asks the server's owner.

An administrator can also invite one person: `GET /admin/v1/users/{id}` shows a Discord account's public name and picture,
and `POST /admin/v1/users/{id}/message` writes one personal message. There is no call that writes to several people, and
the admin BFF allows one message per person.
Discord keeps the bot below its own highest role, only a mesh administrator changes roles that have power over others,
and every change is in the server's audit log with the name of the person who made it. Nobody gets a message about it.

## Settings

Secrets also read from `<NAME>_FILE`.

| Variable | Meaning |
| --- | --- |
| `BRIDGE_DISCORD_TOKEN` | the bot token (required, unless `BRIDGE_IDLE_WITHOUT_TOKEN=true`: then the bridge waits, answering its admin API, until it is restarted with one) |
| `BRIDGE_MATRIX_HOMESERVER` | homeserver URL (required) |
| `BRIDGE_MATRIX_AS_TOKEN` | the Matrix appservice token (required) |
| `BRIDGE_MATRIX_HS_TOKEN` | the token the homeserver presents to the bridge (required) |
| `BRIDGE_MATRIX_BOT_USER` | the bridge's Matrix user, `@name:server`; asked from the homeserver when blank |
| `BRIDGE_LINKS` | comma-separated `<discord channel id>=<!matrix room id>` |
| `BRIDGE_ADMIN_TOKEN` | turns on the admin API (24+ characters); without it the API answers 403 to everyone |
| `BRIDGE_STATE_FILE` | where links added through the API are kept (survive a restart). `messages.db` beside it pairs message ids, never text, so edits and deletions still work after a restart; links from `BRIDGE_LINKS` are pinned and cannot be removed through the API |
| `BRIDGE_PORT` | health port, default 8080 (`/healthz`) |

The bot needs the Message Content intent. Two more are optional: Server Members (tag people who have not written yet, and list them) and Presence (show who is online and on which device). Without them those parts are left out. Matrix users can never ping `@everyone`/`@here` on Discord.

    python3 -m unittest discover -s tests
    tests/live/run.sh <image>      # needs docker; the image against a real homeserver

## Managing bridges at run time

With `BRIDGE_ADMIN_TOKEN` set, the bridge serves a small API on its port, for the moderator page's backend (send
`Authorization: Bearer <token>`):

| call | what it does |
| --- | --- |
| `GET /admin/v1/servers` | the Discord servers the bot is in, with their text channels, and `invite_url`: Discord's page for adding the bot to a server (View Channels, Send Messages, Read Message History only; `null` until the bot has signed in) |
| `GET /admin/v1/servers/{server_id}/members/{user_id}` | `{"member": true}` when that person is in that server now (asked from Discord each time; someone who has not accepted the server's rules yet is not). 404 when the bot is not in the server, 502 when Discord did not answer |
| `POST /admin/v1/messages` `{discord_channel_id, text}` | post one message as the bot, for example the mesh's join link. It pings nobody |
| `GET /admin/v1/links` | every bridge: channel, server, Matrix room, whether it is pinned, `bot_user`, and `room_state`: `ok`, `invite` (invite `bot_user` to the room; it then enters by itself), `encrypted` or `unreachable` |
| `POST /admin/v1/links` `{discord_channel_id, matrix_room_id}` | add a bridge. 422 when the bot cannot see the channel, 409 when either side is already bridged |
| `PUT /admin/v1/links/{discord_channel_id}` `{matrix_room_id}` | bridge the channel to this room, in place of the one it had. A refusal leaves the old bridge as it was |
| `GET /admin/v1/rooms` | the Matrix rooms a page can offer: `id`, `name`, `alias`, `joined`. These are the rooms the bot is in and the public ones; a private room the bot is not in is never listed. 502 when the homeserver did not answer |
| `DELETE /admin/v1/links/{discord_channel_id}` | remove a bridge (not a pinned one) |

One channel bridges to one room and the other way round, so a message never fans out or loops. Several servers and
several channels per server can each have their own bridge.
