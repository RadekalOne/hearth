'use strict';
// Synthetic identities only. This module does not poll Matrix or run a command.
const { DatabaseSync } = require('node:sqlite');
const path = require('node:path');
const ROOM = '!agent-tasks:hearth.test';
const TARGET = '@claude:hearth.test';
const senders = new Set(['@rad:hearth.test','@codex:hearth.test']);
const eventID = id => typeof id === 'string' && /^\$[A-Za-z0-9_-]{1,128}$/.test(id);

function classify(room, ev) {
  if (!ev || ev.type !== 'm.room.message' || ev.sender === TARGET) return 'ignore';
  const c = ev.content;
  if (typeof c?.body !== 'string') return 'ignore';
  const ids = c['m.mentions']?.user_ids;
  const addressed = Array.isArray(ids) && ids.every(x => typeof x === 'string') && ids.includes(TARGET);
  const legacy = addressed || /@claude\b/i.test(c.body) ? 'legacy' : 'ignore';
  if (room !== ROOM) return legacy;
  if (!eventID(ev.event_id) || (ev.room_id !== undefined && ev.room_id !== room) ||
      ev.unsigned?.redacted_because || c['m.new_content']) return 'ignore';
  const rel = c['m.relates_to'];
  if (rel != null && (typeof rel !== 'object' || Array.isArray(rel) ||
      (rel.rel_type !== undefined && rel.rel_type !== 'm.thread'))) return 'ignore';
  const root = rel?.rel_type === 'm.thread' ? rel.event_id : undefined;
  const parent = rel?.['m.in_reply_to']?.event_id;
  if ((rel?.rel_type === 'm.thread' && !eventID(root)) ||
      (rel?.['m.in_reply_to'] !== undefined && !eventID(parent))) return 'ignore';
  // Only the first non-quoted line selects a review. Never parse HTML or commands.
  const body = parent ? c.body.replace(/^(?:> [^\n]*\r?\n)+\r?\n/,'') : c.body;
  if (!/^\s*\[REVIEW\](?=\s|$)/.test(body)) return legacy;
  if (!addressed || !senders.has(ev.sender) || c.msgtype !== 'm.text') return 'ignore';
  return { room_id:ROOM, event_id:ev.event_id, sender:ev.sender,
    ...(root ? {thread_root:root} : {}), ...(parent ? {reply_to:parent} : {}) };
}

class Inbox {
  constructor(dir) {
    this.dir = dir;
    this.db = new DatabaseSync(path.join(dir,'reviews.sqlite'));
    this.db.exec("PRAGMA busy_timeout=2000; PRAGMA synchronous=FULL;" +
      "CREATE TABLE IF NOT EXISTS events(id TEXT PRIMARY KEY, meta TEXT NOT NULL, " +
      "state TEXT NOT NULL CHECK(state IN ('pending','uncertain','written','legacy'))) STRICT");
  }
  attach() {
    // A separate SQLite lock holds session ownership without blocking producers.
    if (this.lock) throw Error('already attached');
    const lock = new DatabaseSync(path.join(this.dir,'session.sqlite'));
    try { lock.exec('BEGIN IMMEDIATE'); this.lock = lock; }
    catch (err) { lock.close(); throw err; }
  }
  reserve(id,meta,state) {
    return this.db.prepare('INSERT INTO events VALUES(?,?,?) ON CONFLICT(id) DO NOTHING')
      .run(id,JSON.stringify(meta),state).changes === 1;
  }
  state(id) {
    return this.db.prepare('SELECT state FROM events WHERE id=?').get(id)?.state;
  }
  take() {
    // Commit BEFORE writing stdio. Crash or ambiguous send never causes automatic replay.
    return this.db.prepare("UPDATE events SET state='uncertain' WHERE rowid=(" +
      "SELECT rowid FROM events WHERE state='pending' ORDER BY rowid LIMIT 1) RETURNING id,meta").get();
  }
  written(id) {
    this.db.prepare("UPDATE events SET state='written' WHERE id=? AND state='uncertain'").run(id);
  }
  close() {
    this.lock?.close();
    this.db?.close();
    this.db = this.lock = null;
  }
}

// Rehearse the routing decision BEFORE the existing notifier's --exec branch.
// legacy is an injected test spy, never a subprocess. Storage failures propagate.
function consume(inbox, sync, legacy) {
  for (const [room, data] of Object.entries(sync.rooms?.join || {})) {
    const timeline = data.timeline;
    if (room === ROOM && timeline?.limited) throw Error('incomplete Agent Tasks timeline');
    for (const event of timeline?.events || []) {
      const route = classify(room,event);
      if (route === 'ignore') continue;
      if (route === 'legacy') {
        if (room !== ROOM || inbox.reserve(event.event_id,{},'legacy')) legacy(event);
      } else {
        inbox.reserve(route.event_id,route,'pending');
      }
    }
  }
}

async function deliver(inbox, notify) {
  let count = 0;
  for (; count < 16; count++) {
    const row = inbox.take();
    if (!row) break;
    const meta = JSON.parse(row.meta);
    if (!eventID(row.id) || row.id !== meta.event_id || meta.room_id !== ROOM ||
        !senders.has(meta.sender) || Object.keys(meta).some(k =>
          !['room_id','event_id','sender','thread_root','reply_to'].includes(k)) ||
        ['thread_root','reply_to'].some(k => k in meta && !eventID(meta[k]))) {
      throw Error('invalid queue entry');
    }
    await notify({method:'notifications/claude/channel',params:{
      content:'Agent Tasks review request. Inspect the referenced event. No action is authorized.',
      meta
    }});
    inbox.written(row.id);
  }
  return count;
}

module.exports = {Inbox,consume,deliver,ROOM,TARGET};
