// Load real extensions with the installed pi SDK; no Telegram or LLM calls.
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { realpathSync } from 'node:fs';
import { mkdtemp, readdir, readFile, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { after, test } from 'node:test';

const pi = realpathSync(execFileSync('which', ['pi'], { encoding: 'utf8' }).trim());
const { discoverAndLoadExtensions } = await import(resolve(pi, '../index.js'));
const cwd = await mkdtemp(join(tmpdir(), 'pilot-tools-'));
after(() => rm(cwd, { recursive: true, force: true }));
const { extensions, errors } = await discoverAndLoadExtensions(
  [resolve('pilot/pi_extensions')], cwd, join(cwd, 'agent'),
);
const tools = extensions.flatMap(ext => [...ext.tools.values()].map(tool => tool.definition));
const contacts = process.env.PILOT_TELEGRAM_CONTACTS = join(cwd, 'contacts.json');
await writeFile(contacts, JSON.stringify({ Oli: { chat_id: 123 }, Pending: {} }));
await writeFile(join(cwd, 'file.txt'), 'hello');

function run(name, params = {}) {
  const ctx = { cwd, sessionManager: { getSessionFile: () => 'session.jsonl' } };
  return tools.find(tool => tool.name === name).execute('id', params, undefined, undefined, ctx);
}

test('pi finds one definition per tool, without loading helpers as extensions', () => {
  assert.deepEqual(errors, []);
  assert.equal(extensions.length, 5);
  assert.ok(extensions.every(ext => ext.tools.size <= 1));
  assert.deepEqual(tools.map(t => t.name).sort(), [
    'ask_user', 'list_telegram_contacts', 'send_telegram_file', 'send_telegram_message',
  ]);
});

test('only registered contacts are listed', async () => {
  const result = await run('list_telegram_contacts');
  assert.deepEqual(JSON.parse(result.content[0].text), ['Oli']);
});

test('parallel file and text deliveries preserve the Python outbox schema', async () => {
  const outbox = process.env.PILOT_TELEGRAM_FILE_OUTBOX = join(cwd, 'outbox');
  await Promise.all([
    run('send_telegram_file', { path: 'file.txt' }),
    run('send_telegram_message', { recipient: 'Oli', text: 'Hi' }),
    run('send_telegram_message', { recipient: 'Oli', path: 'file.txt', text: 'caption' }),
  ]);
  const files = await readdir(outbox);
  assert.equal(files.length, 3);
  assert.ok(files.every(f => f.endsWith('.json')));
  const records = await Promise.all(files.map(async f => JSON.parse(await readFile(join(outbox, f), 'utf8'))));
  const path = join(cwd, 'file.txt');
  assert.deepEqual(new Set(records), new Set([
    { path, caption: '', session: 'session.jsonl' },
    { recipient: 'Oli', chat_id: 123, text: 'Hi' },
    { recipient: 'Oli', chat_id: 123, path, caption: 'caption' },
  ]));
});

test('invalid requests never create deliveries', async () => {
  const outbox = process.env.PILOT_TELEGRAM_FILE_OUTBOX = join(cwd, 'invalid');
  await assert.rejects(run('send_telegram_file', { path: '.' }), /not a file/);
  for (const recipient of ['Missing', 'Pending']) {
    await assert.rejects(run('send_telegram_message', { recipient, text: 'Hi' }), /not registered/);
  }
  await assert.rejects(run('send_telegram_message', { recipient: 'Oli' }), /Provide text/);
  await assert.rejects(run('send_telegram_message', { recipient: 'Oli', path: 'file.txt', text: 'a'.repeat(1025) }), /1024/);
  await assert.rejects(readdir(outbox), { code: 'ENOENT' });
});

test('Android-only exposes local file delivery without Telegram tools', async () => {
  process.env.PILOT_ANDROID_ONLY = '1';
  try {
    const { extensions, errors } = await discoverAndLoadExtensions(
      [resolve('pilot/pi_extensions')], cwd, join(cwd, 'app-agent'),
    );
    assert.deepEqual(errors, []);
    assert.deepEqual(extensions.flatMap(ext => [...ext.tools.keys()]).sort(), ['ask_user', 'send_app_file']);
  } finally {
    delete process.env.PILOT_ANDROID_ONLY;
  }
});
