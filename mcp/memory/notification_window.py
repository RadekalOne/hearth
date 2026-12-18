"""Hearth Memory's durable notification policy, queue and delivery receipts."""

import hashlib
import json
import re
import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from urllib.parse import quote

import httpx


SOURCE_DRAWER = 'drawer_e05569965a6ecd2e7f8fcaf92cff201a'
CRITERIA = "active security incident or compromise; outage or data loss that can't wait until 8:30."
DEFERRED_PUSH = 'org.hearth.deferred_push'


class Window:
    def __init__(self, start='08:30', end='18:00', zone='America/New_York',
                 weekdays=(0, 1, 2, 3, 4), emergency_criteria=CRITERIA):
        if not all(isinstance(value, str) and re.fullmatch(r'[0-9]{2}:[0-9]{2}', value)
                   for value in (start, end)):
            raise ValueError('Enter opening and closing times as HH:MM.')
        self.start, self.end = time.fromisoformat(start), time.fromisoformat(end)
        if self.start >= self.end:
            raise ValueError('Closing time must be after opening time.')
        if not isinstance(zone, str) or (zone != 'UTC' and '/' not in zone):
            raise ValueError('Use an IANA zone such as America/New_York.')
        try:
            self.zone = ZoneInfo(zone)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError('Use a valid IANA timezone.') from None
        if (not isinstance(weekdays, (list, tuple)) or not weekdays
                or any(type(day) is not int or day not in range(7) for day in weekdays)
                or len(set(weekdays)) != len(weekdays)):
            raise ValueError('Choose one or more weekdays.')
        if (not isinstance(emergency_criteria, str) or not emergency_criteria.strip()
                or len(emergency_criteria) > 4000):
            raise ValueError('Enter emergency criteria of up to 4,000 characters.')
        self.weekdays = tuple(sorted(weekdays))
        self.emergency_criteria = emergency_criteria.strip()

    def as_dict(self):
        return {'start': self.start.strftime('%H:%M'), 'end': self.end.strftime('%H:%M'),
                'zone': self.zone.key, 'weekdays': list(self.weekdays),
                'emergency_criteria': self.emergency_criteria}

    def _boundary(self, day, clock):
        wall = datetime.combine(day, clock)
        while True:
            instant = wall.replace(tzinfo=self.zone, fold=0).astimezone(timezone.utc)
            if instant.astimezone(self.zone).replace(tzinfo=None) == wall:
                return instant
            # Advance a nonexistent wall time to the first valid minute after
            # the offset change. During a repeated hour, use its first occurrence.
            wall += timedelta(minutes=1)

    def release_at(self, now):
        now = now.astimezone(timezone.utc)
        day = now.astimezone(self.zone).date()
        while True:
            if day.weekday() in self.weekdays:
                opening, closing = self._boundary(day, self.start), self._boundary(day, self.end)
                if opening < closing and now < closing:
                    return opening if now < opening else None
            day += timedelta(days=1)


