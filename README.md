# Second Thoughts.

**Your AI has a second brain. Mine has second thoughts.**

A shared memory for your AI agents that checks before it remembers. Every agent reads from the same memory and reports
what is new. A sorter decides what happens with each report, and fixed rules, not the model, decide who may overwrite what.

Second Thoughts is a small Python server that speaks [MCP](https://modelcontextprotocol.io). The memory is a folder of
plain text files under git. Search runs on your own machine.

![The web view: two agents disagree about a departure time, and you pick the right one](docs/images/overview.png)

**Look around first:** the web view with made-up data runs without any setup in `docs/demo/index.html`, or as a real
server with `python -m website.demo` after step 1.

## How it works

```mermaid
flowchart LR
    A[Agent on your laptop] -- "status, search, read" --> S
    B[Scheduled agent] -- report --> S
    W[Agent with web access] -- report --> S
    U[You, in the browser] -- settle disputes --> S
    subgraph machine [Your machine, private network only]
        S[MCP server<br>checks key and read rights] --> I[Inbox<br>unchecked reports]
        I --> R[Sorter]
        R -- report and similar entries --> M[(Model<br>via claude -p)]
        M -- how they relate --> R
        R --> C{Fixed ranking<br>in code}
        C -- wins --> V[(Memory<br>text files + git)]
        C -- unclear --> X[Marked as disputed,<br>both versions kept]
        X --> V
        V --> S
    end
    V -. optional .-> G[(Private git backup)]
```

- **Entry:** one sentence that can be replaced on its own. **Document:** longer text, stored word for word.
- Each report leads to exactly one git commit, so a single change can be undone later.
- Before anything is overwritten, a second, independent question to the model has to confirm it.
- When the inbox is empty, the sorter compares entries with documents and marks passages that are out of date.

The file format is described in [FORMAT.md](FORMAT.md). [example/](example) holds a small made-up memory.

## Why not just a text file?

If you only have a handful of notes on one device, a text file is all you need. Second Thoughts adds three things:

- **Private stays private.** A file shows everything to everyone who opens it. Here you lock areas, and agents without your
  permission cannot find or open what is in them.
- **One memory, all your devices.** Tell the agent on one device. Usually within a minute, the agents on your other
  devices can look it up too.
- **Take back one thing.** Every change is saved on its own. You can undo a single one, and the rest stays as it is. If
  something newer sits in the same spot of the file, undo that first.

## Requirements

- Linux with systemd (for the service), git
- Python 3.12 or newer
- About 1 GB of memory and 1.5 GB of free disk space. The search model takes about 615 MB of it and is downloaded on
  the first start.
- For the sorter: [Claude Code](https://claude.com/claude-code), installed and signed in as the same user. Without it,
  set `SECOND_THOUGHTS_SORTER=off`: reports then wait in the inbox, project status and whole documents still work.

## Quick start

**1. Get the code, install, test**

```bash
git clone https://github.com/flocode-cloude/second-thoughts ~/second-thoughts
cd ~/second-thoughts
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest -q
```

On Debian and Ubuntu, `python3 -m venv` needs the package `python3-venv`. With [uv](https://docs.astral.sh/uv/) you do
not need it: replace the third and fourth line with `uv venv .venv` and `uv pip install -p .venv -r requirements-dev.txt`.

**2. Settings and data folder**

```bash
cp second-thoughts.env.example second-thoughts.env
mkdir -p -m 700 ~/second-thoughts-data
git init -q -b main ~/second-thoughts-data
git -C ~/second-thoughts-data config user.name second-thoughts
git -C ~/second-thoughts-data config user.email second-thoughts@localhost
```

Open `second-thoughts.env` and set your name in `SECOND_THOUGHTS_OWNER`. If you want more locked areas than `health` and
`personal`, add them to `SECOND_THOUGHTS_LOCKED`. All fields are explained in the file.

**3. Create keys**

```bash
.venv/bin/python -m second_thoughts.keys add laptop --full --owner   # where you write yourself: may read everything
.venv/bin/python -m second_thoughts.keys add agent                   # normal agent: locked areas stay hidden
.venv/bin/python -m second_thoughts.keys add research --web          # agent with web access
.venv/bin/python -m second_thoughts.keys list
```

Each key is shown once. Only its fingerprint is stored. `revoke <name>` takes a key back immediately.

**4. Start**

```bash
.venv/bin/python -m second_thoughts.server
```

The first start downloads the search model into `models/` and only then opens the port. Stop with Ctrl+C.

To keep it running, install it as a user service:

```bash
mkdir -p ~/.config/systemd/user
cp deploy/second-thoughts.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now second-thoughts
loginctl enable-linger "$USER"
systemctl --user status second-thoughts --no-pager
```

`journalctl --user -u second-thoughts -n 30` shows the log. It names keys, commands and report numbers, not contents.

## Connect Claude Code

```bash
claude mcp add --scope user --transport http second-thoughts http://127.0.0.1:8710/mcp --header "Authorization: Bearer YOUR-KEY"
claude mcp list
```

From another device, use the private address from `SECOND_THOUGHTS_ADDRESS` instead of `127.0.0.1`. Any other MCP client
that supports streamable HTTP and custom headers works the same way.

Tell your agents when to use it, for example in `CLAUDE.md`:

```markdown
## Second Thoughts
- Start: when I name a project, call status(project) first.
- Before asking me about earlier decisions, call search.
- End: report what is new with report, one thing at a time.
- Always attach proof: a command with its result, a file or a link.
- Quote me only with words I really said.
- Never report passwords or keys.
```

## The four commands

| Command | What it does |
|---|---|
| `status(project)` | Current status of a project. Without a name: all projects and everything that is disputed |
| `search(query, area)` | Searches words, parts of words and meaning, at most 5 hits |
| `read(id, section)` | Reads one entry, or one section of a document |
| `report(text, area, proof, quote, replaces, observed_on)` | Reports something new. `quote` is something you literally said |

Some reports skip the model and take effect at once: a new project (`New project: <name>`, only with a quote from you),
a new project status, whole documents (`New document: <title>`), and your own `no longer true`.

Agents may report in any language, entries keep the language of the report. The search model was made for English and
German. For other languages, choose another one in `second_thoughts/search.py`.

## Who wins

| Source | Meaning | Rank |
|---|---|---|
| `checked` | command with its result, or a file, given as proof | 4 |
| `owner` | you said it, through a key with `--owner` | 3 |
| `web` | comes with a link, or from an agent with web access | 2 |
| `guess` | no proof | 1 |

- **Facts:** the better source wins. At equal rank, the newer observation wins.
- **Decisions** (including preferences): only you can change them.
- If a weaker source contradicts a stronger one, the old version stays and the entry is marked as disputed. Web
  content that is too weak is dropped.
- You settle disputes in the browser. That answer beats even checked facts.

## Web view

`http://127.0.0.1:8710/` shows reports, contents, usage and disputes. Agent keys do not open it. Each browser signs in
once with a code:

```bash
.venv/bin/python -m second_thoughts.web code              # valid for 10 minutes, once, five attempts
.venv/bin/python -m second_thoughts.web devices           # signed-in browsers
.venv/bin/python -m second_thoughts.web sign-out <name>   # takes effect immediately
```

Of locked areas, the page only shows the number of entries.

![Usage: which entries agents open, which are only found, and which nobody needed so far](docs/images/usage.png)

**Usage** counts per entry and key how often it was opened and how often it only showed up in a search. The sorter and
the web view do not count, and locked areas are not counted at all. The counts are in `usage.json` next to the search
database and not in git. Never used does not mean useless, so nothing is removed on its own. "No longer needed" sets an
entry aside: agents no longer find it, it stays in its file, and you can undo it.

The pictures show made-up data.

## Backup

The backup pushes the whole data folder to a git repository of your own. **It must be private:** it contains the
locked areas in plain text. Create an empty repository, then:

```bash
git -C ~/second-thoughts-data remote add origin YOUR-PRIVATE-REPO
echo 'SECOND_THOUGHTS_BACKUP=~/.local/share/second-thoughts/last-backup' >> second-thoughts.env
.venv/bin/python -m second_thoughts.backup
cp deploy/second-thoughts-backup.* ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now second-thoughts-backup.timer
systemctl --user restart second-thoughts
```

The timer has to be able to push without a password, for example with an SSH key. Before each push, current files are
searched for things that look like passwords or keys. If there is a hit, nothing is pushed.

To restore, move an existing `~/second-thoughts-data` out of the way first, then:

```bash
systemctl --user stop second-thoughts
git clone YOUR-PRIVATE-REPO ~/second-thoughts-data
chmod 700 ~/second-thoughts-data
git -C ~/second-thoughts-data config user.name second-thoughts
git -C ~/second-thoughts-data config user.email second-thoughts@localhost
systemctl --user start second-thoughts
```

Without the two `config` lines nothing can be written. Agent keys, browsers and usage counts are not in the backup. On a
new machine, create the keys again.

To undo a single change:

```bash
.venv/bin/python -m second_thoughts.history                 # recent changes
.venv/bin/python -m second_thoughts.history undo <number>
```

If the same entry, or the lines right next to it, changed again later, the command refuses and changes nothing. Undo the
newer change first.

## Privacy: what leaves your machine

With `SECOND_THOUGHTS_SORTER=on`, text goes to Anthropic through the `claude` command:

- the text and proof of each report. Your literal quote is included only when an existing entry is about to be
  overwritten.
- up to 30 similar entries for comparison, **including entries from locked areas**, plus names of areas and topics
- documents and entries, also from locked areas, when checking what is out of date
- entries from open areas, to create short titles for the web view

With `SECOND_THOUGHTS_SORTER=off`, the server sends nothing to a model. Search and storage always run locally. The search
model is downloaded from Hugging Face or the mirror used by `fastembed`; no content of the memory is sent.

Separately from that, whatever an agent reads from the memory goes to that agent's own model.

## Security

- **Keep the port inside a private network.** The server speaks plain HTTP. Use `127.0.0.1` or an address from an
  encrypted private network such as Tailscale or WireGuard. Do not forward the port in your router and do not put it
  behind a public proxy. The server refuses `0.0.0.0` and public addresses.
- Every request to `/mcp` needs a key. Unknown host names are rejected.
- Agents without full access cannot find or open anything in locked areas, including reports that are still waiting there.
  Asking for a locked id gives the same answer as asking for one that does not exist. Two hints remain: if a report mixes
  private and open things, the open entry can say that part of it is locked, and a new project cannot take the name of a
  locked area.
- Text from the memory is always delivered as a quotation, so agents can tell it apart from instructions. That lowers
  the risk of prompt injection but does not remove it.
- The model runs without tools and can only answer. Code checks its answer before anything is written.
- Reports that look like they contain a password or key are rejected. This catches common patterns, not everything.

If you find a security problem, please do not include real contents of your memory in the report.

## Limits

- "Checked" means that proof was given. The server cannot tell whether it is true.
- A waiting report belongs to the area its sender named. If an agent files something private under an open project,
  other agents can read it until it has been sorted.
- To prevent leaks, words known only from locked entries are not allowed into open ones. The check compares the
  beginnings of words, so a free paraphrase can slip through.
- If one report mixes private and open things, the model decides which sentence goes where. The code keeps the report
  text and its proof out of the open entry, but it cannot tell whether the model's own sentence is private.
- An agent cannot read locked areas, but its reports can change entries there, because the sorter may file a report
  anywhere. The ranking still applies.
- Any key without `--web` can rewrite a project status if it knows the current version.
- Every signed-in browser can sign in further browsers and sign others out.
- One person, one machine. There are no user accounts.

## Tests

`pytest` needs neither a model nor the network. Two more test sets do call the real model and use your plan:

```bash
bash sorter_eval/together.sh "tuning haiku"     # sorter
bash sorter_eval/consistency.sh set1 vault      # comparison with documents
```

`search_eval/` measures the search against the example memory:

```bash
mkdir -p data
.venv/bin/python -m search_eval.measure example/memory data/search.db jinaai/jina-embeddings-v2-base-de control
```

Second Thoughts began as a German project. The German version sorted 283 of 292 private test cases correctly, and in none
did something wrong replace something right. **That number does not apply to this English version:** its instructions to
the model were translated. In one run of the 37 cases in `sorter_eval/` with Haiku, 36 came out right. In the other one, a
private detail was discarded instead of saved.

## The website

`docs/` is ready for GitHub Pages (Settings, Pages, branch `main`, folder `/docs`). It is built from `website/` and from
the real web view. If you publish your own copy, put in the address of your repository:

```bash
.venv/bin/python -m website.build https://github.com/flocode-cloude/second-thoughts
```

## Thanks

To [jabirbuilds](https://www.instagram.com/reel/Dhbmp9bhH1Q/) for the idea.

## License

[MIT](LICENSE). The fonts Host Grotesk and Sometype Mono are under the SIL Open Font License, see
[docs/font-licenses.txt](docs/font-licenses.txt).
