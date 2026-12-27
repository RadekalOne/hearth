'use strict';
// Synthetic identities only. This module does not poll Matrix or run a command.
const { DatabaseSync } = require('node:sqlite');
const path = require('node:path');
const ROOM = '!agent-tasks:hearth.test';
const TARGET = '@claude:hearth.test';
const senders = new Set(['@rad:hearth.test','@codex:hearth.test']);
const eventID = id => typeof id === 'string' && /^\$[A-Za-z0-9_-]{1,128}$/.test(id);

// Older rooms can have standard base64 IDs or a server suffix.
const legacyID = id => typeof id === 'string' && id.length <= 255 &&
  /^\$[A-Za-z0-9_+\/=-]+(?::[a-zA-Z0-9.:\[\]-]+)?$/.test(id);

function classify(room, ev) {
  if (!ev || ev.type !== 'm.room.message' || ev.sender === TARGET) return 'ignore';
  const c = ev.content;
  if (typeof c?.body !== 'string') return 'ignore';
  const ids = c['m.mentions']?.user_ids;
  const addressed = Array.isArray(ids) && ids.every(x => typeof x === 'string') && ids.includes(TARGET);
  const legacy = addressed || /@claude\b/i.test(c.body) ? 'legacy' : 'ignore';
  if (room !== ROOM) return legacy === 'legacy' && !legacyID(ev.event_id)
    ? {reject:'event_id'} : legacy;
  if (legacy === 'ignore' && !/^\s*\[REVIEW\](?=\s|$)/.test(c.body)) return 'ignore';
  if (!eventID(ev.event_id)) return {reject:'event_id'};
  if (ev.room_id !== undefined && ev.room_id !== room) return {reject:'room_id'};
  if (ev.unsigned?.redacted_because || c['m.new_content']) return {reject:'edited_or_redacted'};
  const rel = c['m.relates_to'];
  if (rel != null && (typeof rel !== 'object' || Array.isArray(rel) ||
      (rel.rel_type !== undefined && rel.rel_type !== 'm.thread'))) return {reject:'relation'};
  const root = rel?.rel_type === 'm.thread' ? rel.event_id : undefined;
  const parent = rel?.['m.in_reply_to']?.event_id;
  if (rel?.rel_type === 'm.thread' && !eventID(root)) return {reject:'thread'};
  if (rel?.['m.in_reply_to'] !== undefined && !eventID(parent)) return {reject:'reply'};
  // Only the first non-quoted line selects a review. Never parse HTML or commands.
  const body = parent ? c.body.replace(/^(?:> [^\n]*\r?\n)+\r?\n/,'') : c.body;
  if (!/^\s*\[REVIEW\](?=\s|$)/.test(body)) return legacy;
  if (!addressed) return {reject:'mention'};
  if (!senders.has(ev.sender)) return {reject:'sender'};
  if (c.msgtype !== 'm.text') return {reject:'msgtype'};
  return { room_id:ROOM, event_id:ev.event_id, sender:ev.sender,
    ...(root ? {thread_root:root} : {}), ...(parent ? {reply_to:parent} : {}) };
}

