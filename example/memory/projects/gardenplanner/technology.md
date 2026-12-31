---
type: topic
id: gardenplanner/technology
title: Technology
statement: Technology
---

## gardenplanner/language
statement: The garden planner is written in Python with Flask.
kind: fact
source: checked
date: 2026-03-10
version: 1
state: valid
proof: requirements.txt: flask

## gardenplanner/database
statement: The garden planner stores beds and plants in SQLite.
kind: fact
source: checked
date: 2026-03-10
version: 1
state: valid
proof: app.py: sqlite3.connect