class NotificationStore:
    def __init__(self, path):
        self.path = path

    def initialize(self, source, recipient='', room=''):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS notification_decision (
                    id INTEGER PRIMARY KEY CHECK (id = 1), settings TEXT NOT NULL,
                    source TEXT NOT NULL, recipient TEXT NOT NULL, room TEXT NOT NULL,
                    digest_sender TEXT, digest_device TEXT
                );
                CREATE TABLE IF NOT EXISTS notification_digests (
                    id TEXT PRIMARY KEY, body TEXT NOT NULL, event_id TEXT
                );
                CREATE TABLE IF NOT EXISTS held_notifications (
                    seq INTEGER PRIMARY KEY, id TEXT NOT NULL UNIQUE, sender TEXT NOT NULL,
                    body TEXT NOT NULL, held_at TEXT NOT NULL, release_at TEXT NOT NULL,
                    source_room TEXT NOT NULL, digest TEXT REFERENCES notification_digests(id)
                );
                CREATE TABLE IF NOT EXISTS after_hours_sends (
                    id TEXT PRIMARY KEY, sender TEXT NOT NULL, reason TEXT NOT NULL,
                    sent_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS notification_admissions (
                    id TEXT PRIMARY KEY, disposition TEXT NOT NULL, fingerprint TEXT NOT NULL,
                    event_id TEXT
                );
            """)
            db.execute('BEGIN IMMEDIATE')
            existing = db.execute('SELECT recipient, room FROM notification_decision').fetchone()
            if existing and existing != (recipient, room):
                raise ValueError('The saved notification recipient and digest room must be kept together.')
            if not existing:
                record = source() if callable(source) else source
                db.execute('INSERT INTO notification_decision VALUES (1, ?, ?, ?, ?, NULL, NULL)',
                           (json.dumps(Window().as_dict()), json.dumps(record), recipient, room))

    def pin_digest_sender(self, sender, device):
        if not isinstance(device, str) or not device:
            raise ValueError('The digest sender must have a stable Matrix device ID.')
        with self.transaction() as db:
            previous = db.execute('SELECT digest_sender, digest_device FROM notification_decision').fetchone()
            if previous['digest_sender'] is None:
                db.execute('UPDATE notification_decision SET digest_sender=?, digest_device=?', (sender, device))
            elif (previous['digest_sender'], previous['digest_device']) != (sender, device):
                raise ValueError('The Matrix digest sender or device differs from the saved destination.')

    @contextmanager
    def transaction(self):
        with closing(sqlite3.connect(self.path, timeout=15)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute('PRAGMA foreign_keys=ON')
            db.execute('BEGIN IMMEDIATE')
            yield db

    def decision(self):
        with self.transaction() as db:
            row = db.execute('SELECT settings, source FROM notification_decision').fetchone()
        return {'settings': json.loads(row['settings']), 'source': json.loads(row['source'])}

    def window(self):
        return Window(**self.decision()['settings'])

    def configure(self, window):
        with self.transaction() as db:
            db.execute('UPDATE notification_decision SET settings=?', (json.dumps(window.as_dict()),))

    def held_receipt(self, key):
        with self.transaction() as db:
            row = db.execute('SELECT release_at FROM held_notifications WHERE id=?', (key,)).fetchone()
        return {'status': 'held', 'receipt_id': key, 'release_at': row['release_at']} if row else None

    def admission(self, key):
        with self.transaction() as db:
            row = db.execute('SELECT * FROM notification_admissions WHERE id=?', (key,)).fetchone()
        return dict(row) if row else None

    def admit(self, key, disposition, fingerprint, sender, now, *, reason='', body='', release_at=None,
              source_room=''):
        with self.transaction() as db:
            existing = db.execute('SELECT * FROM notification_admissions WHERE id=?', (key,)).fetchone()
            if existing:
                return dict(existing)
            db.execute('INSERT INTO notification_admissions VALUES (?, ?, ?, NULL)',
                       (key, disposition, fingerprint))
            if disposition in {'held', 'push'}:
                db.execute("""
                    INSERT INTO held_notifications
                    (id, sender, body, held_at, release_at, source_room) VALUES (?, ?, ?, ?, ?, ?)
                """, (key, sender, body, now.isoformat(), release_at.isoformat(), source_room))
            elif disposition == 'urgent':
                db.execute('INSERT INTO after_hours_sends VALUES (?, ?, ?, ?)',
                           (key, sender, reason, now.isoformat()))
        return {'id': key, 'disposition': disposition, 'fingerprint': fingerprint, 'event_id': None}

    def confirm(self, key, event_id):
        with self.transaction() as db:
            db.execute('UPDATE notification_admissions SET event_id=? WHERE id=? AND event_id IS NULL',
                       (event_id, key))

    def after_hours(self):
        with self.transaction() as db:
            return [dict(row) for row in db.execute("""
                SELECT a.id, a.sender, a.reason, a.sent_at, n.event_id
                FROM after_hours_sends AS a JOIN notification_admissions AS n ON a.id = n.id
                WHERE n.event_id IS NOT NULL ORDER BY a.sent_at DESC, a.id DESC LIMIT 100
            """)]

    def held_page(self, before):
        with self.transaction() as db:
            return [dict(row) for row in db.execute("""
                SELECT h.seq, h.sender, h.body, h.held_at, d.event_id,
                       h.source_room, n.event_id AS source_event
                FROM held_notifications AS h JOIN notification_admissions AS n ON h.id = n.id
                LEFT JOIN notification_digests AS d ON h.digest = d.id
                WHERE h.seq < ? ORDER BY h.seq DESC LIMIT 25
            """, (before,))]

    def _digest(self):
        with self.transaction() as db:
            existing = db.execute('SELECT id, body FROM notification_digests WHERE event_id IS NULL').fetchone()
            if existing:
                return existing['id'], existing['body']
            notices = db.execute("""
                SELECT h.*, n.event_id AS source_event
                FROM held_notifications AS h JOIN notification_admissions AS n ON n.id = h.id
                WHERE h.digest IS NULL AND (n.disposition = 'held' OR n.event_id IS NOT NULL)
                ORDER BY h.seq
            """).fetchall()
            if not notices:
                return None
            key = 'hearth-digest-' + hashlib.sha256(notices[0]['id'].encode()).hexdigest()
            header = f'Hearth notification digest · {len(notices)} held\n'
            lines = [header]
            size = len(header.encode())
            for index, notice in enumerate(notices):
                excerpt = ' '.join(notice['body'].split())
                line = f"\n• {notice['sender']}: {excerpt[:1500]}{'…' if len(excerpt) > 1500 else ''}"
                if notice['source_event']:
                    room, event = (quote(notice[field], safe='') for field in ('source_room', 'source_event'))
                    line += f'\n  https://matrix.to/#/{room}/{event}'
                size += len(json.dumps(line, ensure_ascii=False).encode())
                if size > 44000:
                    lines.append(f'\n\n{len(notices) - index} more in Decisions → Held notifications.')
                    break
                lines.append(line)
            lines.append('\n\nFull notices are in Hearth → Decisions → Held notifications.')
            body = ''.join(lines)
            db.execute('INSERT INTO notification_digests VALUES (?, ?, NULL)', (key, body))
            db.executemany('UPDATE held_notifications SET digest=? WHERE id=?',
                           ((key, notice['id']) for notice in notices))
            return key, body

    async def release(self, now, send):
        if self.window().release_at(now) is not None:
            return None
        digest = self._digest()
        if not digest:
            return None
        key, body = digest
        # The same Matrix transaction ID makes retries safe if the process dies
        # between getting the event ID and recording it here.
        event_id = await send(key, body)
        with self.transaction() as db:
            db.execute('UPDATE notification_digests SET event_id=? WHERE id=?', (event_id, key))
        return event_id


def matrix_error(status, message, code='M_UNKNOWN'):
    return httpx.Response(status, json={'errcode': code, 'error': message})


class MatrixNotifications:
    def __init__(self, store, homeserver, recipient, agents, notification_rooms=()):
        self.store = store
        self.base = homeserver.rstrip('/') + '/_matrix/client'
        self.recipient = recipient
        self.agents = agents
        self.notification_rooms = notification_rooms

    async def _request(self, client, token, method, path, content=None):
        return await client.request(method, self.base + path, json=content,
                                    headers={'Authorization': f'Bearer {token}'})

    async def _send(self, client, token, room_path, event_type, txn, content):
        path = f'{room_path}/send/{quote(event_type, safe="")}/{quote(txn, safe="")}'
        return await self._request(client, token, 'PUT', path, content)

    async def _event(self, client, token, room_path, event_id):
        response = await self._request(client, token, 'GET',
                                       f'{room_path}/event/{quote(event_id, safe="")}')
        if response.is_success:
            return response.json()
        if response.status_code == 404:
            return {}
        response.raise_for_status()

    async def _conversation(self, client, token, room_path, content):
        relation = content.get('m.relates_to')
        if not isinstance(relation, dict):
            return False, False
        reply = relation.get('m.in_reply_to')
        parent_id = reply.get('event_id') if isinstance(reply, dict) else None
        if not isinstance(parent_id, str) or not parent_id.startswith('$'):
            return False, False
        parent = await self._event(client, token, room_path, parent_id)
        parent_is_rad = parent.get('sender') == self.recipient
        root = parent
        root_id = relation.get('event_id')
        if relation.get('rel_type') == 'm.thread':
            if not isinstance(root_id, str) or not root_id.startswith('$'):
                return parent_is_rad, False
            if relation.get('is_falling_back') is True:
                # A fallback reply can point at the latest event even when
                # the sender is only posting an unsolicited thread update.
                return parent_is_rad, False
            if root_id != parent_id:
                root = await self._event(client, token, room_path, root_id)
            parent_relation = parent.get('content', {}).get('m.relates_to', {})
            if root_id != parent_id and (not isinstance(parent_relation, dict)
                    or parent_relation.get('rel_type') != 'm.thread'
                    or parent_relation.get('event_id') != root_id):
                return parent_is_rad, False
        root_is_rad = root.get('sender') == self.recipient
        exempt = (root_is_rad and root.get('type') in {'m.room.message', 'm.room.encrypted'}
                  and not root.get('content', {}).get('m.relates_to'))
        return parent_is_rad or root_is_rad, exempt

    async def post(self, client, token, version, room, event_type, txn, content, now):
        room_path = f'/{version}/rooms/{quote(room, safe="")}'
        # Only the gateway may set the field used by the recipient's push rule.
        content = {name: value for name, value in content.items() if name != DEFERRED_PUSH}

        async def pass_through(deferred=False):
            wire = {**content, DEFERRED_PUSH: True} if deferred else content
            return await self._send(client, token, room_path, event_type, txn, wire)

        identity = await self._request(client, token, 'GET', f'/{version}/account/whoami')
        if not identity.is_success:
            return identity
        who = identity.json()
        sender = who.get('user_id')
        if sender not in self.agents:
            return await pass_through()
        if event_type not in {'m.room.message', 'm.room.encrypted'}:
            return await pass_through()
        key = hashlib.sha256(json.dumps([sender, who.get('device_id'), version, room, event_type, txn]).encode()).hexdigest()
        fingerprint = hashlib.sha256(json.dumps(content, sort_keys=True).encode()).hexdigest()
        urgent = content.get('org.hearth.urgent', False)
        reason = content.get('org.hearth.urgent_reason', '')
        if (type(urgent) is not bool or not isinstance(reason, str)
                or (urgent and (not reason.strip() or len(reason) > 300 or len(reason.splitlines()) != 1
                                or '\n' in reason or '\r' in reason)) or (reason and not urgent)):
            return matrix_error(400, 'An urgent send requires one line of reason (up to 300 characters).', 'M_INVALID_PARAM')

        # Emergency metadata is for the private Decisions log.
        content = {name: value for name, value in content.items()
                   if name not in {'org.hearth.urgent', 'org.hearth.urgent_reason'}}

        async def deliver(admission):
            if admission['fingerprint'] != fingerprint:
                return matrix_error(409, 'This transaction already has different content.', 'M_INVALID_PARAM')
            if admission['disposition'] == 'held':
                return httpx.Response(200, json=self.store.held_receipt(key))
            deferred = admission['disposition'] == 'push'
            event_id = admission['event_id']
            if not event_id:
                result = await pass_through(deferred)
                if not result.is_success:
                    return result
                event_id = result.json()['event_id']
                self.store.confirm(key, event_id)
            payload = {'event_id': event_id}
            if deferred:
                receipt = self.store.held_receipt(key)
                payload.update(notification_status='held', receipt_id=receipt['receipt_id'],
                               release_at=receipt['release_at'])
            return httpx.Response(200, json=payload)

        async def immediate(disposition='send'):
            return await deliver(self.store.admit(key, disposition, fingerprint, sender, now,
                                                  reason=reason.strip()))

        if previous := self.store.admission(key):
            if (previous['disposition'] == 'send' and not previous['event_id']
                    and self.store.window().release_at(now) is not None):
                # The original attempt might have reached Matrix. A retry
                # could otherwise create a new ping after the window closed.
                return matrix_error(503, 'Retry this unconfirmed send during the next notification window.')
            return await deliver(previous)
        release_at = self.store.window().release_at(now)
        if release_at is None:
            return await immediate()
        members = await self._request(client, token, 'GET', room_path + '/joined_members')
        if not members.is_success:
            return members
        joined = members.json().get('joined', {})
        if sender not in joined:
            return matrix_error(403, 'The sender must be joined to the room.', 'M_FORBIDDEN')
        if self.recipient not in joined:
            return await immediate('pass')
        mentions = content.get('m.mentions', {})
        body = content.get('body')
        directed, exempt = await self._conversation(client, token, room_path, content)
        relation = content.get('m.relates_to')
        user_ids = mentions.get('user_ids', []) if isinstance(mentions, dict) else []
        mentioned = ((isinstance(user_ids, list) and self.recipient in user_ids)
                     or (isinstance(mentions, dict) and mentions.get('room') is True))
        if content.get('msgtype') == 'm.notice' or (
                isinstance(relation, dict) and relation.get('rel_type') == 'm.replace' and not mentioned):
            return await immediate('pass')
        localpart = self.recipient.split(':', 1)[0]
        legacy_ping = isinstance(body, str) and (
            self.recipient in body or re.search(rf'(?<!\w){re.escape(localpart)}(?![\w:])|(?<!\w)@room(?!\w)', body, re.I))
        task_alert = isinstance(body, str) and re.match(r'^\s*\[(?:BLOCKED-)?NEEDS[- ](?:RAD|YOU)\]', body, re.I)
        targets_rad = (directed or mentioned or legacy_ping or task_alert or len(joined) == 2
                       or room in self.notification_rooms or event_type == 'm.room.encrypted')
        if not targets_rad:
            return await immediate('pass')
        if urgent:
            return await immediate('urgent')
        if exempt:
            return await immediate('pass')
        shared_room = len(joined) > 2 or room in self.notification_rooms
        if event_type == 'm.room.encrypted' and shared_room:
            body = 'Encrypted Matrix message in a shared room. Open the event in Matrix to read it.'
        if not isinstance(body, str):
            return matrix_error(400, 'This message must be submitted by a sender that can supply digest text.',
                                'M_INVALID_PARAM')
        if len(body.encode()) > 60000:
            return matrix_error(413, 'Matrix notification exceeds the message size limit.', 'M_TOO_LARGE')
        if shared_room:
            return await deliver(self.store.admit(key, 'push', fingerprint, sender, now,
                                                  body=body, release_at=release_at, source_room=room))
        levels_response = await self._request(client, token, 'GET', room_path + '/state/m.room.power_levels')
        if levels_response.status_code not in {200, 404}:
            return levels_response
        levels = levels_response.json() if levels_response.is_success else {}
        sender_level = levels.get('users', {}).get(sender, levels.get('users_default', 0))
        send_level = levels.get('events', {}).get(event_type, levels.get('events_default', 0))
        if sender_level < send_level:
            return matrix_error(403, 'The sender cannot post this event in the room.', 'M_FORBIDDEN')
        return await deliver(self.store.admit(key, 'held', fingerprint, sender, now,
                                              body=body, release_at=release_at))

    async def send_digest(self, client, token, room, txn, body):
        room_path = f'/v3/rooms/{quote(room, safe="")}'
        identity = await self._request(client, token, 'GET', '/v3/account/whoami')
        identity.raise_for_status()
        who = identity.json()
        sender = who['user_id']
        state = await self._request(client, token, 'GET', room_path + '/state')
        state.raise_for_status()
        events = state.json()
        memberships = {e['state_key']: e['content'].get('membership') for e in events
                       if e['type'] == 'm.room.member' and e['content'].get('membership') in {'invite', 'join', 'knock'}}
        config = {e['type']: e['content'] for e in events if e.get('state_key') == ''}
        if (sender == self.recipient or memberships != {sender: 'join', self.recipient: 'join'}
                or config.get('m.room.join_rules', {}).get('join_rule') != 'invite'
                or config.get('m.room.history_visibility', {}).get('history_visibility') != 'joined'
                or 'm.room.encryption' in config):
            raise ValueError('Digest room is not a supported private two-member Matrix conversation.')
        self.store.pin_digest_sender(sender, who.get('device_id'))
        result = await self._send(client, token, room_path, 'm.room.message', txn, {
            'msgtype': 'm.text', 'body': body, 'm.mentions': {'user_ids': [self.recipient]},
        })
        result.raise_for_status()
        return result.json()['event_id']
