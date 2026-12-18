from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from openpyxl import load_workbook

from service import generate, make_request
from test_merge import fixture
from wcl_client import EVENT_STREAMS, write_cache
from wcl_v1 import add_event


class DeathEvidenceTests(unittest.TestCase):
    def test_feigned_death_is_excluded_but_two_real_deaths_in_one_pull_count(self):
        raw = fixture('A'*16, 'Hunter')
        raw['metadata']['masterData']['actors'][0]['subType'] = 'Hunter'
        for version in (1, 2):
            with self.subTest(version=version), TemporaryDirectory() as folder:
                root = Path(folder)
                streams = {name: [] for name in EVENT_STREAMS}
                for i, feign in enumerate((True, False, None)):
                    event = dict(type='death', timestamp=10400 + i*1000, targetID=1, fight=1)
                    if feign is not None:
                        event['feign'] = feign
                    if version == 1:
                        add_event(event, {1, 2, 4}, {}, streams)
                    else:
                        streams['deaths'].append(event)
                raw['streams'] = {name: [dict(data=rows)] for name, rows in streams.items()}
                code = raw['metadata']['code']
                write_cache(root / f'{code}.json', raw)
                req = make_request(code, '', '', True, False, root, root/'out')
                rpb, _ = generate(req)
                with rpb.open('rb') as handle:
                    book = load_workbook(handle)
                    self.addCleanup(book.close)
                    sheet = next(s for s in book if s['A2'].value == 'Deaths on boss pulls'
                                 and any(c.value == 'Hunter' for c in s[1]))
                    col = next(c.column for c in sheet[1] if c.value == 'Hunter')
                    self.assertEqual(sheet.cell(2, col).value, 2)

    def test_old_v1_cache_warns_that_feign_death_cannot_be_recovered(self):
        raw = fixture('A'*16, 'Alpha')
        raw['source_api'] = 'Warcraft Logs v1'
        for stream in EVENT_STREAMS:
            raw['streams'].setdefault(stream, [dict(data=[])])
        with TemporaryDirectory() as folder:
            root = Path(folder)
            code = raw['metadata']['code']
            write_cache(root / f'{code}.json', raw)
            req = make_request(code, '', '', True, False, root, root/'out')
            messages = []
            generate(req, progress=messages.append)
            self.assertTrue(any('Feign Death' in msg and 'Force refresh' in msg for msg in messages), messages)

    def test_cli_warns_when_exporting_an_old_v1_cache(self):
        code = 'A'*16
        raw = fixture(code, 'Alpha')
        raw['source_api'] = 'Warcraft Logs v1'
        for stream in EVENT_STREAMS:
            raw['streams'].setdefault(stream, [dict(data=[])])
        with TemporaryDirectory() as folder:
            root = Path(folder)
            write_cache(root / f'{code}.json', raw)
            cli = Path(__file__).resolve().parents[1] / 'exporter' / 'main.py'
            result = subprocess.run([sys.executable, str(cli), code, '--offline', '--cache-dir', str(root),
                                     '--output-dir', str(root / 'out')], capture_output=True, text=True, check=True)
            self.assertIn('Feign Death', result.stderr)
            self.assertIn('--refresh', result.stderr)
