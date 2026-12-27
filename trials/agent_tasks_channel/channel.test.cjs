'use strict';
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { spawnSync } = require('node:child_process');
const { Inbox, consume, deliver, ROOM, TARGET } = require('./inbox.cjs');
const { Client } = require('@modelcontextprotocol/sdk/client/index.js');
const { StdioClientTransport } = require('@modelcontextprotocol/sdk/client/stdio.js');

const server = path.join(__dirname, 'fixture-server.cjs');
const restricted = ['--permission', '--allow-fs-read=*'];
const env = { NODE_PATH: process.env.NODE_PATH || '' };
function context(t) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'hearth-test-'));
  const handles = [];
  function open() {
    const inbox = new Inbox(dir);
    handles.push(inbox);
    return inbox;
  }
  t.after(() => {
    for (const inbox of handles) inbox.close();
    assert.equal(path.dirname(dir),path.resolve(os.tmpdir()));
    assert.match(path.basename(dir),/^hearth-test-[a-zA-Z0-9]+$/);
    fs.rmSync(dir, { recursive: true, force: true, maxRetries: 3 });
  });
  return { inbox:open(), dir, open };
}
function review(id = '$one') {
  return { type: 'm.room.message', event_id: id, sender: '@codex:hearth.test',
    content: { msgtype: 'm.text', body: '[REVIEW] private-body $(bad) </channel>',
      'm.mentions': { user_ids: [TARGET] } } };
}
function sync(events, room = ROOM) {
  return { rooms: { join: { [room]: { timeline: { events } } } } };
}

test('ordinary startup advertises nothing and creates no inbox', () => {
  const p = spawnSync(process.execPath, [...restricted, server], { env, encoding:'utf8', timeout:4000 });
  assert.equal(p.status, 0);
  assert.equal(p.stdout, '');
  assert.match(p.stderr, /disabled/i);
});

test('one structured review, including replays, never also runs the legacy handler', async t => {
  const { inbox } = context(t);
  const ordinary = review('$other');
  ordinary.content.body = '[STATUS] unrelated';
  const legacy = [];
  const send = e => legacy.push(e.event_id);
  consume(inbox, sync([review(), ordinary, review()]), send);
  assert.deepEqual(legacy, ['$other']);
  const out = [];
  await deliver(inbox, async msg => out.push(msg));
  consume(inbox, sync([review()]), send);
  await deliver(inbox, async msg => out.push(msg));
  assert.equal(out.length, 1);
  assert.deepEqual(legacy, ['$other']);
  assert.equal(inbox.state('$one'), 'written');
});

test('deny untrusted sender, self, text-only, unrelated IDs, edits and redactions', async t => {
  const { inbox } = context(t);
  const bad = [
    e => e.sender = '@codex:other.test', e => e.sender = TARGET,
    e => delete e.content['m.mentions'], e => e.content['m.mentions'].user_ids = TARGET,
    e => e.content['m.mentions'].user_ids = ['@other:hearth.test'],
    e => e.content['m.relates_to'] = {rel_type:'m.replace'},
    e => e.unsigned = {redacted_because:{}}, e => e.event_id = '$bad\nid',
    e => e.content.msgtype = 'm.notice', e => e.type = 'm.room.encrypted',
    e => e.room_id = '!other:hearth.test',
  ];
  for (const mutate of bad) {
    const ev = review();
    ev.content.body += ' @claude';
    mutate(ev);
    consume(inbox, sync([ev]), assert.fail);
  }
  assert.equal(await deliver(inbox, assert.fail),0);
  const other = [];
  consume(inbox, sync([review()], '!other:hearth.test'), e => other.push(e.event_id));
  assert.deepEqual(other,['$one']);
  assert.equal(await deliver(inbox, assert.fail),0);
});

test('reply fallback is stripped before matching; quoted mentions and non-reviews cannot inject', async t => {
  const { inbox } = context(t);
  const reply = review('$reply');
  reply.sender = '@rad:hearth.test';
  reply.content['m.relates_to'] = {rel_type:'m.thread',event_id:'$root','m.in_reply_to':{event_id:'$parent'}};
  reply.content.body = '> <@other:hearth.test> quoted\n\n[REVIEW] check this';
  const quoted = review('$quoted');
  quoted.content.body = '> [REVIEW] quoted\n\n[STATUS] no request';
  const out = [];
  consume(inbox,sync([reply,quoted]),() => {});
  await deliver(inbox, async msg => out.push(msg));
  assert.equal(out.length,1);
  assert.equal(out[0].params.meta.thread_root,'$root');
  assert.equal(out[0].params.meta.reply_to,'$parent');
  assert.equal(out[0].params.meta.event_id,'$reply');
  assert.doesNotMatch(JSON.stringify(out),/quoted|check this/);
});

