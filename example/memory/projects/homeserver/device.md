---
type: topic
id: homeserver/device
title: Device
statement: Device
---

## homeserver/memory
statement: The home server has 8 GB of RAM.
kind: fact
source: checked
date: 2026-03-02
version: 1
state: valid
proof: free -h -> 8 GB

## homeserver/disk
statement: The home server has a 500 GB SSD.
kind: fact
source: checked
date: 2026-03-02
version: 1
state: valid
proof: lsblk -> 500G

## homeserver/system
statement: The home server runs Debian 13.
kind: fact
source: checked
date: 2026-03-02
version: 1
state: valid
proof: cat /etc/os-release -> 13

## homeserver/power
statement: The home server uses about 6 watts when idle.
kind: fact
source: guess
date: 2026-02-10
version: 1
state: disputed
counter_statement: The home server uses about 11 watts when idle.
counter_source: web
counter_date: 2026-02-12

## homeserver/fan
statement: The old fan of the home server was rated at 25 decibels by its maker.
kind: fact
source: web
date: 2026-02-11
version: 1
state: invalid
proof: https://example.org/fan
