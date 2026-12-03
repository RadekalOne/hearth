import asyncio
import importlib.util
import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

import httpx
spec = importlib.util.spec_from_file_location(
    'hearth_notification_window', Path(__file__).resolve().parents[1] / 'mcp/memory/notification_window.py')
notifications = importlib.util.module_from_spec(spec)
spec.loader.exec_module(notifications)
NotificationStore, Window = notifications.NotificationStore, notifications.Window


def instant(value):
    return datetime.fromisoformat(value)


class NotificationWindowTest(unittest.TestCase):
    def test_eastern_boundaries_and_daylight_saving(self):
        window = Window()
        for now, release in {
            '2026-12-04T22:59:00+00:00': None,
            '2026-12-04T23:01:00+00:00': '2026-12-07T13:30:00+00:00',
            '2026-12-05T15:00:00+00:00': '2026-12-07T13:30:00+00:00',
            '2026-12-07T13:29:00+00:00': '2026-12-07T13:30:00+00:00',
            '2026-12-07T13:30:00+00:00': None,
            '2026-03-06T23:01:00+00:00': '2026-03-09T12:30:00+00:00',
            '2026-10-30T22:01:00+00:00': '2026-11-02T13:30:00+00:00',
        }.items():
            with self.subTest(now=now):
                self.assertEqual(window.release_at(instant(now)), instant(release) if release else None)
        sunday = Window(start='02:30', weekdays=[6])
        self.assertEqual(sunday.release_at(instant('2026-03-08T06:59:00+00:00')),
                         instant('2026-03-08T07:00:00+00:00'))
        self.assertIsNone(sunday.release_at(instant('2026-03-08T07:00:00+00:00')))

    def test_no_release_before_open_and_one_retryable_digest_after_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'window.sqlite3'
            store = NotificationStore(path)
            store.initialize({'drawer_id': notifications.SOURCE_DRAWER})
            closed = instant('2026-12-05T15:00:00+00:00')
            opening = instant('2026-12-07T13:30:00+00:00')
            for key in ('one', 'one', 'two'):
                store.admit(key, 'held', key, 'codex', closed, body=key, release_at=opening)
                self.assertEqual(store.held_receipt(key)['status'], 'held')
            calls = []

            async def send(key, body):
                calls.append((key, body))
                if len(calls) == 1:
                    raise OSError('temporary outage')
                return '$digest'

            store = NotificationStore(path)
            self.assertIsNone(asyncio.run(store.release(instant('2026-12-07T13:29:00+00:00'), send)))
            with self.assertRaises(OSError):
                asyncio.run(store.release(instant('2026-12-07T13:30:00+00:00'), send))
            store = NotificationStore(path)
            self.assertEqual(asyncio.run(store.release(instant('2026-12-07T13:30:01+00:00'), send)), '$digest')
            self.assertEqual(calls[0], calls[1])
            self.assertEqual(calls[1][1].count('codex'), 2)
            self.assertIsNone(asyncio.run(store.release(instant('2026-12-07T13:31:00+00:00'), send)))
            self.assertEqual(store.held_receipt('one')['status'], 'held')

    def test_after_hours_matrix_decisions_use_authenticated_sender_and_root(self):
        rad, bot = '@rad:matrix.test', '@codex:matrix.test'
        sent = []
        content_by_path = {}

        def upstream(request):
            path = request.url.path
            if path.endswith('/whoami'):
                return httpx.Response(200, json={'user_id': bot, 'device_id': 'desktop'})
            if path.endswith('/joined_members'):
                joined = {rad: {}, bot: {}}
                if '!group:' in path:
                    joined['@third:matrix.test'] = {}
                return httpx.Response(200, json={'joined': joined})
            if '/event/' in path:
                return httpx.Response(200, json={'sender': rad if path.endswith('$rad') else bot,
                                                'type': 'm.room.message', 'content': {'body': 'question'}})
            if path.endswith('/state/m.room.power_levels'):
                if '!muted:' in path:
                    return httpx.Response(200, json={'events_default': 50})
                return httpx.Response(404, json={'errcode': 'M_NOT_FOUND'})
            sent.append(path)
            content_by_path[path.rsplit('/', 1)[-1]] = json.loads(request.content)
            if path.endswith('/lost-ack') and sum(value.endswith('/lost-ack') for value in sent) == 1:
                raise httpx.ReadError('Response lost')
            return httpx.Response(200, json={'event_id': '$' + path.rsplit('/', 1)[1]})

        async def exercise(store):
            async with httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as http:
                matrix = notifications.MatrixNotifications(store, 'https://matrix.test', rad, {bot},
                                                           {'!group:matrix.test'})

                async def post(txn, body, stamp='2026-12-04T03:00:00+00:00', room='!room:matrix.test'):
                    return (await matrix.post(http, 'agent-token', 'v3', room,
                                              'm.room.message', txn, body, instant(stamp))).json()

                self.assertEqual((await post('ordinary', {'body': 'status'}))['status'], 'held')
                self.assertEqual(sent, [])
                self.assertEqual((await post('invalid', {'body': 'status',
                    'org.hearth.urgent': True}))['errcode'], 'M_INVALID_PARAM')
                self.assertEqual((await post('emergency', {'body': 'status',
                    'org.hearth.urgent': True, 'org.hearth.urgent_reason': 'Active compromise'}))['event_id'], '$emergency')
                self.assertEqual(store.after_hours()[0]['reason'], 'Active compromise')
                reply = {'body': 'answer', 'm.relates_to': {'rel_type': 'm.thread', 'event_id': '$rad',
                         'm.in_reply_to': {'event_id': '$rad'}}}
                self.assertEqual((await post('reply', reply))['event_id'], '$reply')
                reply['m.relates_to']['is_falling_back'] = True
                self.assertEqual((await post('thread-update', reply))['status'], 'held')
                reply['m.relates_to']['is_falling_back'] = False
                reply['m.relates_to']['event_id'] = '$bot'
                self.assertEqual((await post('agent-thread', reply))['status'], 'held')
                self.assertEqual((await post('day', {'body': 'status'}, '2026-12-04T22:59:00+00:00'))['event_id'], '$day')
                self.assertEqual((await post('day', {'body': 'status'}, '2026-12-04T23:01:00+00:00'))['event_id'], '$day')
                self.assertEqual(sum(path.endswith('/day') for path in sent), 1)
                shared = {'body': 'Notes for the team', 'm.mentions': {'user_ids': ['@third:matrix.test']}}
                receipt = await post('group-ordinary', shared, room='!group:matrix.test')
                self.assertEqual(receipt['event_id'], '$group-ordinary')
                self.assertEqual(receipt['notification_status'], 'held')
                self.assertEqual(await post('group-ordinary', shared, room='!group:matrix.test'), receipt)
                self.assertEqual(sum(path.endswith('/group-ordinary') for path in sent), 1)
                self.assertEqual(content_by_path['group-ordinary'], {**shared, notifications.DEFERRED_PUSH: True})
                task = await post('task-alert', {'body': '[BLOCKED-NEEDS-RAD] approval needed'},
                                  room='!group:matrix.test')
                self.assertEqual((task['event_id'], task['notification_status']), ('$task-alert', 'held'))
                await post('routine-notice', {'body': 'No push', 'msgtype': 'm.notice'},
                           room='!group:matrix.test')
                self.assertNotIn(notifications.DEFERRED_PUSH, content_by_path['routine-notice'])
                await post('daytime-group', {**shared, notifications.DEFERRED_PUSH: True},
                           '2026-12-04T22:59:00+00:00', '!group:matrix.test')
                self.assertEqual(content_by_path['daytime-group'], shared)
                self.assertEqual((await post('muted', {'body': 'can I post?'},
                                             room='!muted:matrix.test'))['errcode'], 'M_FORBIDDEN')
                with self.assertRaises(httpx.ReadError):
                    await post('lost-ack', {'body': 'status'}, '2026-12-04T22:59:00+00:00')
                closed = await post('lost-ack', {'body': 'status'}, '2026-12-04T23:01:00+00:00')
                self.assertIn('unconfirmed send', closed['error'])
                self.assertEqual(sum(path.endswith('/lost-ack') for path in sent), 1)
                reopened = await post('lost-ack', {'body': 'status'}, '2026-12-07T13:30:00+00:00')
                self.assertEqual(reopened['event_id'], '$lost-ack')
                self.assertEqual(sum(path.endswith('/lost-ack') for path in sent), 2)

        with tempfile.TemporaryDirectory() as tmp:
            store = NotificationStore(Path(tmp) / 'window.sqlite3')
            store.initialize({'drawer_id': notifications.SOURCE_DRAWER})
            asyncio.run(exercise(store))

    def test_recipient_rule_matches_only_gateway_marked_events(self):
        spec_path = Path(__file__).resolve().parents[1] / 'config/matrix-quiet-push.json'
        rule = json.loads(spec_path.read_text())
        self.assertEqual(rule, {
            'conditions': [{'kind': 'event_property_is',
                            'key': 'content.' + notifications.DEFERRED_PUSH.replace('.', r'\.'), 'value': True}],
            'actions': [],
        })

    def test_digest_reaches_only_the_verified_private_room(self):
        rad, bot = '@rad:matrix.test', '@digest:matrix.test'
        device = 'digest-device'
        sends = []
        state = [
            {'type': 'm.room.member', 'state_key': user, 'content': {'membership': 'join'}}
            for user in (rad, bot)
        ] + [
            {'type': 'm.room.join_rules', 'state_key': '', 'content': {'join_rule': 'invite'}},
            {'type': 'm.room.history_visibility', 'state_key': '', 'content': {'history_visibility': 'joined'}},
        ]

        def upstream(request):
            path = request.url.path
            if path.endswith('/whoami'):
                return httpx.Response(200, json={'user_id': bot, 'device_id': device})
            if path.endswith('/state'):
                return httpx.Response(200, json=state)
            sends.append(path)
            self.assertEqual(request.method, 'PUT')
            self.assertEqual(request.read(), b'{"msgtype":"m.text","body":"one digest","m.mentions":{"user_ids":["@rad:matrix.test"]}}')
            return httpx.Response(200, json={'event_id': '$digest'})

        async def exercise(store):
            nonlocal device
            matrix = notifications.MatrixNotifications(store, 'https://matrix.test', rad, set())
            async with httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as http:
                self.assertEqual(await matrix.send_digest(http, 'digest-token', '!private:matrix.test',
                                                          'stable-txn', 'one digest'), '$digest')
                state.append({'type': 'm.room.member', 'state_key': '@stranger:matrix.test',
                              'content': {'membership': 'invite'}})
                with self.assertRaises(ValueError):
                    await matrix.send_digest(http, 'digest-token', '!private:matrix.test',
                                             'stable-txn', 'one digest')
                state.pop()
                device = 'other-device'
                with self.assertRaisesRegex(ValueError, 'sender or device differs'):
                    await matrix.send_digest(http, 'digest-token', '!private:matrix.test',
                                             'stable-txn', 'one digest')
            self.assertEqual(sends, ['/_matrix/client/v3/rooms/!private:matrix.test/send/m.room.message/stable-txn'])

        with tempfile.TemporaryDirectory() as tmp:
            store = NotificationStore(Path(tmp) / 'window.sqlite3')
            store.initialize({'drawer_id': notifications.SOURCE_DRAWER}, rad, '!private:matrix.test')
            store.initialize(lambda: self.fail('Existing decision should keep its copied source'),
                             rad, '!private:matrix.test')
            with self.assertRaisesRegex(ValueError, 'saved notification recipient'):
                store.initialize({}, '@other:matrix.test', '!private:matrix.test')
            asyncio.run(exercise(store))
