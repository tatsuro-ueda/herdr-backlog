import { spawnSync } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import { closeSync, existsSync, mkdirSync, openSync, readFileSync, renameSync, rmSync, writeFileSync } from 'node:fs';
import { homedir } from 'node:os';
import { dirname, isAbsolute, join } from 'node:path';
import { setTimeout } from 'node:timers/promises';
import { parseArgs } from 'node:util';

const heading = '🗺️ Topic tree';
const usage = 'node topic-tree.mjs <show|update|close|reset> [--cwd <conversation folder>] [--title <terminal title> --agent <agent kind>]';
// A record or lock can outlive its pane (herdr closed without `close`, a killed call, pane IDs
// reused after a restart). The script never touches a pane it cannot confirm, so it stops;
// `reset` forgets this conversation's record and lock, without touching any pane.
const resetHint = ' (if the right pane is not the tree, or no other call is running, run reset with the same arguments to forget the record)';
const stateDir = join(process.env.XDG_STATE_HOME || join(homedir(), '.local', 'state'), 'topic-tree');

function runHerdr(action, ...args) {
  const result = spawnSync('herdr', ['pane', action, ...args], { encoding: 'utf8', timeout: 5000 });
  if (result.error) throw new Error(`cannot run herdr pane ${action} (${result.error.code})`);
  return result;
}

function paneReply(action, ...args) {
  const { status, stdout, stderr } = runHerdr(action, ...args);
  // Current herdr writes the JSON error envelope to stderr.
  const output = status === 0 ? stdout : stderr.trim() || stdout;
  let reply;
  try {
    reply = JSON.parse(output);
  } catch {
    throw new Error(`cannot read the reply of herdr pane ${action}`);
  }
  if (action === 'get' && reply?.error?.code === 'pane_not_found') return null;
  if (status !== 0 || !reply?.result) throw new Error(`cannot read the reply of herdr pane ${action}`);
  return reply.result;
}

function checkedHerdr(action, ...args) {
  const result = runHerdr(action, ...args);
  if (result.status !== 0) throw new Error(`herdr pane ${action} failed`);
  return result.stdout;
}

function requirePaneId(id) {
  if (typeof id !== 'string' || !id || id.startsWith('-')) throw new Error('cannot read the pane ID');
  return id;
}

function sourcePane(originalId, { cwd, title, agent }) {
  if (!originalId) throw new Error('this conversation has no herdr pane ID (run it inside herdr)');
  const current = paneReply('get', originalId);
  if (current) return requirePaneId(current.pane?.pane_id);

  // The pane ID is stale (the session moved): find the one pane with this exact title, agent and folder.
  const titles = title ? [title] : [];
  if (!cwd || !agent || !titles.length) throw new Error('the pane ID is stale: pass --cwd, --title and --agent to find this conversation');
  const { panes } = paneReply('list');
  const matches = panes.filter(pane => titles.includes(pane.terminal_title_stripped) &&
    pane.agent === agent && pane.cwd === cwd);
  if (matches.length !== 1) throw new Error(`${matches.length} panes match this conversation (need exactly 1)`);
  return requirePaneId(matches[0].pane_id);
}

function paneFiles(id) {
  const key = id.replace(/[:/]/gu, '_');
  return { body: join(stateDir, `${key}.md`), viewer: join(stateDir, `${key}.viewer`) };
}

function readOptional(path) {
  try {
    return readFileSync(path, 'utf8');
  } catch (error) {
    if (error.code === 'ENOENT') return undefined;
    throw error;
  }
}

function writeAtomic(path, text) {
  const temporary = join(dirname(path), `.${randomUUID()}.tmp`);
  writeFileSync(temporary, text, { mode: 0o600, flag: 'wx' });
  try {
    renameSync(temporary, path);
  } finally {
    rmSync(temporary, { force: true });
  }
}

function rightNeighbor(source) {
  const { neighbor } = paneReply('neighbor', '--pane', source, '--direction', 'right');
  return neighbor.neighbor_pane_id;
}

