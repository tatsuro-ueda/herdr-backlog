# Backlog — a herdr plugin

Sort the [herdr](https://herdr.dev) agents sidebar by the mark at the start of each tab name.

```
🐞 fix typo        ← small jobs (🐞 🐝 🪲) sit just above the big ones of their colour
🔴 fix prod        ← do this first
🔴 morning
🟡 review PR
🟢 docs
🚪 old session
   scratch         ← unmarked tabs come after the marks
⏳ waiting on CI   ← later: below everything you can act on now
🔧 transfer        ← tools: hidden until they need you
```

Rename a tab, and it moves. Put `🔴` in front of the tab name and it goes to the top within a fraction of a second. Nothing else to configure, nothing to click. Your sidebar becomes a backlog: scan from the top, work down.

Some tabs are waiting on something else: a long build, a reply, tomorrow. Put `⏳` in front and they sink below the unmarked tabs. They stay in the list, out of the way.

Some agents are tools you keep open all day: a transfer helper, a research assistant, a break timer. Put `🔧` in front of their tab names and they leave the list while they are idle or working. They come back at the bottom only when they need you, and leave again once you have looked.

The point is one glance. Everything you have running, its status and its priority, is in the agents list, and nothing you need to look at is anywhere else.

![The agents sidebar on the left: two 🎯 focus lines pinned on top, then the tabs in the order of their marks. On the right, the topic tree of the conversation (the companion skill below).](docs/screenshot.png)

## Fork into a tab

A fork made inside Claude Code runs as a background agent with no pane, so it never shows up in the agents list. Press `prefix+f` (after binding it, below) on a Claude pane instead: the conversation is forked (`claude --resume <id> --fork-session`) into a new tab next to the original. The fork is an agent like any other, with its own status and its own mark, and the original keeps going in its tab.

```toml
[[keys.command]]
key = "prefix+f"
type = "plugin_action"
command = "backlog.fork"
description = "backlog: fork this Claude conversation into a new tab"
```

The new tab runs a normal `claude` in your shell, so anything your shell puts in front of `claude` (aliases, guards) still applies.

## Focus line

Keep one or two lines in mind while you work: what you are doing right now, and until when. Bind the `backlog.focus` action to a key, press it, and answer the same questions every time: line 1 and until when (default 60 minutes), then line 2 and until when. Enter keeps a line as it is, `-` clears it.

To change only line 2, press Enter twice (keeps line 1 and its time), then type line 2.

"Until when" can be any of these, so a line can stay for days (up to a year):

| you type | due |
| --- | --- |
| `30` `90m` `1.5h` | that many minutes from now (up to a day) |
| `17:00` `17時` `17時30分` | today at that time, or tomorrow once it has passed |
| `12/4` `12月4日` `2026-12-04` | the end of that day (a day without a year that is more than a month past means next year; a more recent one is asked again) |
| `fri` `friday` `金` `金曜` `明日` | the end of the nearest such day (today, if today is Friday) |
| `next fri` `次の金曜` | the same, but a week later when today is Friday |
| `来週の金曜` | Friday of the coming Monday-to-Sunday week |
| `fri 17:00` `12/4 15時` | that day at that time |

```toml
[[keys.command]]
key = "prefix+t"
type = "plugin_action"
command = "backlog.focus"
description = "backlog: set or clear the focus line"
```

Each line becomes a row at the top of the agents list, line 1 first, above every mark:

```
🎯 ~15:00                            ← always first: when it is due
  finish the release notes           ← the line itself, on the second row
🎯 ~Fri                              ← due this Friday: the weekday within a week, the date (~12/11) further ahead
  write the spec
🔴 fix prod
🟡 review PR
```

The sidebar has room for about 12 columns, so the weekday is short. To show it another way, put seven lines (Monday first) in `weekdays.txt` in the plugin's config directory, for example `月` `火` `水` `木` `金` `土` `日`; those names are also accepted as input.

To swap lines 1 and 2, bind the `backlog.focus-swap` action. Only the lines and their times move; each tab stays where it is. With only line 2, it becomes line 1.

```toml
[[keys.command]]
key = "prefix+u"
type = "plugin_action"
command = "backlog.focus-swap"
description = "backlog: swap focus lines 1 and 2"
```

The focus tab shows the keys bound to `backlog.focus` and `backlog.focus-swap` (read from herdr's `config.toml`), e.g. `to change it, press prefix + t` and `to swap 1 and 2, press prefix + u`.

The first row also shows the space the tab opened in (`Business_documents · 🎯 ~Fri`). To hide it, give the focus tabs a space of their own: put one line, e.g. `🎯`, in `focus-space.txt` in the plugin's config directory, and hide that space name on the agent rows. herdr's row rules only see the value of their own token, so this is the way to hide it on the focus rows only:

```toml
[ui.sidebar.agents]
rows = [
  ["state_icon", { token = "workspace", rules = [{ equals = "🎯", hide = true }] }, "tab"],
  ["agent"],
]
```

The space appears under the machine with the 🎯 tabs in it. herdr reads `rows` only when it starts, so restart herdr to see the change.

When the time is up it turns into `🎯⏰ …`. The tab name is only the due time, and the whole line goes in the agent name on the second line of the row, so a narrow sidebar shows each once. Press the key again to change a line, give it a new time, or type `-` to clear it. Closing its tab clears that line too.

Each line lives in its own tab, where a small watcher keeps it listed and updates the name. The text is stored in `focus.json` in the plugin's config directory (past lines go to `focus-history.jsonl`), and the tab is rebuilt when the herdr server starts. Only tabs the plugin created are renamed or closed; a tab you name `🎯 …` yourself is just sorted first.

## Install

```sh
herdr plugin install tatsuro-ueda/herdr-backlog
```

herdr 0.9.3 or later, Python 3.9 or later (standard library only), Linux or macOS.

If you connect to other machines from the herdr sidebar, install the plugin on each of them too. herdr uses the agent view of the machine that is currently selected, so a machine without the plugin shows herdr's default order.

While you are at it, try the [companion skill](#companion-skill-topic-tree) for Claude Code or Codex: it keeps the tree of your conversation in a pane on the right.

## Companion skill: topic tree

A conversation with an agent branches: a fix, then "by the way…", then a question, then the real goal. `skills/show-topic-tree` keeps that tree in a herdr pane on the right of the conversation, and the agent rewrites it as the talk moves on, so you always see where you are and where to come back to. Marks show whether each change was really committed, merged and pushed.

```
🗺️ Topic tree
   indent = how far off topic
   💾commit 🔀PR 🟣merge
   📤push 🧹cleanup
A. Raise 🎯2 to 🎯1 ✅
    (prefix + u swaps them)
    done 💾🔀🟣📤🧹
 └↪ BTW: Mac needs a re-link 💬
    (new actions need it)
B. Screenshot in the README ▶️
    (show what it looks like)
    done 💾⬜⬜⬜⬜
⬜ Open: B (PR, merge, push)
🧭 Now: B, then close it
```

It is a skill (instructions plus a small Node.js script), not part of the plugin, so install it for your agent yourself:

```sh
git clone https://github.com/tatsuro-ueda/herdr-backlog.git
ln -s "$PWD/herdr-backlog/skills/show-topic-tree" ~/.claude/skills/show-topic-tree   # Claude Code
ln -s "$PWD/herdr-backlog/skills/show-topic-tree" ~/.agents/skills/show-topic-tree   # Codex
```

Then say "show the topic tree" in a conversation running inside herdr, and "close the topic tree" when done.

- Node.js 18.3 or later. Tested with herdr 0.9.5.
- The script writes to `~/.local/state/topic-tree/` and talks to the herdr socket, so in a sandbox (Codex's default, for example) let it run outside the sandbox.
- It never closes a pane it cannot confirm is its own tree. If it stops with "run reset" (a record left over after herdr was closed, for example), `node skills/show-topic-tree/scripts/topic-tree.mjs reset --cwd "$PWD"` forgets the record without touching any pane.
- Tests: `node --test skills/show-topic-tree/tests/topic-tree.test.mjs`.

## How it works

Two herdr features, nothing else.

1. Each agent pane gets a display token `backlog = "<group>-<index>"` through `herdr pane report-metadata`. The group is the position of the mark in the list (`🐞` is `00`, then unmarked, then `⏳`, then tools), the index keeps the current order inside a group. Tool panes (`🔧`) also get `backlog_tool = "1"`.
2. An agent view sorted by that token is set through the socket API (`agent.view.set`), which the CLI does not expose yet. The same view filters out tool panes unless their status is `blocked` (waiting for input) or `done` (finished and not yet seen).

The plugin runs on three triggers and exits. There is no daemon.

| Trigger | What happens |
|---|---|
| `tab.renamed`, `tab.created`, `pane.agent_detected` | re-sort |
| `tab.closed` | clear the focus line if you closed its tab |
| herdr server startup | re-sort and set the view again (views live in server memory), rebuild the focus tab |
| action **Backlog: sort now** | re-sort by hand |

It only writes tokens that changed, so a run with nothing to do touches nothing.

## Marks

The default order is `🐞 → 🔴 → 🐝 → 🟡 → 🪲 → 🟢 → 🚪 → unmarked → ⏳`. The bugs are small jobs: `🐞` is a small red, `🐝` a small yellow, `🪲` a small green, so inside one colour the quick ones come first. To change the marks above unmarked, create `marks.txt` in the plugin's config directory, one mark per line, top first:

```sh
printf '🔥\n🔴\n🟡\n🟢\n' > "$(herdr plugin config-dir backlog)/marks.txt"
```

A mark can be any string, not only an emoji: `[A]`, `!!`, `today:` all work. Lines starting with `#` are ignored.

Marks that go below unmarked live in `later.txt` in the same directory, in the same format. The default is `⏳`:

```sh
printf '⏳\n💤\n' > "$(herdr plugin config-dir backlog)/later.txt"
```

Tool marks live in `tools.txt` in the same directory, in the same format. The default is `🔧`:

```sh
printf '🔧\n🛠\n' > "$(herdr plugin config-dir backlog)/tools.txt"
```

A hidden tool is still one click away: its tab stays in the tab bar, and on another machine it is under that machine in the machines list. Remove the `🔧` and it is back in the list for good.

### Let the agent set its own mark

The plugin never renames anything. It reads the mark, and the name comes from you or from the agent. If a tab has no name of its own, the pane's terminal title is used, and Claude Code puts the session name there. So a hook that renames the session moves the tab.

For example, a Claude Code `UserPromptSubmit` hook can return `sessionTitle`. This one turns the first character into `🚪` whenever you type `/wrap-up`, so a session you are wrapping up sinks to the old-session group by itself:

```sh
#!/bin/sh
# UserPromptSubmit hook: "/wrap-up" -> session name starts with 🚪
jq -c 'select(.prompt | startswith("/wrap-up"))
  | (.session_title // "") as $t
  | select($t | startswith("🚪") | not)
  | {hookSpecificOutput: {hookEventName: "UserPromptSubmit",
      sessionTitle: ("🚪" + ($t | .[1:] | ltrimstr("\ufe0f")))}}'
```

## Actions and panes

- **Backlog: sort now** — re-sort by hand (`herdr plugin action invoke backlog.sort`).
- **Backlog: stop sorting** — clear the view and every token; the sidebar goes back to herdr's default order (`herdr plugin action invoke backlog.off`). Run **sort now** to turn it back on.
- **Backlog: fork this Claude conversation into a new tab** — see [Fork into a tab](#fork-into-a-tab).
- **Backlog order** — a popup listing the agents in backlog order with their tokens (`herdr plugin pane open --plugin backlog --entrypoint status`).

Bind a key if you like:

```toml
[[keys.command]]
key = "prefix+b"
type = "plugin_action"
command = "backlog.sort"
description = "backlog: sort now"
```

## Good to know

- Inside one group, the order is whatever it was. To move a tab across groups, change its mark. Moving tabs by hand across groups does not stick: the next rename puts them back.
- The tab name wins; if a tab has no name, the pane's terminal title is used.
- Tokens and the view are held by the herdr server in memory. The startup hook restores them, so a server restart is harmless.
- `herdr plugin log list --plugin backlog` shows every run with its exit code and output.

## Author

Feel Physics / Tatsuro Ueda — [feel-physics.jp](https://feel-physics.jp/). MIT, see [LICENSE](LICENSE).

See also [Recess](https://github.com/tatsuro-ueda/recess), another herdr plugin: your video plays while the agents work, and pauses when herdr calls you back.
