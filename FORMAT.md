# File format

Plain text files (UTF-8), one file per topic or document. Only the server writes them.
When saving, it checks every rule below and reads the file back at once to make sure nothing was lost.

## Folders

All of these are inside `memory/` in your data folder.

| Folder | Content |
|---|---|
| `me/<area>/` | about the owner: preferences, devices, personal, health and further locked areas |
| `projects/<name>/` | everything about one project |
| `knowledge/` | things learned that belong to no project, the area is called `knowledge` |
| `archive/` | old things, not searched |

## Id

`area/name`, for example `homeserver/port`. Lower-case letters, digits and hyphens.
It stays the same forever, even if the content changes. The part before the first `/` is the area, and read
permissions depend on it. A certain version is written `homeserver/port@3`, a section of a document
`gardenplanner/concept#costs`.

## Topic file with entries

```
---
type: topic
id: homeserver/network
title: Network
statement: How to reach the home server
aliases: Wi-Fi, LAN, VPN
---

## homeserver/access
statement: From the laptop, ssh homeserver opens the home server.
kind: fact
source: checked
date: 2026-03-02
version: 2
state: valid
proof: ssh homeserver hostname -> homeserver
origin: inbox/2026-03-02-laptop-0a1b2c3d

Free text, if needed. No line may start with "## ".
```

| Field | Required | Meaning |
|---|---|---|
| `statement` | yes | one sentence, at most 300 characters, understandable on its own |
| `kind` | yes | `fact` or `decision` |
| `source` | yes | `checked` (with proof), `owner`, `web`, `guess` |
| `date` | yes | when it was observed or decided |
| `version` | – | goes up with every change, 1 if missing |
| `state` | – | `valid`, `disputed` or `invalid` (never found by the search), `valid` if missing |
| `proof` | for `checked` | a command with its result, a file or a link |
| `origin` | – | the report it came from, set by the server |
| `also` | – | other words for the same thing, for example `bike` for "bicycle", helps the search |
| `counter_statement`, `counter_source`, `counter_date` | only for `disputed` | the version that contradicts it |

## Document

For longer texts that are read in one piece. Same fields, but at the top of the file:

```
---
type: document
title: Principle
id: gardenplanner/principle
statement: The garden planner starts with vegetables.
kind: decision
source: owner
date: 2026-03-12
version: 1
state: valid
---

## Reasons
...
```

The status of a project is a document with the id `<project>/status` and the extra field
`status`: `idea`, `active`, `waiting`, `parked` or `done`.

Every section (`##` and `###`) can be found and read on its own.

The server stores documents word for word, without a model. A change always replaces the whole document, and only
with proof at least as good as before. Agents with web access cannot write documents.

## Search

The database is built from the text files and may be deleted at any time. The search looks for words, for parts of
words (for compound words) and for meaning. All of it runs on your own server.
