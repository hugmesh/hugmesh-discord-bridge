#!/usr/bin/env python3
"""Prints the Matrix appservice registration (YAML) for this bridge. Give the homeserver the file;
give the bridge the same tokens.   registration.py <bridge url> <bot localpart> <as_token> <hs_token>"""
import re, sys
url, bot, as_t, hs_t = sys.argv[1:5]
for v in (url, bot, as_t, hs_t):
    if re.search(r"[\s\"']", v):
        sys.exit("refusing a value with whitespace or quotes")
print(f'''id: hugmesh-discord-bridge
url: "{url}"
as_token: "{as_t}"
hs_token: "{hs_t}"
sender_localpart: "{bot}"
rate_limited: false
namespaces:
  users:
    - exclusive: true
      regex: "@discord_[0-9]+:.*"
  aliases: []
  rooms: []''')
