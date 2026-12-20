from datetime import datetime
from email.message import Message
from io import BytesIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import archive_provoz as common
import archive_useky as archive


def epoch(text):
    return int(datetime.fromisoformat(text + '+00:00').timestamp())


START = epoch('2026-12-20T16:00')
NOW = START + 900
PAIR = ['I. P. Pavlova', 'Náměstí Míru', 3, -120]
REVERSE = [PAIR[1], PAIR[0], 4, 200]


def wire(hours):
    return json.dumps({'version': 1, 'hours': hours}, ensure_ascii=False).encode()


class SectionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.other = self.root / 'provoz.json'
        self.other.write_bytes(b'Not this job')

    def tearDown(self):
        self.assertEqual(self.other.read_bytes(), b'Not this job')
        self.assertEqual([], list(self.root.glob('.useky-*')))

    def save(self, data, now=NOW):
        return archive.save(wire(data), self.root, now)

    def path(self, hour):
        return self.root / f'useky-{hour}.json'

    def read(self, hour):
        return json.loads(self.path(hour).read_bytes())

    def test_signed_totals_and_prague_local_date_across_midnight(self):
        at = epoch('2026-12-20T23:00')
        touched = self.save({at-3600: [REVERSE, PAIR], at: [PAIR]}, at)
        self.assertEqual(set(touched), {self.path('23'), self.path('00')})
        self.assertEqual(self.read('23'), {'version': 1, 'hour': '23', 'days': {'2026-12-20': [PAIR, REVERSE]}})
        self.assertEqual(self.read('00')['days'], {'2026-12-21': [PAIR]})
        self.assertEqual(self.save({at-3600: [PAIR, REVERSE], at: [PAIR]}, at), [])

    def test_restart_and_overlapping_windows_never_replace_a_better_sample(self):
        self.save({START: [PAIR, REVERSE]})
        old = self.path('17').read_bytes()
        for rows in ([PAIR], [[*PAIR[:2], 2, 70]], [[*PAIR[:2], 3, 10]], []):
            self.assertEqual(self.save({START: rows}), [])
            self.assertEqual(self.path('17').read_bytes(), old)
        new = [*PAIR[:2], 5, -280]
        self.assertEqual(self.save({START: [new]}), [self.path('17')])
        self.assertEqual(self.read('17')['days']['2026-12-20'], [new, REVERSE])

    def test_autumn_repeat_combines_real_utc_hours_once_spring_skips_two(self):
        at = epoch('2026-10-25T01:00')
        first = {at-3600:[PAIR]}
        self.save(first, at-3000)
        both = {**first, at:[[*PAIR[:2], 7, 344], REVERSE]}
        self.save(both, at+60)
        self.assertEqual(self.read('02')['days']['2026-10-25'], [[*PAIR[:2], 10, 224], REVERSE])
        self.assertEqual(self.save(both, at+1800), [])
        self.assertEqual(self.save({at:both[at]}, at+3400), [])
        spring = epoch('2027-03-28T01:00')
        self.save({spring-3600:[PAIR], spring:[REVERSE]}, spring+60)
        self.assertEqual(self.read('02')['days'], {})
        self.assertEqual(self.read('01')['days'], {'2027-03-28':[PAIR]})
        self.assertEqual(self.read('03')['days'], {'2027-03-28':[REVERSE]})

    def test_keep_today_and_twenty_eight_previous_local_dates(self):
        self.save({START:[PAIR]})
        at = START + 28 * 86400
        self.save({at:[REVERSE]}, at)
        self.assertEqual(set(self.read('17')['days']), {'2026-12-20','2027-01-17'})
        at += 86400 + 3600
        self.save({at:[PAIR]}, at)
        self.assertEqual(self.read('17')['days'], {'2027-01-17':[REVERSE]})

    def test_no_partial_output_from_invalid_empty_stale_or_extra_data(self):
        self.assertEqual(self.save({START - 12 * 3600: [PAIR]}), [])
        self.assertEqual(self.save({}), [])
        for row in ([*PAIR, 'order'], ['A', 'B', 0, 0], ['A','B',True,0], ['A','B',1,False],
                    ['A','B',1.0,12], ['A','B',2,-1801], ['A','B',1,901], ['A','A',1,15],
                    ['A','a\nb',1,10], ['A','<script>',1,10], ['A','X'*101,1,1]):
            with self.subTest(row=row), self.assertRaises(ValueError):
                self.save({START-3600: [PAIR], START:[row]})
        for hours in ({START+1:[PAIR]}, {START+3600:[PAIR]}, {START:[PAIR,PAIR]},
                      {START:{'private':PAIR}}, {START-i*3600:[PAIR] for i in range(13)}):
            with self.assertRaises(ValueError):
                self.save(hours)
        for bad in (b'{"version":1,"hours":{},"id":2}',b'{"version":1,"hours":{},"hours":{}}', b'\xff'):
            with self.assertRaises(ValueError):
                archive.save(bad,self.root,NOW)
        self.assertEqual(list(self.root.iterdir()), [self.other])

    def test_damaged_saved_hour_and_write_failure_leave_file_intact(self):
        self.save({START:[PAIR]})
        before = self.path('17').read_bytes()
        with patch.object(archive.os,'replace',side_effect=OSError), self.assertRaises(OSError):
            self.save({START:[REVERSE]})
        self.assertEqual(self.path('17').read_bytes(),before)
        self.path('23').write_bytes(before)
        with self.assertRaises(ValueError):
            self.save({START-3600:[PAIR], START:[REVERSE]})
        self.assertFalse(self.path('16').exists())
        self.assertEqual(self.path('17').read_bytes(),before)

    def test_only_allowlisted_get_endpoint(self):
        endpoint = 'https://api.kolejnik.cz/api/tram-sections?history=1'
        with patch.object(common.urllib.request, 'build_opener') as build:
            response = BytesIO(wire({START:[PAIR]}))
            response.geturl = lambda: endpoint
            response.status = 200
            response.headers = Message()
            response.headers['Content-Type'] = 'application/json; charset=utf-8'
            opener = build.return_value
            opener.open.return_value = response
            raw = common.fetch(archive.SECTION_URL)
            self.assertEqual(raw, wire({START:[PAIR]}))
            req = opener.open.call_args.args[0]
            self.assertEqual((req.method,req.full_url), ('GET',endpoint))
            with self.assertRaises(ValueError):
                common.fetch('https://api.kolejnik.cz/api/tram-sections')
            self.assertEqual(opener.open.call_count,1)