function closeViewer(viewer) {
  checkedHerdr('close', viewer);
  if (paneReply('get', viewer)) throw new Error('cannot confirm the viewer pane was closed');
}

function compact(text) {
  return text.replace(/\s+/gu, '');
}

// Stop before writing or opening anything when the tree is taller than the pane.
// herdr reports the height (viewport_rows) but not the width, so wrapped lines are
// caught later by confirmDisplay. 2026-12-03: a 41-line tree failed in a 44-row pane.
function assertFits(paneId, body) {
  const rows = paneReply('get', paneId)?.pane?.scroll?.viewport_rows;
  if (!Number.isInteger(rows) || rows < 2) return;
  // cat uses one row per newline plus the row the cursor ends on, blank lines included.
  const needed = (body.match(/\n/gu) ?? []).length + 1;
  if (needed > rows) {
    const lines = body.endsWith('\n') ? needed - 1 : needed;
    throw new Error(`the tree has ${lines} lines (trailing blank lines included) and does not fit the ${rows}-row pane. Keep it within ${rows - 1} lines (a long line wraps into two)`);
  }
}

const cutMessage = 'the tree is taller than the pane and its top is cut off (wrapped lines count). Use fewer or shorter lines';

// 'ok' = shown from the top, 'cut' = only the end of this tree is visible
// (wrapped lines pushed the top out, or the pane got smaller), 'mismatch' = something else.
async function displayState(viewer, body) {
  const expected = compact(body);
  const firstTopic = body.split('\n').find(line => line.startsWith('A.'));
  const marker = compact(firstTopic ?? body);
  const deadline = Date.now() + 3500;
  let visible = '';
  // The pane can still be showing the previous text until its next refresh.
  do {
    visible = compact(checkedHerdr('read', viewer, '--source', 'visible', '--format', 'text'));
    if (visible.startsWith(compact(heading)) && visible.includes(marker) && expected.startsWith(visible)) return 'ok';
    await setTimeout(200);
  } while (Date.now() < deadline);
  if (visible && !visible.startsWith(compact(heading)) && expected.endsWith(visible)) return 'cut';
  return 'mismatch';
}

async function confirmDisplay(viewer, body) {
  const state = await displayState(viewer, body);
  if (state === 'cut') throw new Error(cutMessage);
  if (state !== 'ok') throw new Error(`cannot see the saved tree in the right pane${resetHint}`);
}

async function savedViewer(source, originalId) {
  const ids = new Set([source, originalId]);
  for (const id of ids) {
    const files = paneFiles(id);
    const savedId = readOptional(files.viewer)?.trim();
    if (savedId === undefined) continue;
    const result = paneReply('get', requirePaneId(savedId));
    if (!result) continue;
    const viewer = requirePaneId(result.pane?.pane_id);
    if (rightNeighbor(source) !== viewer) throw new Error(`the recorded viewer pane is not the right neighbor${resetHint}`);

    // After a move the viewer can keep reading the file named for the old pane ID.
    const body = readOptional(files.body);
    if (!body?.startsWith(heading)) throw new Error('cannot read the tree file the viewer shows');
    const state = await displayState(viewer, body);
    if (state === 'mismatch') throw new Error(`cannot see the saved tree in the right pane${resetHint}`);
    // A cut-off tree is still our viewer showing our file. Accept it, so a shorter
    // tree or close can fix it instead of failing on every later call.
    if (state === 'cut') process.stderr.write('the previous tree was cut off at the top (a shorter tree fixes it)\n');
    return { files, viewer, body };
  }
  return null;
}

function shellQuote(value) {
  return "'" + value.replaceAll("'", "'\"'\"'") + "'";
}

