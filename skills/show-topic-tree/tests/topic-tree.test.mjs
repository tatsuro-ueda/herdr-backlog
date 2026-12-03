import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';

const script = fileURLToPath(new URL('../scripts/topic-tree.mjs', import.meta.url));
const cwd = '/work/bd';
const title = '🎯 morning page';
const source = { pane_id: 'w2:p1', terminal_title_stripped: `${title} | bd`, agent: 'codex', cwd };
const viewer = { pane_id: 'w2:p2', terminal_id: 'tree-terminal' };
const tree = '🗺️ Topic tree\n   indent = how far off topic\nA. morning page ▶️\n';
const changed = tree.replace('▶️', '✅');

// Run the skill's actual CLI against a stand-in herdr in a temporary state directory.
const fakeHerdr = `#!/usr/bin/env node
const fs = require('node:fs');
const [action, ...args] = process.argv.slice(3);
const file = process.env.TOPIC_TEST_STATE;
const state = JSON.parse(fs.readFileSync(file));
fs.appendFileSync(process.env.TOPIC_TEST_CALLS, JSON.stringify([action, ...args]) + '\\n');
const pane = state.panes.find(pane => pane.pane_id === (state.aliases[args[0]] ?? args[0]));
const reply = result => console.log(JSON.stringify({ result }));
const save = () => fs.writeFileSync(file, JSON.stringify(state));
switch (action) {
  case 'get':
    if (pane) reply({ pane });
    else {
      console.error(JSON.stringify({ error: { code: 'pane_not_found' } }));
      process.exitCode = 1;
    }
    break;
  case 'list':
    reply({ panes: state.panes });
    break;
  case 'neighbor':
    reply({ neighbor: { neighbor_pane_id: state.neighbor } });
    break;
  case 'split':
    state.panes.push(state.viewer);
    state.neighbor = state.viewer.pane_id;
    save();
    reply({ pane: state.viewer });
    break;
  case 'run':
    if (state.failRun) process.exitCode = 1;
    else {
      state.running = true;
      save();
    }
    break;
  case 'read': {
    const text = pane && state.running ? fs.readFileSync(state.treeFile, 'utf8') : '';
    const lines = text.split('\\n');
    // Only the end of the tree fits on screen, as when wrapped lines push the top out:
    // always with cutTop, or with cutAbove only when the tree has more lines than that.
    const cut = state.cutTop || (state.cutAbove && lines.filter(Boolean).length > state.cutAbove ? 1 : 0);
    if (pane && state.running) process.stdout.write(cut ? lines.slice(cut).join('\\n') : text);
    else process.stdout.write('another screen');
    break;
  }
  case 'close':
    if (state.ignoreClose) break;
    state.panes = state.panes.filter(item => item !== pane);
    state.running = false;
    state.neighbor = null;
    save();
    break;
}
`;

function fixture(t) {
  const root = mkdtempSync(join(tmpdir(), 'topic-tree-test-'));
  t.after(() => rmSync(root, { recursive: true, force: true }));
  const stateHome = join(root, "state with 'quote'");
  const stateDir = join(stateHome, 'topic-tree');
  const stateFile = join(root, 'herdr.json');
  const callsFile = join(root, 'calls.jsonl');
  mkdirSync(stateDir, { recursive: true });
  writeFileSync(join(root, 'herdr'), fakeHerdr, { mode: 0o755 });
  writeFileSync(callsFile, '');

  const treeFile = join(stateDir, 'w2_p1.md');
  const viewerFile = join(stateDir, 'w2_p1.viewer');
  const env = {
    ...process.env,
    PATH: `${root}:${process.env.PATH}`,
    XDG_STATE_HOME: stateHome,
    HERDR_PANE_ID: 'w1:p1',
    TOPIC_TEST_STATE: stateFile,
    TOPIC_TEST_CALLS: callsFile,
  };
  const setState = (overrides = {}) => writeFileSync(stateFile, JSON.stringify({
    panes: [source], aliases: {}, neighbor: null, viewer, treeFile, ...overrides,
  }));
  setState();
  return {
    env, stateDir, treeFile, viewerFile, setState,
    calls: () => readFileSync(callsFile, 'utf8').split('\n').filter(Boolean).map(line => JSON.parse(line)),
    call: (action, body = tree, options = ['--cwd', cwd, '--title', source.terminal_title_stripped, '--agent', 'codex']) =>
      spawnSync(process.execPath, [script, action, ...options], {
        cwd: root, env, input: body, encoding: 'utf8', timeout: 15000,
      }),
  };
}

