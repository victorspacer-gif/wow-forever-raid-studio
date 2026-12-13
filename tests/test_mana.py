"""Regression coverage for the shared CLA/RPB mana evidence export."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from openpyxl import load_workbook

from forever_uses import usage_counts
from main import export, load_config
from mana_data import potion_uses
from report_data import Report
from report_merge import merge_reports
from wcl_client import EVENT_STREAMS, WCLClient
from wcl_v1 import add_event


START = 1928183
STAMP = 1991629


def event(kind, spell, timestamp=STAMP, source=14, target=14, **fields):
    return dict(type=kind, ability=dict(guid=spell, name='Restore Mana' if spell != 1 else 'Heal'),
                timestamp=timestamp, sourceID=source, targetID=target, **fields)


def pool(amount, cap=5665, **fields):
    return dict(type=0, amount=amount, max=cap, **fields)


def make_report(events, *, forever=True, host=None):
    streams = {name: [] for name in EVENT_STREAMS}
    abilities = {}
    for row in events:
        add_event(row, {14, 17}, abilities, streams)
    actors = [dict(id=i, name=f'Healer {i}', type='Player', subType='Shaman') for i in (14, 17)]
    fights = [dict(id=7, name='Gharalis', encounterID=3345, startTime=START, endTime=2108628,
                   friendlyPlayers=[14, 17], friendlySpecs=['Restoration', 'Restoration'])]
    return Report(dict(host=host or ('forever.warcraftlogs.com' if forever else 'classic.warcraftlogs.com'),
                       metadata=dict(code='nbWtLVMfZ9FNyxDm', title='Mana evidence', startTime=0, endTime=2108628,
                                     masterData=dict(gameVersion=7 if forever else 3, actors=actors,
                                                     abilities=list(abilities.values())), fights=fights),
                       streams={key: [dict(data=rows)] for key, rows in streams.items()}), load_config(None))


def records(sheet):
    rows = sheet.iter_rows(min_row=4, values_only=True)
    headers = next(rows)
    return [dict(zip(headers, row)) for row in rows]


class ManaExportTests(unittest.TestCase):
    def check_exports(self, report, check):
        with TemporaryDirectory() as dest:
            for path in export(report, None, load_config(None), Path(dest)):
                with self.subTest(workbook=path.name):
                    workbook = load_workbook(path)
                    try:
                        self.assertNotIn('Healer mana charts', workbook.sheetnames)
                        self.assertNotIn('_mana chart data', workbook.sheetnames)
                        check(workbook)
                    finally:
                        workbook.close()

    def test_forever_tier_and_gain_present_once_in_both_exports(self):
        rage = dict(type=1, amount=500, max=1000)
        anchor = event('resourcechange', 17531, resourceChangeType=0, resourceChange=1823,
                       waste=0, resourceActor=1, classResources=[pool(2739)])
        report = make_report([
            event('cast', 1, STAMP-17, target=17, resourceActor=1, classResources=[rage, pool(1277, cost=380)]),
            event('cast', 1, STAMP-15, target=17, resourceActor=2, classResources=[pool(4000)]),
            event('begincast', 1, STAMP-14, resourceActor=1, classResources=[pool(5100)]),
            event('cast', 17531, target=0, resourceActor=1, classResources=[pool(2739)]),
            anchor, dict(anchor),
            event('cast', 1, STAMP+3, resourceActor=1, classResources=[pool(0, cap=5700)]),
            event('resourcechange', 17530, STAMP+4000, resourceChangeType=0, resourceChange=1100,
                  waste=400, resourceActor=2, classResources=[rage]),
            event('resourcechange', 11903, STAMP+8000, resourceChangeType=1, resourceChange=800,
                  resourceActor=2, classResources=[pool(4400)]),
            event('resourcechange', 11903, STAMP+9000, resourceChangeType=0, resourceChange=800, tick=True),
            event('resourcechange', 123, STAMP+5000, source=99, target=17, resourceChangeType=0,
                  resourceChange=50, resourceActor=1, classResources=[pool(50)]),
        ])

        def check(wb):
            uses = records(wb['Mana potions'])
            self.assertEqual([r['Tier'] for r in uses], ['Major', 'Superior'])
            major, superior = uses
            self.assertEqual((major['Evidence'], major['Fight ID'], major['Fight s'], major['Spell ID']),
                             ('Cast + gain', 7, 63.446, 17531))
            self.assertIn('Diet McWeaksauce', major['Possible items'])
            self.assertEqual((major['Logged change'], major['Waste'], major['Mana at gain'], major['Cap at gain']),
                             (1823, 0, 2739, 5665))
            self.assertEqual((superior['Evidence'], superior['Logged change'], superior['Waste'], superior['Mana at gain']),
                             ('Gain only', 1100, 400, None))
            rows = records(wb['Mana timeline'])
            self.assertEqual([r['Report ms'] for r in rows], sorted(r['Report ms'] for r in rows))
            casts = [r for r in rows if r['Event'] == 'Cast sample']
            self.assertEqual([(r['Mana'], r['Cap'], r['Logged cost']) for r in casts],
                             [(1277, 5665, 380), (2739, 5665, None), (0, 5700, None)])
            transfers = [r for r in rows if r['Spell ID'] == 123]
            self.assertEqual([(r['Actor ID'], r['Logged change'], r['Mana']) for r in transfers], [(17, 50, None)])
            self.assertEqual(sum(r['Logged change'] == 1823 for r in rows), 1)

        self.check_exports(report, check)

    def test_merge_preserves_original_fight_and_report_relative_time(self):
        def team(code, start):
            raw = make_report([event('cast', 17531, target=0, resourceActor=1,
                                     classResources=[pool(2739)])]).raw
            raw['metadata'].update(code=code, startTime=start, endTime=start + 2108628)
            raw['metadata']['fights'][0]['gameZone'] = dict(id=2981, name='Hyjal Summit')
            return raw

        merged = merge_reports(team('AAAAAAAAAAAAAAAA', 0), team('BBBBBBBBBBBBBBBB', 3000000), 2981)

        def check(wb):
            for tab in ('Mana potions', 'Mana timeline'):
                rows = records(wb[tab])
                self.assertEqual([(r['Source report'], r['Fight ID'], r['Report ms'], r['Fight s'], r['Player'])
                                  for r in rows], [('AAAAAAAAAAAAAAAA', 7, STAMP, 63.446, 'Healer 14 [A]'),
                                                    ('BBBBBBBBBBBBBBBB', 7, STAMP, 63.446, 'Healer 14 [B]')])
                self.assertNotEqual(rows[0]['Actor ID'], rows[1]['Actor ID'])

        self.check_exports(Report(merged, load_config(None)), check)

    def test_tbc_super_tier_is_not_inferred_from_gain_and_is_branch_specific(self):
        events = [event('cast', 28499, source=17, target=0),
                  event('resourcechange', 28499, STAMP+1, source=17, target=17,
                        resourceChangeType=0, resourceChange=2693, waste=432),
                  event('resourcechange', 17531, STAMP+5000, resourceChangeType=0,
                        resourceChange=1950, waste=0),
                  event('resourcechange', 12345, STAMP+8000, resourceChangeType=0, resourceChange=1850)]

        def check(wb):
            uses = records(wb['Mana potions'])
            self.assertEqual([r['Tier'] for r in uses], ['Super', 'Major'])
            self.assertIn('Mana Potion Injector', uses[0]['Possible items'])
            self.assertIn('Unstable Mana Potion', uses[1]['Possible items'])
            self.assertEqual((uses[0]['Logged change'], uses[0]['Waste']), (2693, 432))

        self.check_exports(make_report(events, forever=False, host='forever.warcraftlogs.com'), check)
        self.check_exports(make_report(events), lambda wb: self.assertEqual(
            [r['Tier'] for r in records(wb['Mana potions'])], ['Major']))

    def test_cast_only_works_with_old_caches_without_inventing_gain(self):
        report = make_report([event('cast', 11903, target=0),
                              event('resourcechange', 11903, STAMP+2, resourceChange=900)])

        def check(wb):
            use, = records(wb['Mana potions'])
            self.assertEqual((use['Tier'], use['Evidence'], use['Logged change'], use['Waste']),
                             ('Greater', 'Cast only', None, None))
            self.assertEqual(records(wb['Mana timeline']), [])

        self.check_exports(report, check)


    def test_old_cache_effect_only_counts_without_unverified_gain_details(self):
        report = make_report([
            event('resourcechange', 17531, resourceChange=1500),
            event('resourcechange', 16666, resourceChange=1100),
            event('resourcechange', 17530, STAMP+1, resourceChangeType=1, resourceChange=1100),
            event('resourcechange', 16666, STAMP+1, resourceChangeType=1, resourceChange=1100),
            event('resourcechange', 11903, STAMP+2, resourceChange=800, tick=True),
        ])
        whole, boss = usage_counts(report)
        self.assertEqual(dict(whole), {(14, 17531): 1, (14, 16666): 1})
        self.assertEqual(dict(boss), {(14, 7, 17531): 1, (14, 7, 16666): 1})

        def check(wb):
            use, = records(wb['Mana potions'])
            self.assertEqual((use['Tier'], use['Evidence'], use['Logged change'], use['Waste']),
                             ('Major', 'Legacy effect only', None, None))
            self.assertEqual(records(wb['Mana timeline']), [])

        self.check_exports(report, check)

    def test_cast_and_gain_across_fight_boundary_count_once_at_cast(self):
        end = 2108628
        for gain_type in ({}, {'resourceChangeType': 0}):
            with self.subTest(gain_type=gain_type):
                report = make_report([event('cast', 17531, end-1, target=0),
                                      event('resourcechange', 17531, end+1, resourceChange=1823, **gain_type)])
                raw = report.raw
                raw['metadata']['fights'] += [dict(raw['metadata']['fights'][0], id=8,
                                                  startTime=end+1, endTime=end+1000)]
                report = Report(raw, load_config(None))
                use, = potion_uses(report)
                self.assertEqual(report.fight_for(use.event).id, 7)
                self.assertEqual(bool(use.gain), bool(gain_type))


class V2ManaRequestTests(unittest.TestCase):
    def test_requests_detailed_resources_on_casts_and_resources_only(self):
        calls = []

        class CapturingClient(WCLClient):
            def query(self, host, query, variables):
                calls.append((query, variables))
                return dict(events=dict(data=[], nextPageTimestamp=None))

        with CapturingClient('mock', 'mock') as client:
            for stream in ('casts', 'resources', 'damage_taken'):
                with self.subTest(stream=stream):
                    list(client.pages('fresh.warcraftlogs.com', 'nbWtLVMfZ9FNyxDm', 10, *EVENT_STREAMS[stream]))
                    query, variables = calls[-1]
                    self.assertIn('includeResources: $includeResources', query)
                    self.assertEqual(variables['includeResources'], stream in ('casts', 'resources'))


if __name__ == '__main__':
    unittest.main()
