import io
import json
import tempfile
import unittest
from email.message import Message
from pathlib import Path
from unittest.mock import patch

import archive_provoz as archive


START = 1_798_000_000 // 3600 * 3600
NOW = START + 3540


def bucket(hour=START, samples=5, offset=400):
    return {'s': samples, 't': hour + offset, 'l': {'17': [6, 240, 2, 4, 2, 1, 1]},
            'p': [['I. P. Pavlova', 'Náměstí Míru', 3, 120, 1]]}


def wire(hours):
    return json.dumps({'version': 1, 'hours': hours}, ensure_ascii=False).encode()


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.output = self.root / 'provoz.json'
        self.receipt = self.root / 'data-v2.json'
        self.receipt.write_bytes(b'unchanged')
        self.assertTrue(self.save({START: bucket()}))

    def tearDown(self):
        self.assertEqual(self.receipt.read_bytes(), b'unchanged')
        self.assertEqual(set(self.root.iterdir()), {self.receipt, self.output})

    def save(self, hours, now=NOW):
        return archive.save(wire(hours), self.root, now)

    def test_server_restart_cannot_replace_a_more_complete_hour(self):
        before = self.output.read_bytes()
        for data in ({}, {START: bucket()}, {START: bucket(samples=4, offset=800)},
                     {START: bucket(offset=380)}, {START-3600: bucket(START-3600)}):
            self.assertFalse(self.save(data))
            self.assertEqual(self.output.read_bytes(), before)
        self.assertTrue(self.save({START: bucket(samples=6, offset=380)}))
        self.assertTrue(self.save({START: bucket(samples=6, offset=420)}))
        later = START + 3600
        self.assertTrue(self.save({START: bucket(), later: bucket(later)}, NOW+3600))
        self.assertEqual(json.loads(self.output.read_bytes())['hours'],
                         {str(START): bucket(samples=6, offset=420), str(later): bucket(later)})

    def test_exact_rolling_window_in_utc(self):
        previous = {START - i*3600: bucket(START - i*3600) for i in range(672)}
        self.output.write_bytes(wire(previous))
        next_hour = START + 3600
        self.assertTrue(self.save({next_hour: bucket(next_hour)}, NOW+3600))
        saved = json.loads(self.output.read_bytes())
        self.assertEqual(len(saved['hours']), 672)
        self.assertEqual(min(map(int, saved['hours'])), next_hour-671*3600)
        self.assertEqual(max(map(int, saved['hours'])), next_hour)

    def test_rejects_entire_batch_before_writing(self):
        before = self.output.read_bytes()
        invalid = [
            {'token':'hidden'}, {'s':True}, {'s':0}, {'s':61}, {'s':12},
            {'t':START-1}, {'t':START+3600}, {'t':NOW+40}, {'l':{}}, {'p':None},
            {'p':[['A', 'B', 1, 120, 1]]}, {'p':[['A', 'B', 3, 80, 0]]},
            {'p':[['A', 'B', 3, 220, 1]]}, {'p':[['A', 'A', 3, 120, 1]]},
            {'p':[['A', 'B', 3, 120, 1]]*2},
            {'p':[['X'+str(i), 'B', 3, 120, 1] for i in range(13)]},
            {'l':{'01':bucket()['l']['17']}}, {'l':{'101':bucket()['l']['17']}},
        ]
        for name in ('', ' ', 'A'*101, 'A\nB', '<script>', 'example@example.cz', '12345', 'A\u202eB'):
            invalid.append({'p':[[name, 'Most', 3, 120, 1]]})
        for row in ([1], [1,100,0,0,0,0,0], [1,3601,1,1,1,0,0], [0,0,0,0,0,0,0],
                    [1,0,0,1,1,1,0], [True,0,0,1,1,0,0], [1,0,0,1,2,-1,0],
                    [1.0,0,0,1,1,0,0], [5,89,1,2,2,0,0]):
            invalid.append({'l':{'13':row}, 'p':[]})
        for patch_fields in invalid:
            with self.subTest(patch=patch_fields), self.assertRaises(ValueError):
                self.save({START: {**bucket(samples=6), **patch_fields}, START-3600: bucket(START-3600)})
        for raw in (b'{}', b'\xff', b'[]', b'{"version":true,"hours":{}}',
                    b'{"version":1,"hours":{},"meta":1}', b'{"version":1,"hours":{},"hours":{}}',
                    wire({START+15:bucket()}), wire({str(START)+' ':bucket()})):
            with self.assertRaises(ValueError):
                archive.save(raw, self.root, NOW)
        self.assertEqual(before, self.output.read_bytes())

    def test_no_placeholder_after_empty_or_expired_first_response(self):
        self.output.unlink()
        self.assertFalse(self.save({}))
        expired = START - 672*3600
        self.assertFalse(self.save({expired:bucket(expired)}))
        self.assertFalse(self.output.exists())
        # A line without delay data can still provide real interval statistics.
        self.assertTrue(self.save({START:{**bucket(),'l':{'5':[0,0,0,2,1,0,1]},'p':[]}}))

    def test_atomic_failure_and_invalid_existing_archive(self):
        before = self.output.read_bytes()
        with patch.object(archive.os,'replace',side_effect=OSError), self.assertRaises(OSError):
            self.save({START:bucket(samples=6)})
        self.assertEqual(before, self.output.read_bytes())
        self.output.write_bytes(b'broken')
        with self.assertRaises(ValueError):
            self.save({START:bucket(samples=6)})
        self.assertEqual(self.output.read_bytes(), b'broken')

    def test_only_exact_public_get_without_redirects_or_truncation(self):
        data = wire({START:bucket()})
        with patch.object(archive.urllib.request, 'build_opener') as build:
            opener = build.return_value
            def response(status=200, url=archive.URL, mime='application/json; charset=utf-8', length=len(data)):
                obj = io.BytesIO(data)
                obj.status = status
                obj.geturl = lambda: url
                obj.headers = Message()
                obj.headers['Content-Type'] = mime
                obj.headers['Content-Length'] = str(length)
                opener.open.return_value = obj
            response()
            self.assertEqual(archive.fetch(), data)
            req = opener.open.call_args.args[0]
            self.assertEqual((req.full_url, req.method), ('https://api.kolejnik.cz/api/tram-stats', 'GET'))
            with self.assertRaises(ValueError):
                build.call_args.args[0].redirect_request(None,None,301,'',None,'https://other.invalid/')
            for change in ({'status':302}, {'url':'https://other.invalid/'}, {'mime':'text/html'},
                           {'length':len(data)+1}, {'length':archive.MAX_BYTES+1}):
                response(**change)
                with self.assertRaises(ValueError):
                    archive.fetch()
