---
type: topic
id: homeserver/services
title: Services
statement: Services
---

## homeserver/music-port
statement: The music service on the home server listens on port 4533.
kind: fact
source: checked
date: 2026-03-04
version: 1
state: valid
proof: ss -ltn -> 4533

## homeserver/backup-time
statement: The home server should back up every night at 3 am, on Sundays also to the external drive.
kind: decision
source: owner
date: 2026-03-05
version: 1
state: valid
proof: Alex: at three at night, on sundays to the external one too
