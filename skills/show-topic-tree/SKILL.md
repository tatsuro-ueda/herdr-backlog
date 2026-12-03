---
name: show-topic-tree
description: Use when the user says "show the topic tree" or "show the flow", or when a conversation keeps branching ("by the way…") and it is getting hard to see where you are. Keeps a tree of the main topics and their side topics in a herdr pane on the right, and rewrites it at each turn of the conversation. "Close the topic tree" closes it.
---

# show-topic-tree

Keep the conversation's tree of main topics and side topics in a file, and show it in a herdr pane on the right, re-read every 3 seconds. The AI rewrites the tree; the user only says "show the topic tree".

### Problems

- A conversation goes "problem → fix → by the way, another problem → fix", and you lose track of where you are and where to come back to.
- Small questions pile up before the real goal comes out, and the earlier questions lose their reason.
- A summary in the chat scrolls away; it cannot stay on screen.

### Solutions

- The tree lives in a file and the right pane keeps showing it. The AI only rewrites the file.
- It opens when asked. When side topics keep piling up, the AI offers it in one line (never opens it by itself: a short conversation does not need the space).
- Marks show at a glance whether a commit, a pull request, a merge or a push really happened.

## What to do

### 1. Show the tree

Write the tree (see "How to write the tree"), then pipe it to the bundled script. It needs Node.js and herdr, and must run inside a herdr pane.

```sh
node "<this skill's folder>/scripts/topic-tree.mjs" show --cwd "<absolute path of the conversation's folder>" < "<tree file>"
```

- A viewer pane this skill opened is reused. A new one keeps 68% of the width on the left, and the input stays on the conversation side.
- The tree is saved in `${XDG_STATE_HOME:-$HOME/.local/state}/topic-tree/`.
- If the pane ID of the conversation is stale (the session moved), also pass `--title "<the full terminal title>" --agent "<claude, codex, …>"`; the one pane with that exact title, agent and folder is used.
- Exit 0 with `shown`: say it is on the right. Exit 1: show the tree from standard output in the chat once, except when standard error says it "does not fit" or "its top is cut off": then make the tree shorter and try again. Exit 2: fix the arguments or the input.
- When standard error says "run reset", tell the user what it says. A record or lock was left behind (herdr was closed without `close`, a call was killed, or pane IDs were reused after a restart), and the script will not touch a pane it cannot confirm. If the user agrees, run `reset` with the same arguments (it forgets this conversation's record and lock, and closes nothing), then `show` again.
- In a sandbox (Codex's default workspace-write, for example) the script cannot write its state folder or reach the herdr socket. Ask to run it outside the sandbox (with escalated permissions) instead of falling back to the chat.

### 2. Rewrite the tree

- Rewrite it when a new topic starts, you come back to the main topic, something is finished, or a commit, pull request or merge happens. Rewrite it at once when asked.
- Call `update` with the same arguments as `show`, the new tree on standard input. No need to say in the chat each time.

### 3. Offer it

- When the user adds a side topic twice in a row, says they are lost ("where were we?"), or three small questions come before the real goal: end the reply with one line, e.g. "The conversation has split into three topics. Show the topic tree on the right?"
- Once per conversation. If the answer is no, wait until the user asks.

### 4. Close it

```sh
node "<this skill's folder>/scripts/topic-tree.mjs" close --cwd "<absolute path of the conversation's folder>"
```

- Only the viewer pane this skill opened is closed. The tree file stays.

## How to write the tree

- Line 1 is exactly `🗺️ Topic tree` (the script checks it). Line 2: `   indent = how far off topic`.
- Then the legend of the marks: `   💾commit 🔀PR 🟣merge` and `   📤push 🧹cleanup`.
- Main topics are `A.` `B.` … in order. A side topic that came out of one goes one level in with ` └↪ `, and starts with what brought it up (`BTW:`, `Q:`, `Idea:`, `Real goal:`).
- Each topic takes two lines. The first: the topic and its state: ✅ done, ▶️ now, 💬 only answered, ⏸️ paused. The second, aligned under the text: why it came up, in ( ).
- A topic that changed files gets one more line of marks: `done 💾🔀🟣📤🧹`, in this fixed order, ⬜ for a step not done yet, and steps that do not apply left out. Only mark a step you have seen succeed (command output, not a guess). A topic that was only answered (💬) has no marks.
- At the bottom: `⬜ Open: …` (topics with a ⬜ left), `⏸️ Paused: …`, then `🧭 Now: …` (the current topic and where to go back to). Leave out the first two when empty.
- The pane is narrow: keep a line around 40 columns (a wide character counts as two). No file names or commands.
- Keep the whole tree within the pane's height (aim for about 30 lines; a long line wraps into two). The script refuses a tree that does not fit, without writing anything.

Example:

```text
🗺️ Topic tree
   indent = how far off topic
   💾commit 🔀PR 🟣merge
   📤push 🧹cleanup
A. Show the key on the 🎯 tab ✅
    (to change the goal quickly)
    done 💾🔀🟣📤🧹
 └↪ BTW: can the repo name hide? 💬
    (the list looks busy)
B. Can a sidebar open on the right? 💬
    (to see the flow while talking)
 └↪ Real goal: show the topic tree ▶️
    (to find the way back)
    done 💾⬜⬜⬜⬜
⬜ Open: B (PR, merge, push)
🧭 Now: B, then the next topic
```