test('stale ID resolves the exact conversation by title, agent and folder, opens right once, and reuses it', t => {
  const f = fixture(t);
  f.setState({ panes: [source, { ...source, pane_id: 'w3:p1', cwd: '/elsewhere/bd' }] });
  const shown = f.call('show');
  assert.equal(shown.status, 0, shown.stderr);
  assert.equal(shown.stdout.trim(), 'shown');
  assert.equal(readFileSync(f.treeFile, 'utf8'), tree);
  assert.equal(readFileSync(f.viewerFile, 'utf8').trim(), viewer.pane_id);
  assert.deepEqual(f.calls().find(([action]) => action === 'split'),
    ['split', '--pane', source.pane_id, '--direction', 'right', '--ratio', '0.68', '--no-focus']);
  assert.match(f.calls().find(([action]) => action === 'run')[2], /sleep 3/u);
  const again = f.call('show', changed);
  assert.equal(again.status, 0, again.stderr);
  assert.equal(readFileSync(f.treeFile, 'utf8'), changed);
  assert.equal(f.calls().filter(([action]) => action === 'split' || action === 'run').length, 2);
});

test('outside herdr or with two exact matches, returns the tree for chat', t => {
  const f = fixture(t);
  f.env.HERDR_PANE_ID = '';
  const outside = f.call('show');
  assert.equal(outside.status, 1);
  assert.equal(outside.stdout, tree);
  assert.deepEqual(f.calls(), []);

  f.env.HERDR_PANE_ID = 'w1:p1';
  f.setState({ panes: [source, { ...source, pane_id: 'w3:p1' }] });
  const ambiguous = f.call('show');
  assert.equal(ambiguous.status, 1);
  assert.equal(ambiguous.stdout, tree);
  assert.deepEqual(f.calls().map(([action]) => action), ['get', 'list']);
  assert.equal(existsSync(f.treeFile), false);
});

test('update and close follow the original files when the right pane moved with the session', t => {
  const f = fixture(t);
  const oldTree = join(f.stateDir, 'w1_p1.md');
  const oldViewer = join(f.stateDir, 'w1_p1.viewer');
  writeFileSync(oldTree, tree);
  writeFileSync(oldViewer, 'w1:p2');
  f.setState({
    panes: [source, viewer], aliases: { 'w1:p2': viewer.pane_id },
    neighbor: viewer.pane_id, running: true, treeFile: oldTree,
  });
  const updated = f.call('update', changed);
  assert.equal(updated.status, 0, updated.stderr);
  assert.equal(readFileSync(oldTree, 'utf8'), changed);
  assert.equal(existsSync(f.treeFile), false);
  const closed = f.call('close', '');
  assert.equal(closed.status, 0, closed.stderr);
  assert.equal(readFileSync(oldTree, 'utf8'), changed);
  assert.equal(existsSync(oldViewer), false);
  assert.deepEqual(f.calls().filter(([action]) => ['split', 'run', 'close'].includes(action)),
    [['close', viewer.pane_id]]);
});

test('a live saved viewer elsewhere does not trigger updates, closing, or another split', t => {
  const f = fixture(t);
  writeFileSync(f.treeFile, tree);
  writeFileSync(f.viewerFile, viewer.pane_id);
  f.setState({ panes: [source, viewer], neighbor: 'w2:other', running: true });
  for (const action of ['show', 'update', 'close']) {
    assert.equal(f.call(action, changed).status, 1);
  }
  assert.equal(readFileSync(f.treeFile, 'utf8'), tree);
  assert.equal(existsSync(f.viewerFile), true);
  assert.ok(f.calls().every(([action]) => ['get', 'list', 'neighbor'].includes(action)));
});

test('an unrelated screen in the recorded right pane is left alone', t => {
  const f = fixture(t);
  writeFileSync(f.treeFile, tree);
  writeFileSync(f.viewerFile, viewer.pane_id);
  f.setState({ panes: [source, viewer], neighbor: viewer.pane_id });
  const closed = f.call('close', '');
  assert.equal(closed.status, 1);
  assert.equal(existsSync(f.viewerFile), true);
  assert.ok(!f.calls().some(([action]) => action === 'close'));
});

test('a failed display launch is retriable without a leftover viewer', t => {
  const f = fixture(t);
  f.setState({ failRun: true });
  const failed = f.call('show');
  assert.equal(failed.status, 1);
  assert.equal(failed.stdout, tree);
  assert.equal(existsSync(f.viewerFile), false);
  assert.deepEqual(f.calls().filter(([action]) => action === 'close'), [['close', viewer.pane_id]]);
  f.setState();
  const retry = f.call('show');
  assert.equal(retry.status, 0, retry.stderr);
});

test('a tree taller than the pane stops before writing or opening, with the reason', t => {
  const f = fixture(t);
  f.setState({ panes: [{ ...source, scroll: { viewport_rows: 3 } }] });
  const tall = f.call('show');
  assert.equal(tall.status, 1);
  assert.equal(tall.stdout, tree);
  assert.match(tall.stderr, /the tree has 3 lines \(trailing blank lines included\) and does not fit the 3-row pane\. Keep it within 2 lines/u);
  assert.equal(existsSync(f.treeFile), false);
  assert.ok(!f.calls().some(([action]) => action === 'split'));

  f.setState({ panes: [{ ...source, scroll: { viewport_rows: 4 } }] });
  const fits = f.call('show');
  assert.equal(fits.status, 0, fits.stderr);
});

