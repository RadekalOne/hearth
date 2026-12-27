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

test('SDK buffer acceptance does not establish delivery', async t => {
  const {StdioServerTransport} = require('@modelcontextprotocol/sdk/server/stdio.js');
  const {inbox} = context(t);
  const stream = {write: () => true}; // accepts bytes and discards them
  const sdk = new StdioServerTransport(null,stream);
  consume(inbox,sync([review()]),assert.fail);
  await deliver(inbox,m => sdk.send(m));
  assert.equal(inbox.state('$one'),'written');
  assert.equal(await deliver(inbox,assert.fail),0);
});

for (const kind of ['timeout','close','error']) {
  test('SDK backpressure holds the reservation on '+kind, async t => {
    const {StdioServerTransport} = require('@modelcontextprotocol/sdk/server/stdio.js');
    const {EventEmitter} = require('node:events');
    const output = new EventEmitter();
    output.on('error',()=>{});
    output.write = () => {
      if (kind !== 'timeout') setImmediate(()=>output.emit(kind,Error('broken')));
      return false;
    };
    const sdk = new StdioServerTransport(null,output);
    const {inbox} = context(t);
    consume(inbox,sync([review(),review('$two')]),assert.fail);
    const rescue = setInterval(()=>output.emit('drain'),250);
    try {
      await assert.rejects(deliver(inbox,m=>sdk.send(m),{output,timeoutMs:60}),
        kind === 'timeout' ? /timeout/ : /closed/);
      output.emit('drain');
      assert.equal(inbox.state('$one'),'uncertain');
      assert.equal(inbox.state('$two'),'pending');
      assert.equal(output.listenerCount('close'),0);
      assert.equal(inbox.audit()[0].reason,'send_uncertain');
    } finally { clearInterval(rescue); }
  });
}

test('rejections persist as fixed reasons without rejected payloads', async t => {
  const {inbox,open} = context(t);
  const bad = [
    e=>e.sender='@foreign:hearth.test',
    e=>delete e.content['m.mentions'],
    e=>e.content.msgtype='m.notice',
    e=>e.event_id='bad\nid',
    e=>e.room_id='!other:hearth.test',
    e=>e.content['m.relates_to']={rel_type:'unexpected'},
    e=>e.content['m.relates_to']={rel_type:'m.thread',event_id:'bad'},
    e=>e.content['m.relates_to']={'m.in_reply_to':{event_id:'bad'}}
  ];
  const events = bad.map((change,i)=>{
    const e = review('$bad'+i);
    e.content.body += ' @claude';
    change(e);
    return e;
  });
  consume(inbox,sync(events),assert.fail);
  assert.equal(await deliver(inbox,assert.fail),0);
  inbox.close();
  const rows = open().audit();
  assert.deepEqual(rows.map(r=>r.reason),['sender','mention','msgtype','event_id','room_id',
    'relation','thread','reply']);
  assert.equal(rows[3].id,null);
  assert.doesNotMatch(JSON.stringify(rows),/private-body|foreign|unexpected|\\nid/);
});

test('persistent trial gap holds only that room and replays do not repeat other handlers', t => {
  const {inbox,open} = context(t);
  const batch = sync([review()]); const join = batch.rooms.join;
  join[ROOM].timeline.limited = true;
  batch.rooms.join = {
    '!first:hearth.test':{timeline:{events:[review('$early')]}},
    ...join,
    '!last:hearth.test':{timeline:{events:[review('$late')]}}
  };
  const calls = [];
  for (const db of [inbox,open()]) {
    assert.throws(()=>consume(db,batch,e=>calls.push(e.event_id)),/incomplete/);
  }
  assert.deepEqual(calls,['$early','$late']);
  assert.equal(inbox.state('$one'),undefined);
  assert.ok(inbox.audit().some(r=>r.reason==='timeline_gap'));
});

test('reserve failure after another room cannot repeat its handler', t => {
  const {inbox,open} = context(t);
  const batch = sync([review('$early')],'!first:hearth.test');
  Object.assign(batch.rooms.join,sync([review()]).rooms.join);
  const calls = [];
  const reserve = inbox.reserve.bind(inbox);
  inbox.reserve = (id,...args) => {
    if (id==='$one') throw Error('reserve failed');
    return reserve(id,...args);
  };
  assert.throws(()=>consume(inbox,batch,e=>calls.push(e.event_id)),/reserve failed/);
  consume(open(),batch,e=>calls.push(e.event_id));
  assert.deepEqual(calls,['$early']);
  assert.equal(inbox.state('$one'),'pending');
});

test('legacy failure is visible after restart and never sent again',t=>{
  const {inbox,open} = context(t);
  const e = review();
  e.content.body = '[STATUS] ordinary';
  assert.throws(()=>consume(inbox,sync([e]),()=>{throw Error('private-error');}),/legacy/);
  const peer = open();
  consume(peer,sync([e]),assert.fail);
  assert.equal(peer.audit()[0].reason,'legacy_failed');
  assert.doesNotMatch(JSON.stringify(peer.audit()),/private-error/);
});

test('non-fixture initialization leaves queued reviews pending', {timeout:10000}, async t => {
  const {inbox,dir} = context(t);
  consume(inbox,sync([review()]),assert.fail);
  const transport = new StdioClientTransport({
    command:process.execPath, args:[...restricted,'--allow-fs-write='+dir,server,'--offline-fixture',dir],
    env,stderr:'pipe'
  });
  const client = new Client({name:'other',version:'1.0.0'});
  const closed = Promise.withResolvers();
  client.onclose = () => closed.resolve();
  const timer = setTimeout(()=>closed.reject(Error('fixture did not disconnect')),5000);
  try {
    await client.connect(transport);
    assert.equal(client.getServerVersion().name,'hearth-agent-tasks-fixture');
    await closed.promise;
    assert.equal(inbox.state('$one'),'pending');
    inbox.attach();
  } finally {
    clearTimeout(timer);
    await client.close();
  }
});