async function openViewer(source, files, body) {
  writeAtomic(files.body, body);
  const { pane } = paneReply('split', '--pane', source, '--direction', 'right', '--ratio', '0.68', '--no-focus');
  const viewer = requirePaneId(pane?.pane_id);
  try {
    writeAtomic(files.viewer, viewer);
    const loop = `while :; do clear; cat ${shellQuote(files.body)}; sleep 3; done`;
    checkedHerdr('run', viewer, `sh -c ${shellQuote(loop)}`);
    await confirmDisplay(viewer, body);
  } catch (error) {
    // Roll back a failed launch only if the pane is still the terminal we created.
    const current = paneReply('get', viewer)?.pane;
    if (!current || (pane.terminal_id && current.terminal_id === pane.terminal_id)) {
      if (current) closeViewer(requirePaneId(current.pane_id));
      rmSync(files.viewer, { force: true });
    }
    throw error;
  }
}

async function apply(operation, options, body) {
  const originalId = process.env.HERDR_PANE_ID;
  const source = sourcePane(originalId, options);
  const files = paneFiles(source);
  if (operation === 'reset') {
    for (const id of new Set([source, originalId])) {
      const { viewer } = paneFiles(id);
      rmSync(viewer, { force: true });
      rmSync(`${viewer}.lock`, { force: true });
    }
    return 'reset';
  }
  if (!existsSync(stateDir)) {
    if (operation !== 'show') throw new Error('no viewer pane is recorded');
    mkdirSync(stateDir, { recursive: true, mode: 0o700 });
  }

  // Serialize the check and split so simultaneous calls cannot open two viewers.
  const lock = `${files.viewer}.lock`;
  try {
    closeSync(openSync(lock, 'wx', 0o600));
  } catch (error) {
    if (error.code === 'EEXIST') throw new Error(`another call for this conversation is running, or one was killed${resetHint}`);
    throw error;
  }
  const interrupt = signal => {
    rmSync(lock, { force: true });
    process.exit(signal === 'SIGINT' ? 130 : 143);
  };
  process.once('SIGINT', interrupt);
  process.once('SIGTERM', interrupt);
  try {
    const saved = await savedViewer(source, originalId);
    if (operation !== 'close' && (saved || operation === 'show')) assertFits(saved ? saved.viewer : source, body);
    if (operation === 'close') {
      if (!saved) throw new Error('cannot find the viewer pane');
      if (rightNeighbor(source) !== saved.viewer) throw new Error(`the recorded viewer pane is not the right neighbor${resetHint}`);
      closeViewer(saved.viewer);
      rmSync(saved.files.viewer);
      return 'closed';
    }
    if (saved) {
      writeAtomic(saved.files.body, body);
      if (operation === 'show') {
        // Put the previous tree back when the new one does not show from the top.
        try {
          await confirmDisplay(saved.viewer, body);
        } catch (error) {
          writeAtomic(saved.files.body, saved.body);
          throw error;
        }
      }
    } else {
      if (operation === 'update') throw new Error('cannot find the viewer pane');
      await openViewer(source, files, body);
    }
    return operation === 'show' ? 'shown' : 'updated';
  } finally {
    process.off('SIGINT', interrupt);
    process.off('SIGTERM', interrupt);
    rmSync(lock);
  }
}

async function main() {
  const { values, positionals } = parseArgs({
    allowPositionals: true,
    options: {
      cwd: { type: 'string' }, title: { type: 'string' }, agent: { type: 'string' },
      help: { type: 'boolean', short: 'h' },
    },
  });
  if (values.help) {
    console.log(usage);
    return;
  }
  const [operation] = positionals;
  if (positionals.length !== 1 || !['show', 'update', 'close', 'reset'].includes(operation) ||
      (values.cwd && !isAbsolute(values.cwd))) throw new Error(usage);
  const body = ['close', 'reset'].includes(operation) ? '' : readFileSync(0, 'utf8');
  if (['show', 'update'].includes(operation) && !body.startsWith(`${heading}\n`)) {
    throw new Error(`standard input must start with "${heading}"`);
  }

  try {
    console.log(await apply(operation, values, body));
  } catch (error) {
    console.error(error.message);
    if (body) process.stdout.write(body);
    process.exitCode = 1;
  }
}

main().catch(error => {
  console.error(error.message);
  process.exitCode = 2;
});
