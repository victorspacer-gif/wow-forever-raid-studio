from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from openpyxl import Workbook, load_workbook

from cla_builder import timeline

import service
from main import load_config
from report_data import Report
from report_merge import merge_reports, scope_report
from test_merge import fixture
from wcl_client import EVENT_STREAMS, write_cache


class ZoneExportTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.a = fixture('AAAAAAAAAAAAAAAA', 'Alpha')
        self.a['metadata']['fights'][0]['name'] = 'First boss'
        self.a['metadata']['fights'][1]['name'] = 'Outside selected zone'
        self.a['metadata']['masterData']['actors'].append(
            dict(id=7, name='Outside Player', type='Player', subType='Mage'))
        self.a['metadata']['fights'][1]['friendlyPlayers'] = [7]
        self.a['streams']['damage_done'][0]['data'][1]['sourceID'] = 7

    def cache(self, raw):
        for name in EVENT_STREAMS:
            raw['streams'].setdefault(name, [dict(data=[])])
        write_cache(self.root / (raw['metadata']['code'] + '.json'), raw)

    def request(self, *reports):
        for raw in reports:
            self.cache(raw)
        codes = [raw['metadata']['code'] for raw in reports]
        return service.make_request(codes[0], codes[1] if len(codes) == 2 else '', '', True,
                                    False, self.root, self.root / 'out')

    def test_single_lookup_uses_numeric_fight_zones_not_report_zone(self):
        choices, _ = service.inspect_single(self.request(self.a))
        self.assertEqual({zone.id: (zone.pulls, zone.fights) for zone in choices},
                         {2981: ((1,), (2,)), 1: ((1,), (1,))})

    def test_both_single_workbooks_exclude_other_zone_without_overwriting_full_export(self):
        req = self.request(self.a)
        full = service.generate(req)
        scoped = service.generate(req, 2981)
        for full_path, scoped_path in zip(full, scoped):
            self.assertNotEqual(full_path, scoped_path)
            self.assertTrue(full_path.is_file())
            self.assertIn('_Z2981.xlsx', scoped_path.name)
            with self.subTest(file=scoped_path.name):
                book = load_workbook(scoped_path)
                self.addCleanup(book.close)
                self.assertIn('Zone 2981', book.active['A2'].value)
                values = {cell.value for sheet in book for row in sheet for cell in row
                          if isinstance(cell.value, str)}
                self.assertNotIn('Outside Player', values)
                self.assertFalse(any('Outside selected zone' in value for value in values))

    def test_single_invalid_zone_errors_without_exporting(self):
        req = self.request(self.a)
        for zone in (3002, True, '2981'):
            with self.subTest(zone=zone), self.assertRaisesRegex(ValueError, 'zone ID'):
                service.generate(req, zone)
        self.assertFalse(req.output.exists())

    def test_filter_untagged_events_and_reset_auras_at_removed_fights(self):
        a = self.a
        a['summary']['damageActivity'] = {'entries': [{'id': 1, 'activeTime': 99999}]}
        a['streams']['damage_done'][0]['data'][0].pop('fight')
        a['streams']['damage_done'][0]['data'][1].pop('fight')
        a['streams']['buffs'] = [{'data': [dict(timestamp=10050, type='applybuff', fight=1,
                                               sourceID=1, targetID=1, abilityGameID=17626)]}]
        scoped = scope_report(a, 2981)
        report = Report(scoped, load_config(None))
        self.assertEqual([e['fight'] for e in report.events('damage_done')], [1, 3])
        self.assertTrue(report.aura_present(1, {17626}, 11000))
        self.assertFalse(report.aura_present(1, {17626}, 31000))
        self.assertNotIn('damageActivity', scoped['summary'])
        self.assertIn('damageActivity', a['summary'])
        self.assertEqual(report.url, 'https://forever.warcraftlogs.com/reports/AAAAAAAAAAAAAAAA')

    def test_split_night_union_keeps_different_bosses_original_links_and_one_roster(self):
        b = fixture('BBBBBBBBBBBBBBBB', 'Alpha', start=140000)
        b['metadata']['fights'][0].update(name='Second boss', encounterID=123)
        req = self.request(self.a, b)
        for zone in service.inspect_pair(req, same_team=True)[0]:
            if zone.id == 2981:
                self.assertFalse(zone.common_encounters)
                break
        else:
            self.fail('No shared split-night zone')
        for path in service.generate(req, 2981, same_team=True):
            book = load_workbook(path)
            self.addCleanup(book.close)
            self.assertIn('SameTeam_Z2981', path.name)
            source = book['Merge sources']
            self.assertEqual((source['C1'].value, source['A4'].value), (2981, 'Log'))
            pulls = {source[f'E{i}'].value: source[f'F{i}'].hyperlink.target
                     for i in range(9, source.max_row + 1)}
            self.assertEqual(source.max_row, 12)
            self.assertTrue(pulls['First boss'].endswith('/AAAAAAAAAAAAAAAA#fight=1'))
            self.assertTrue(pulls['Second boss'].endswith('/BBBBBBBBBBBBBBBB#fight=1'))
            self.assertNotIn('Outside selected zone', pulls)
            if 'General' in book:
                self.assertEqual({c.value for c in book['General'][1][1:] if c.value}, {'Alpha', 'Alpha Tank'})

    def test_split_night_rejects_overlap_even_when_the_bosses_differ(self):
        b = fixture('BBBBBBBBBBBBBBBB', 'Alpha')
        b['metadata']['fights'][0]['encounterID'] = 123
        req = self.request(self.a, b)
        with self.assertRaisesRegex(ValueError, 'overlapping fight times'):
            service.generate(req, 2981, same_team=True)
        self.assertFalse(req.output.exists())

    def test_scoped_empty_roster_uses_retained_events_not_the_report_roster(self):
        for fight in self.a['metadata']['fights']:
            if fight['gameZone']['id'] == 2981:
                fight['friendlyPlayers'] = []
        report = Report(scope_report(self.a, 2981), load_config(None))
        self.assertEqual({report.actor(who) for who in report.players}, {'Alpha', 'Alpha Tank'})

    def test_zone_export_retains_roles_but_not_whole_report_gear_or_activity(self):
        for fight in self.a['metadata']['fights']:
            fight['friendlySpecs'] = ['', '']
        self.a['summary']['playerDetails'] = {'healers': [{'id': 1, 'specs': ['Holy'],
            'combatantInfo': {'gear': [{'id': 999999, 'name': 'Unscoped item'}]}}]}
        self.a['summary']['damageActivity'] = {'entries': [{'id': 1, 'activeTime': 99999}]}
        other = fixture('BBBBBBBBBBBBBBBB', 'Alpha', start=140000)
        for fight in other['metadata']['fights']:
            fight['friendlySpecs'] = ['', '']
        for raw in (scope_report(self.a, 2981), merge_reports(self.a, other, 2981, same_team=True)):
            report = Report(raw, load_config(None))
            who = next(p for p in report.players if report.actor(p) == 'Alpha')
            self.assertEqual(report.roles[who], 'Healer')
            self.assertNotIn(999999, report.gear_names)
            self.assertNotIn('damageActivity', raw['summary'])

    def test_untagged_event_survives_an_ended_nested_fight(self):
        self.a['metadata']['fights'][0]['endTime'] = 29000
        self.a['streams']['damage_done'][0]['data'].append(dict(timestamp=28000, type='damage',
            sourceID=1, targetID=3, abilityGameID=10, amount=100))
        report = Report(scope_report(self.a, 2981), load_config(None))
        self.assertIn((28000, 1), [(e['timestamp'], e['fight']) for e in report.events('damage_done')])

    def test_late_tagged_aura_cannot_enter_the_second_log(self):
        self.a['streams']['buffs'] = [{'data': [dict(timestamp=35001, type='applybuff', fight=3,
            sourceID=1, targetID=1, abilityGameID=17626)]}]
        other = fixture('BBBBBBBBBBBBBBBB', 'Alpha', start=140000)
        report = Report(merge_reports(self.a, other, 2981, same_team=True), load_config(None))
        who = next(p for p in report.players if report.actor(p) == 'Alpha')
        self.assertFalse(report.aura_present(who, {17626}, report.fights[-2].start + 400))

    def test_cache_scope_cannot_change_an_unscoped_export_filename(self):
        for injected in (2981, 'subdir/../../elsewhere'):
            with self.subTest(injected=injected):
                req = self.request(dict(self.a, zone_scope=injected))
                for path in service.generate(req):
                    self.assertTrue(path.name.endswith('_AAAAAAAAAAAAAAAA.xlsx'))

    def test_tbc_comparison_stays_filtered_with_a_forever_primary(self):
        book = Workbook()
        conf = load_config(None)
        other = fixture('BBBBBBBBBBBBBBBB', 'Beta', era=3)
        timeline(book.active, Report(self.a, conf), Report(other, conf), 'Hyjal Summit')
        self.assertNotIn('Other', [c.value for c in book.active['J']])

    def test_split_night_accepts_trash_only_shard_in_tbc(self):
        a, b = (fixture(code, 'Alpha', start=start, era=3) for code, start in
                (('AAAAAAAAAAAAAAAA', 100000), ('BBBBBBBBBBBBBBBB', 140000)))
        b['metadata']['fights'][0]['encounterID'] = 0
        for raw in (a, b):
            raw['metadata']['masterData']['actors'][0]['server'] = 'Known Realm'
        req = self.request(a, b)
        choice = next(z for z in service.inspect_pair(req, same_team=True)[0] if z.id == 2981)
        self.assertEqual(choice.pulls, (1, 0))
        for path in service.generate(req, choice.id, same_team=True):
            book = load_workbook(path)
            self.addCleanup(book.close)
            self.assertEqual(book['Merge sources']['A1'].value, 'TBC Classic · Combined raid')
        b['metadata']['fights'] = [b['metadata']['fights'][0]]
        req = self.request(a, b)
        self.assertTrue(all(path.is_file() for path in service.generate(req, same_team=True)))

    def test_tbc_missing_realms_do_not_merge_same_named_characters(self):
        later = fixture('BBBBBBBBBBBBBBBB', 'Alpha', start=140000, era=3)
        earlier = fixture('AAAAAAAAAAAAAAAA', 'Alpha', era=3)
        for raw in (earlier, later):
            raw['metadata']['masterData']['actors'][1]['server'] = 'Known Realm'
        report = Report(merge_reports(earlier, later, 2981, same_team=True), load_config(None))
        names = [report.actor(p) for p in report.players]
        self.assertEqual(len([name for name in names if name.startswith('Alpha-')]), 2)
        self.assertEqual(names.count('Alpha Tank'), 1)

    def test_split_night_refuses_shared_name_without_shared_numeric_zone(self):
        b = fixture('BBBBBBBBBBBBBBBB', 'Alpha', start=140000, zone=4567)
        for raw in (self.a, b):
            raw['metadata']['fights'] = raw['metadata']['fights'][:1]
        req = self.request(self.a, b)
        with self.assertRaisesRegex(ValueError, 'No matching numeric fight-zone ID'):
            service.inspect_pair(req, same_team=True)