class Inbox {
  constructor(dir) {
    this.dir = dir;
    this.db = new DatabaseSync(path.join(dir,'reviews.sqlite'));
    this.db.exec("PRAGMA busy_timeout=2000; PRAGMA synchronous=FULL;" +
      "CREATE TABLE IF NOT EXISTS events(id TEXT PRIMARY KEY, meta TEXT NOT NULL, " +
      "state TEXT NOT NULL CHECK(state IN ('pending','uncertain','written','legacy'))) STRICT;" +
      "CREATE TABLE IF NOT EXISTS audit(seq INTEGER PRIMARY KEY, at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP," +
      "id TEXT, reason TEXT NOT NULL) STRICT");
  }
  note(reason,id) {
    this.db.prepare('INSERT INTO audit(reason,id) VALUES(?,?)').run(reason,eventID(id) ? id : null);
  }
  audit() {
    return this.db.prepare('SELECT * FROM audit ORDER BY seq').all();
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
  claimLegacy(id,room) {
    if (this.reserve(id,{},'legacy')) return true;
    if (room === ROOM) return false;
    // Only a reported failure in this same non-trial room permits another attempt.
    return this.db.prepare("UPDATE events SET meta='{}' WHERE id=? AND state='legacy' AND meta=?")
      .run(id,JSON.stringify({retryRoom:room})).changes === 1;
  }
  legacyFailed(id,room) {
    this.note('legacy_failed',id);
    if (room !== ROOM) {
      this.db.prepare("UPDATE events SET meta=? WHERE id=? AND state='legacy'")
        .run(JSON.stringify({retryRoom:room}),id);
    }
  }
  state(id) {
    return this.db.prepare('SELECT state FROM events WHERE id=?').get(id)?.state;
  }
  take() {
    // Commit BEFORE writing stdio. Crash or ambiguous send never causes automatic replay.
    return this.db.prepare("UPDATE events SET state='uncertain' WHERE rowid=(" +
      "SELECT rowid FROM events WHERE state='pending' ORDER BY rowid LIMIT 1) RETURNING id,meta").get();
  }
  streamAccepted(id) {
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
async function consume(inbox, sync, legacy) {
  let gap = false;
  for (const [room, data] of Object.entries(sync.rooms?.join || {})) {
    const timeline = data.timeline;
    if (room === ROOM && timeline?.limited) {
      inbox.note('timeline_gap');
      gap = true;
      continue;
    }
    for (const event of timeline?.events || []) {
      const route = classify(room,event);
      if (route === 'ignore') continue;
      if (route.reject) {
        inbox.note(route.reject,event.event_id);
      } else if (route === 'legacy') {
        if (!inbox.claimLegacy(event.event_id,room)) continue;
        try {
          if (await legacy(event) === false) throw Error('declined');
        } catch {
          inbox.legacyFailed(event.event_id,room);
          throw Error(room === ROOM ? 'legacy handler failed, reservation held' : 'legacy handler failed, replay eligible');
        }
        inbox.note('legacy_returned',event.event_id);
      } else {
        inbox.reserve(route.event_id,route,'pending');
      }
    }
  }
  if (gap) throw Error('incomplete Agent Tasks timeline');
}

async function sendBounded(notify, message, output, timeoutMs) {
  const failed = Promise.withResolvers();
  const closed = () => failed.reject(Error('output closed'));
  const timer = setTimeout(() => failed.reject(Error('output timeout')),timeoutMs);
  output?.once('close',closed);
  output?.once('error',closed);
  try {
    if (output?.destroyed || output?.writableEnded) throw Error('output closed');
    await Promise.race([failed.promise, Promise.resolve().then(() => notify(message))]);
  } finally {
    clearTimeout(timer);
    output?.off('close',closed);
    output?.off('error',closed);
  }
}

async function deliver(inbox, notify, {output,timeoutMs=2000}={}) {
  let count = 0;
  for (; count < 16; count++) {
    const row = inbox.take();
    if (!row) break;
    let meta;
    try { meta = JSON.parse(row.meta); } catch { meta = null; }
    if (!meta || !eventID(row.id) || row.id !== meta.event_id || meta.room_id !== ROOM ||
        !senders.has(meta.sender) || Object.keys(meta).some(k =>
          !['room_id','event_id','sender','thread_root','reply_to'].includes(k)) ||
        ['thread_root','reply_to'].some(k => k in meta && !eventID(meta[k]))) {
      inbox.note('invalid_queue_entry',row.id);
      throw Error('invalid queue entry');
    }
    const message = {method:'notifications/claude/channel',params:{
      content:'Agent Tasks review request. Inspect the referenced event. No action is authorized.',
      meta
    }};
    try {
      await sendBounded(notify,message,output,timeoutMs);
    } catch (err) {
      inbox.note('send_uncertain',row.id);
      throw err;
    }
    inbox.streamAccepted(row.id);
  }
  return count;
}

module.exports = {Inbox,consume,deliver,ROOM,TARGET};