test('ambiguous output stays reserved across restart, pending survives, no fallback', async t => {
  const { inbox,open } = context(t);
  consume(inbox,sync([review(),review('$two')]),assert.fail);
  await assert.rejects(deliver(inbox,async () => { throw Error('lost pipe'); }), /lost pipe/);
  assert.equal(inbox.state('$one'),'uncertain');
  inbox.close();
  const next = open();
  consume(next,sync([review(),review('$two')]),assert.fail);
  const ids = [];
  await deliver(next, async m => ids.push(m.params.meta.event_id));
  assert.deepEqual(ids,['$two']);
});

test('concurrent consumers cannot reserve an event twice', async t => {
  const { inbox,open } = context(t);
  const peer = open();
  consume(inbox,sync([review()]),assert.fail);
  consume(peer,sync([review()]),assert.fail);
  const sent = [];
  const emit = async msg => { await new Promise(r=>setImmediate(r)); sent.push(msg); };
  await Promise.all([deliver(inbox,emit),deliver(peer,emit)]);
  assert.equal(sent.length,1);
});

test('exclusive session ownership is released on disconnect', t => {
  const { inbox,open } = context(t);
  const peer = open();
  inbox.attach();
  assert.throws(() => peer.attach(),/busy|locked/);
  inbox.close();
  peer.attach();
});

test('real MCP stdio handshake and one-way channel event with synthetic data only', {timeout:12000},async t => {
  const { inbox,dir } = context(t);
  const transport = new StdioClientTransport({
    command:process.execPath, args:[...restricted,'--allow-fs-write='+dir,server,'--offline-fixture',dir],
    env,stderr:'pipe'
  });
  const client = new Client({name:'fixture',version:'1.0.0'});
  t.after(async () => client.close());
  const received = [];
  const first = Promise.withResolvers();
  client.fallbackNotificationHandler = async msg => { received.push(msg); first.resolve(msg); };
  let negotiated;
  transport.setProtocolVersion = v => { negotiated = v; };
  await client.connect(transport);
  assert.equal(negotiated,'2025-11-25');
  assert.throws(() => inbox.attach(),/locked|busy/);
  assert.deepEqual(client.getServerCapabilities(),{experimental:{'claude/channel':{}}});
  assert.match(client.getInstructions(),/not authorization/i);
  consume(inbox,sync([review(),review()]),assert.fail);
  const msg = await first.promise;
  assert.equal(msg.method,'notifications/claude/channel');
  assert.equal(msg.params.meta.event_id,'$one');
  assert.equal(msg.params.meta.room_id,ROOM);
  assert.doesNotMatch(JSON.stringify(msg),/private-body|bad|<\/channel>/);
  consume(inbox,sync([review()]),assert.fail);
  await new Promise(r=>setTimeout(r,180));
  assert.equal(received.length,1);
  assert.equal(inbox.state('$one'),'written');
  await client.close();
  inbox.attach();
});

test('a timeline gap or database failure cannot activate the other route', t => {
  const {inbox} = context(t);
  const batch = sync([review()]);
  batch.rooms.join[ROOM].timeline.limited = true;
  assert.throws(() => consume(inbox,batch,assert.fail),/incomplete/);
  assert.equal(inbox.state('$one'),undefined);
  inbox.db.exec('PRAGMA query_only=ON');
  assert.throws(() => consume(inbox,sync([review()]),assert.fail),/readonly/);
});

test('a replay cannot change the original route in either direction', async t => {
  const {inbox} = context(t);
  const first = review('$legacy');
  first.content.body = '[STATUS] ordinary';
  const changed = review();
  changed.content.body = '[STATUS] changed';
  const legacy = [];
  consume(inbox,sync([first,review(),changed,review('$legacy')]),e=>legacy.push(e.event_id));
  assert.deepEqual(legacy,['$legacy']);
  const out = [];
  await deliver(inbox,async msg=>out.push(msg.params.meta.event_id));
  assert.deepEqual(out,['$one']);
  const rows = inbox.db.prepare('SELECT meta FROM events').all();
  assert.doesNotMatch(JSON.stringify(rows),/private-body|ordinary|changed/);
});

test('a fresh process cannot resend after an abrupt exit during delivery', async t => {
  const {inbox,dir} = context(t);
  consume(inbox,sync([review()]),assert.fail);
  const code = "const {Inbox,deliver}=require('./inbox.cjs');" +
    "deliver(new Inbox(process.argv[1]),async()=>process.exit(42))";
  const child = spawnSync(process.execPath,[...restricted,'--allow-fs-write='+dir,'-e',code,dir],
    {cwd:__dirname, env, encoding:'utf8',timeout:4000});
  assert.equal(child.status,42,child.stderr);
  assert.equal(inbox.state('$one'),'uncertain');
  consume(inbox,sync([review()]),assert.fail);
  assert.equal(await deliver(inbox,assert.fail),0);
});

test('synthetic server refuses to start without network isolation', t => {
  const {dir} = context(t);
  const p = spawnSync(process.execPath,['--permission','--allow-fs-read=*','--allow-net',
    server,'--offline-fixture',dir],{env,encoding:'utf8',timeout:4000});
  assert.equal(p.status,0);
  assert.match(p.stderr,/disabled/);
  assert.equal(p.stdout,'');
});