test('an update taller than the open viewer keeps the old tree', t => {
  const f = fixture(t);
  writeFileSync(f.treeFile, tree);
  writeFileSync(f.viewerFile, viewer.pane_id);
  f.setState({
    panes: [source, { ...viewer, scroll: { viewport_rows: 3 } }], neighbor: viewer.pane_id, running: true,
  });
  const updated = f.call('update', `${changed}B. next 💬\n`);
  assert.equal(updated.status, 1);
  assert.match(updated.stderr, /does not fit the 3-row pane/u);
  assert.equal(readFileSync(f.treeFile, 'utf8'), tree);
});

test('a display cut off at the top says so and removes the new viewer', t => {
  const f = fixture(t);
  f.setState({ cutTop: 1 });
  const cut = f.call('show');
  assert.equal(cut.status, 1);
  assert.equal(cut.stdout, tree);
  assert.match(cut.stderr, /its top is cut off/u);
  assert.equal(existsSync(f.viewerFile), false);
  assert.deepEqual(f.calls().filter(([action]) => action === 'close'), [['close', viewer.pane_id]]);
});

test('trailing blank lines count toward the height', t => {
  const f = fixture(t);
  f.setState({ panes: [{ ...source, scroll: { viewport_rows: 5 } }] });
  const padded = f.call('show', `${tree}\n\n`);
  assert.equal(padded.status, 1);
  assert.match(padded.stderr, /the tree has 5 lines \(trailing blank lines included\) and does not fit the 5-row pane/u);
  assert.equal(existsSync(f.treeFile), false);
});

test('a saved tree cut off at the top is still ours: a shorter update and close both work', t => {
  const f = fixture(t);
  writeFileSync(f.treeFile, tree);
  writeFileSync(f.viewerFile, viewer.pane_id);
  f.setState({ panes: [source, viewer], neighbor: viewer.pane_id, running: true, cutTop: 1 });
  const updated = f.call('update', changed);
  assert.equal(updated.status, 0, updated.stderr);
  assert.match(updated.stderr, /the previous tree was cut off at the top/u);
  assert.equal(readFileSync(f.treeFile, 'utf8'), changed);
  const closed = f.call('close', '');
  assert.equal(closed.status, 0, closed.stderr);
  assert.equal(existsSync(f.viewerFile), false);
  assert.deepEqual(f.calls().filter(([action]) => action === 'close'), [['close', viewer.pane_id]]);
});

test('a show into the open viewer puts the previous tree back when the new one is cut off', t => {
  const f = fixture(t);
  writeFileSync(f.treeFile, tree);
  writeFileSync(f.viewerFile, viewer.pane_id);
  // The 3-line tree shows in full; the 4-line one loses its top.
  f.setState({ panes: [source, viewer], neighbor: viewer.pane_id, running: true, cutAbove: 3 });
  const shown = f.call('show', `${changed}B. next 💬\n`);
  assert.equal(shown.status, 1);
  assert.match(shown.stderr, /its top is cut off/u);
  assert.equal(readFileSync(f.treeFile, 'utf8'), tree);
  assert.equal(existsSync(f.viewerFile), true);
});

test('a close that leaves the pane open preserves its record', t => {
  const f = fixture(t);
  writeFileSync(f.treeFile, tree);
  writeFileSync(f.viewerFile, viewer.pane_id);
  f.setState({ panes: [source, viewer], neighbor: viewer.pane_id, running: true, ignoreClose: true });
  assert.equal(f.call('close', '').status, 1);
  assert.equal(readFileSync(f.viewerFile, 'utf8'), viewer.pane_id);
});

test('a stale record of an unrelated right pane says to reset, and reset lets show open a new viewer', t => {
  const f = fixture(t);
  writeFileSync(f.treeFile, tree);
  writeFileSync(f.viewerFile, viewer.pane_id);
  f.setState({ panes: [source, { ...viewer, terminal_id: 'someone-else' }], neighbor: viewer.pane_id });
  const stuck = f.call('show');
  assert.equal(stuck.status, 1);
  assert.match(stuck.stderr, /run reset/u);
  assert.ok(!f.calls().some(([action]) => action === 'close' || action === 'split'));

  const reset = f.call('reset', '');
  assert.equal(reset.status, 0, reset.stderr);
  assert.equal(reset.stdout.trim(), 'reset');
  assert.equal(existsSync(f.viewerFile), false);
  assert.equal(existsSync(f.treeFile), true);
  assert.ok(!f.calls().some(([action]) => action === 'close'));

  const shown = f.call('show');
  assert.equal(shown.status, 0, shown.stderr);
  assert.equal(f.calls().filter(([action]) => action === 'split').length, 1);
});

test('a lock left by a killed call says to reset, and reset removes it', t => {
  const f = fixture(t);
  writeFileSync(`${f.viewerFile}.lock`, '');
  const stuck = f.call('show');
  assert.equal(stuck.status, 1);
  assert.match(stuck.stderr, /one was killed.*run reset/u);
  assert.equal(f.call('reset', '').status, 0);
  assert.equal(existsSync(`${f.viewerFile}.lock`), false);
  const shown = f.call('show');
  assert.equal(shown.status, 0, shown.stderr);
});
