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

    def test_split_night_retains_different_bosses_and_deduplicates_matching_trash(self):
        b = fixture('BBBBBBBBBBBBBBBB', 'Alpha')
        b['metadata']['fights'][0].update(encounterID=123, startTime=16000, endTime=19000)
        b['streams']['damage_done'][0]['data'][0]['timestamp'] = 16300
        req = self.request(self.a, b)
        for path in service.generate(req, 2981, same_team=True):
            with self.subTest(workbook=path.name):
                book = load_workbook(path)
                self.addCleanup(book.close)
                source = book['Merge sources']
                self.assertEqual([source[f'D{row}'].value for row in range(9, source.max_row + 1)],
                                 [77, None, 123])
                self.assertEqual(book['Overlap decisions'].max_row, 3)

    def test_shared_combat_with_different_fight_labels_cannot_enter_combined_totals(self):
        b = fixture('B'*16, 'Alpha')
        for raw in (self.a, b):
            raw['streams']['deaths'] = [dict(data=[dict(type='death', timestamp=10400,
                                                        targetID=1, fight=1)])]
        for encounter in (0, 123):
            b['metadata']['fights'][0].update(encounterID=encounter, name='Different recording label')
            for same_team in (False, True):
                with self.subTest(encounter=encounter, same_team=same_team):
                    # Keep a real boss in both logs so the independent zone is selectable.
                    b['metadata']['fights'] = b['metadata']['fights'][:3] + [dict(
                        b['metadata']['fights'][0], id=4, encounterID=124, startTime=40000, endTime=45000)]
                    req = self.request(self.a, b)
                    with self.assertRaisesRegex(ValueError, r'overlap.*A{16}.*fight 1.*B{16}.*fight 1'):
                        service.generate(req, 2981, same_team=same_team)
                    self.assertFalse(req.output.exists())

    def test_split_night_does_not_trust_disjoint_rosters_when_events_show_a_shared_player(self):
        b = fixture('B'*16, 'Alpha')
        b['metadata']['masterData']['actors'].append(dict(id=8, name='Substitute', type='Player', subType='Mage'))
        b['metadata']['fights'][0].update(friendlyPlayers=[8], encounterID=123)
        # Alpha's damage event names the actual participant even when a pull roster omits them.
        with self.assertRaisesRegex(ValueError, 'overlap'):
            service.generate(self.request(self.a, b), 2981, same_team=True)

    def test_touching_fight_edges_with_events_from_both_logs_refuse_double_counting(self):
        b = fixture('B'*16, 'Alpha', start=105000)
        for raw, timestamp in ((self.a, 15000), (b, 10000)):
            raw['metadata']['fights'] = raw['metadata']['fights'][:1]
            raw['streams']['deaths'] = [dict(data=[dict(type='death', timestamp=timestamp,
                                                        targetID=1, fight=1)])]
        for zone in (None, 2981):
            with self.subTest(zone=zone), self.assertRaisesRegex(ValueError, 'overlap'):
                service.generate(self.request(self.a, b), zone, same_team=True)

    def test_matching_death_slightly_skewed_across_a_shared_boundary_is_not_added(self):
        b = fixture('B'*16, 'Alpha', start=105001)
        for raw, timestamp in ((self.a, 15000), (b, 10000)):
            raw['metadata']['fights'] = raw['metadata']['fights'][:1]
            raw['streams']['deaths'] = [dict(data=[dict(type='death', timestamp=timestamp,
                                                        targetID=1, fight=1)])]
        for zone in (None, 2981):
            with self.subTest(zone=zone), self.assertRaisesRegex(ValueError, 'overlap'):
                merge_reports(self.a, b, zone, same_team=True)

    def test_matching_boundary_events_override_incomplete_pull_rosters(self):
        b = fixture('B'*16, 'Alpha', start=105001)
        for id_, raw, timestamp in ((8, self.a, 15000), (9, b, 10000)):
            raw['metadata']['fights'] = [raw['metadata']['fights'][i] for i in (0, 2)]
            raw['metadata']['masterData']['actors'].append(dict(id=id_, name=f'Sub{id_}', type='Player', subType='Mage'))
            raw['metadata']['fights'][0]['friendlyPlayers'] = [1, 8] if raw is self.a else [9]
            raw['streams']['deaths'] = [dict(data=[dict(type='death', timestamp=timestamp, targetID=1, fight=1)])]
            raw['streams']['damage_done'][0]['data'][0]['timestamp'] = timestamp
        for zone in (None, 2981):
            with self.subTest(zone=zone), self.assertRaisesRegex(ValueError, 'overlap'):
                merge_reports(self.a, b, zone, same_team=True)

    def test_matching_standalone_absorb_across_boundary_is_not_added(self):
        b = fixture('B'*16, 'Alpha', start=105001)
        for raw, timestamp in ((self.a, 15000), (b, 10000)):
            raw['metadata']['fights'] = raw['metadata']['fights'][:1]
            raw['streams']['extras'] = [dict(data=[dict(type='absorbed', timestamp=timestamp, sourceID=1,
                                                       targetID=2, amount=500, abilityGameID=10901, fight=1)])]
        for zone in (None, 2981):
            with self.subTest(zone=zone), self.assertRaisesRegex(ValueError, 'overlap'):
                merge_reports(self.a, b, zone, same_team=True)

    def test_same_named_players_on_known_different_realms_are_not_boundary_witnesses(self):
        b = fixture('B'*16, 'Alpha', start=105001)
        for raw, timestamp, realm in ((self.a, 15000, 'East'), (b, 10000, 'West')):
            raw['metadata']['masterData']['actors'][0]['server'] = realm
            raw['streams']['deaths'] = [dict(data=[dict(type='death', timestamp=timestamp, targetID=1, fight=1)])]
        result = merge_reports(self.a, b, 2981)
        self.assertEqual(len(result['streams']['deaths'][0]['data']), 2)

    def test_events_alone_do_not_prove_that_aliased_overlapping_rosters_are_disjoint(self):
        b = fixture('B'*16, 'Alias')
        for raw in (self.a, b):
            raw['metadata']['fights'][0].update(friendlyPlayers=[])
        b['metadata']['fights'][0]['encounterID'] = 123
        with self.assertRaisesRegex(ValueError, 'overlap'):
            merge_reports(self.a, b, 2981)

    def test_shared_player_outside_overlap_does_not_block_independent_combat(self):
        b = fixture('B'*16, 'Beta', start=103000)
        b['metadata']['fights'][0]['encounterID'] = 123
        for raw, stamp in ((self.a, 10030), (b, 13030)):
            raw['metadata']['masterData']['actors'].append(dict(id=8, name='Visitor', type='Player', subType='Mage'))
            events = raw['streams']['damage_done'][0]['data']
            events.append(dict(events[0], timestamp=stamp, sourceID=8))
        self.a['streams']['damage_done'][0]['data'][0]['timestamp'] = 13300
        result = merge_reports(self.a, b, 2981)
        self.assertEqual(len(result['merge']['fights']), 4)

    def test_unfinished_cast_is_not_overlapping_completed_combat(self):
        b = fixture('B'*16, 'Alpha', start=104900)
        b['metadata']['fights'] = b['metadata']['fights'][:1]
        self.a['metadata']['fights'] = self.a['metadata']['fights'][:1]
        self.a['streams']['damage_done'][0]['data'][0]['timestamp'] = 14950
        b['streams']['casts'] = [dict(data=[dict(type='begincast', timestamp=10030,
                                                sourceID=1, fight=1, abilityGameID=10)])]
        result = merge_reports(self.a, b, 2981, same_team=True)
        self.assertEqual(len(result['merge']['fights']), 2)

    def test_confirmed_duplicate_does_not_multiply_saved_workbook_totals(self):
        a, b, c = (fixture(letter*16, 'Alpha') for letter in 'ABC')
        c['metadata']['startTime'] += 60000
        for index, raw in enumerate((a, b, c)):
            player = index + 10
            raw['metadata']['masterData']['actors'][0]['id'] = player
            raw['metadata']['fights'][0]['friendlyPlayers'] = [player, 2]
            raw['metadata']['fights'][2]['friendlyPlayers'] = [player, 2]
            for event in raw['streams']['damage_done'][0]['data']:
                if event['sourceID'] == 1:
                    event['sourceID'] = player
            for stream, kind, extra in (
                ('deaths', 'death', dict(targetID=player)),
                ('damage_taken', 'damage', dict(targetID=player, amount=27)),
                ('healing', 'heal', dict(targetID=player, amount=45, overheal=5)),
                ('interrupts', 'interrupt', {}),
            ):
                event = dict(timestamp=10400, type=kind, fight=1, sourceID=player, abilityGameID=10) | extra
                raw['streams'][stream] = [dict(data=[event])]
            death = raw['streams']['deaths'][0]['data']
            death.append(dict(death[0], timestamp=30400, fight=3))
            if raw is c:
                death.append(dict(death[0], timestamp=13300))  # A genuine second death in one pull.
            self.cache(raw)
        req = service.make_request('A'*16, 'B'*16, '', True, False, self.root, self.root / 'out',
                                   additional_reports=('C'*16,))
        for path in service.generate(req, 2981, same_team=True):
            book = load_workbook(path)
            self.addCleanup(book.close)
            self.assertEqual(book['Overlap decisions'].max_row, 4)
            if 'General' in book:
                sheet = next(s for s in book if s['A2'].value == 'Deaths on boss pulls' and
                             'Alpha' in {cell.value for cell in s[1]})
                col = next(cell.column for cell in sheet[1] if cell.value == 'Alpha')
                values = {sheet.cell(row, 1).value: sheet.cell(row, col).value for row in range(2, 13)}
                self.assertEqual({label: values[label] for label in (
                    'Deaths on boss pulls', 'Deaths on trash', 'Damage done', 'Effective healing',
                    'Overhealing', 'Damage taken', 'Interrupts')}, {
                    'Deaths on boss pulls': 3, 'Deaths on trash': 2, 'Damage done': 200,
                    'Effective healing': 90, 'Overhealing': 10, 'Damage taken': 54, 'Interrupts': 2,
                })

    def test_split_night_keeps_full_pull_instead_of_partial_on_either_side(self):
        b = fixture('BBBBBBBBBBBBBBBB', 'Alpha')
        # The same boss was logged partway through by A; B has the full kill.
        a = self.a
        a['metadata']['fights'][0].update(startTime=12000, endTime=14000, kill=False)
        a['streams']['damage_done'][0]['data'][0].update(timestamp=12500, amount=9999)
        a['metadata']['fights'].append(dict(a['metadata']['fights'][0], id=4, encounterID=90,
                                            startTime=40000, endTime=45000))
        b['metadata']['fights'].append(dict(b['metadata']['fights'][0], id=5, encounterID=91,
                                            startTime=50000, endTime=55000))
        b['metadata']['startTime'] += 2000
        for fight in b['metadata']['fights']:
            fight['startTime'] -= 2000
            fight['endTime'] -= 2000
        for event in b['streams']['damage_done'][0]['data']:
            event['timestamp'] -= 2000
        req = self.request(a, b)
        for path in service.generate(req, 2981, same_team=True):
            book = load_workbook(path)
            self.addCleanup(book.close)
            audit = book['Overlap decisions']
            self.assertTrue(audit['B3'].hyperlink.target.endswith('/BBBBBBBBBBBBBBBB#fight=1'))
            self.assertTrue(audit['C3'].hyperlink.target.endswith('/AAAAAAAAAAAAAAAA#fight=1'))
            self.assertIn('coverage', audit['D3'].value)
        for left, right in ((a,b), (b,a)):
            raw = merge_reports(left, right, 2981, same_team=True)
            report = Report(raw, load_config(None))
            self.assertEqual({f.encounter for f in report.bosses}, {77, 90, 91})
            self.assertEqual(sum(f.encounter == 77 for f in report.bosses), 1)
            self.assertNotIn(9999, [e['amount'] for e in report.events('damage_done')])

    def test_split_night_tiebreak_counts_only_fights_in_selected_zone(self):
        a = self.a
        b = fixture('BBBBBBBBBBBBBBBB', 'Alpha')
        b['metadata']['fights'].append(dict(b['metadata']['fights'][0], id=5, encounterID=91,
                                            startTime=50000, endTime=55000))
        for fight_id in (6, 7, 8):
            a['metadata']['fights'].append(dict(a['metadata']['fights'][1], id=fight_id,
                                                startTime=fight_id*10000, endTime=fight_id*10000+5000))
        raw = merge_reports(a, b, 2981, same_team=True)
        self.assertEqual([f['source'] for f in raw['merge']['fights']], ['B', 'B', 'B'])
        self.assertEqual(len(raw['merge']['sources']), 2)
        self.assertEqual(len(raw['merge']['overlaps']), 2)

    def test_split_night_keeps_a_distinct_later_wipe_on_the_same_boss(self):
        b = fixture('BBBBBBBBBBBBBBBB', 'Alpha', start=104900)
        b['metadata']['fights'][0]['kill'] = False
        raw = merge_reports(self.a, b, 2981, same_team=True)
        report = Report(raw, load_config(None))
        self.assertEqual([f.encounter for f in report.bosses], [77, 77])
        self.assertEqual(raw['merge']['overlaps'], [])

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

    def test_four_nights_export_in_chronological_order_with_original_links(self):
        logs = [fixture(letter * 16, 'Alpha', start=100000 + i * 86400000,
                        zone=2981 if i < 3 else 4567) for i, letter in enumerate('ABCD')]
        for i, raw in enumerate(logs):
            raw['metadata']['fights'][0]['encounterID'] = 77 + i
            self.cache(raw)
        codes = [raw['metadata']['code'] for raw in logs]
        req = service.make_request(codes[3], codes[1], '', True, False, self.root, self.root / 'out',
                                   additional_reports=(codes[0], codes[2]))
        for path in service.generate(req, same_team=True):
            book = load_workbook(path)
            self.addCleanup(book.close)
            sources = book['Merge sources']
            self.assertEqual([sources[f'B{i}'].value for i in range(5, 9)], codes)
            for letter, code in zip('ABCD', codes):
                self.assertIn(f'Log {letter}:', book.active['A2'].value)
                self.assertTrue(any(c.hyperlink and c.hyperlink.target.endswith(f'/{code}#fight=1')
                                    for c in sources['F']))
            self.assertEqual([book['Raid match'].cell(4,c).value for c in (3,5,7,9)],
                             [f'Log {letter} pulls' for letter in 'ABCD'])
            if 'General' in book:
                self.assertIn('Alpha', {c.value for c in book['General'][1][1:]})
                self.assertEqual(len([c for c in book['General'][1][1:] if c.value == 'Alpha']), 1)

    def test_multi_night_rejects_overlap_between_nonadjacent_report_starts(self):
        from report_merge import merge_raid_nights
        a = fixture('A'*16, 'Alpha')
        b = fixture('B'*16, 'Alpha', start=150000)
        c = fixture('C'*16, 'Alpha', start=220000)
        a['metadata']['fights'].append(dict(a['metadata']['fights'][0], id=6,
                                            startTime=130000, endTime=135000))
        with self.assertRaisesRegex(ValueError, 'AAAAAAAAAAAAAAAA and CCCCCCCCCCCCCCCC overlap'):
            merge_raid_nights([a,b,c])

    def test_multi_night_rejects_a_mixed_game_or_disconnected_roster(self):
        from report_merge import merge_raid_nights
        a = fixture('A'*16, 'Alpha')
        b = fixture('B'*16, 'Alpha', start=150000)
        for name, era, expected in (('Alpha', 3, 'same game'), ('Beta', 7, 'No shared character')):
            c = fixture('C'*16, name, start=220000, era=era)
            with self.subTest(name=name, era=era), self.assertRaisesRegex(ValueError, expected):
                merge_raid_nights([a,b,c])

    def test_split_night_keeps_overlapping_pulls_with_disjoint_rosters(self):
        a = self.a
        b = fixture('B'*16, 'Beta')
        for raw in (a,b):
            raw['metadata']['masterData']['actors'].append(dict(id=8, name='Shared', type='Player', subType='Mage'))
            raw['metadata']['fights'].append(dict(raw['metadata']['fights'][2], id=5,
                startTime=40000 if raw is a else 50000, endTime=45000 if raw is a else 55000,
                friendlyPlayers=[8]))
        for path in service.generate(self.request(a,b), 2981, same_team=True):
            book = load_workbook(path)
            self.addCleanup(book.close)
            self.assertEqual(sum(c.value == 77 for c in book['Merge sources']['D']), 2)
            self.assertIn('Overlap review', book.sheetnames)

    def test_split_night_deduplicates_partial_trash_with_a_matching_roster(self):
        b = fixture('B'*16, 'Alpha')
        b['metadata']['fights'][2]['endTime'] = 33000
        merged = merge_reports(self.a, b, 2981, same_team=True)
        self.assertEqual(len(merged['merge']['fights']), 2)
        self.assertEqual(len(merged['merge']['overlaps']), 2)

    def test_explicit_host_mismatch_in_a_third_cached_report_is_rejected(self):
        from wcl_client import WCLError
        a,b,c = (fixture(letter*16, 'Alpha', start=100000+i*86400000) for i,letter in enumerate('ABC'))
        for raw in (a,b,c):
            self.cache(raw)
        req = service.make_request('A'*16, 'B'*16, '', True, False, self.root, self.root/'out',
                                   additional_reports=('https://fresh.warcraftlogs.com/reports/'+'C'*16,))
        with self.assertRaisesRegex(WCLError, 'different Warcraft Logs host'):
            service.generate(req, same_team=True)

    def test_split_night_three_sources_keep_best_copy_and_unique_pulls(self):
        a,b,c = (fixture(letter*16, 'Alpha') for letter in 'ABC')
        for index, raw in enumerate((a,b,c)):
            primary, outside, trash = raw['metadata']['fights']
            primary['endTime'] -= (2-index)*1200
            raw['metadata']['fights'].append(dict(primary,id=4,encounterID=90+index,
                startTime=40000 + index*6000,endTime=45000 + index*6000))
            if index == 2:
                outside['gameZone'] = dict(id=8700,name='Only third')
            self.cache(raw)
        req = service.make_request('B'*16, 'C'*16, '', True, False, self.root, self.root/'out',
                                   additional_reports=('A'*16,))
        zone, = service.inspect_pair(req, same_team=True)[0]
        self.assertEqual((zone.id, zone.fights), (2981,(3,3,3)))
        for path in service.generate(req, zone.id, same_team=True):
            book = load_workbook(path)
            self.addCleanup(book.close)
            sources = book['Merge sources']
            self.assertEqual([sources[f'B{row}'].value for row in range(5,8)], [x*16 for x in 'ABC'])
            self.assertCountEqual([f.value for f in sources['D'][9:] if f.value], [77,90,91,92])
            audit = book['Overlap decisions']
            boss = [(row[1].hyperlink.target, row[2].hyperlink.target) for row in audit.iter_rows(min_row=3)
                    if row[1].hyperlink.target.endswith('#fight=1')]
            self.assertEqual(len(boss), 2)
            self.assertTrue(all(kept.endswith('/'+'C'*16+'#fight=1') for kept,_ in boss))
            self.assertEqual({omitted.split('/')[-1] for _,omitted in boss}, {x*16+'#fight=1' for x in 'AB'})

    def test_split_night_review_links_ambiguous_recordings_from_later_sources(self):
        a,b,c = (fixture(letter*16, 'Alpha', start=90000 if letter=='A' else 140000) for letter in 'ABC')
        for raw, name in ((b,'Beta'),(c,'Gamma')):
            raw['metadata']['masterData']['actors'][0]['name'] = name
            raw['metadata']['fights'][0]['friendlyPlayers'] = [1]
        for raw in (a,b,c):
            self.cache(raw)
        req = service.make_request('A'*16,'B'*16,'',True,False,self.root,self.root/'out',additional_reports=('C'*16,))
        for path in service.generate(req,2981,same_team=True):
            book = load_workbook(path)
            self.addCleanup(book.close)
            review = book['Overlap review']
            self.assertTrue(review['B3'].hyperlink.target.endswith('/'+'B'*16+'#fight=1'))
            self.assertTrue(review['C3'].hyperlink.target.endswith('/'+'C'*16+'#fight=1'))

    def test_split_night_does_not_collapse_distinct_attempts_through_a_bridge(self):
        from report_merge import merge_raid_nights
        a,b,c = (fixture(letter*16, 'Alpha') for letter in 'ABC')
        a['metadata']['fights'][0].update(startTime=8000,endTime=15000)
        b['metadata']['fights'][0].update(startTime=10500,endTime=16700)
        c['metadata']['fights'][0].update(startTime=14500,endTime=18500)
        result = merge_raid_nights([a,b,c],2981)['merge']
        self.assertEqual(sum(row['encounter'] == 77 for row in result['fights']), 2)
        from merge_workbook import add_merge_sheets
        book = Workbook()
        self.addCleanup(book.close)
        add_merge_sheets(book, result)
        review = book['Overlap review']
        self.assertTrue(review['B3'].hyperlink.target.endswith('/'+'B'*16+'#fight=1'))
        self.assertTrue(review['C3'].hyperlink.target.endswith('/'+'C'*16+'#fight=1'))
        self.assertIn('Omitted', {review['E3'].value,review['F3'].value})

    def test_split_night_refuses_synthetic_report_sources(self):
        from report_merge import merge_raid_nights
        a,b,c = (fixture(letter*16,'Alpha',start=100000+i*86400000) for i,letter in enumerate('ABC'))
        synthetic = merge_reports(a,b,2981,same_team=True)
        with self.assertRaisesRegex(ValueError, 'original Warcraft Logs reports'):
            merge_raid_nights([synthetic,b,c],2981)

    def test_split_night_requires_selected_zone_in_every_report(self):
        a,b,c = (fixture(letter*16, 'Alpha', zone=zone) for letter,zone in zip('ABC',(2981,2981,7000)))
        for raw in (a,b,c):
            raw['metadata']['fights'] = raw['metadata']['fights'][:1]
            self.cache(raw)
        req = service.make_request('A'*16, 'B'*16, '', True, False, self.root, self.root/'out',
                                   additional_reports=('C'*16,))
        with self.assertRaisesRegex(ValueError, 'in all reports'):
            service.inspect_pair(req, same_team=True)
        with self.assertRaisesRegex(ValueError, 'in all logs'):
            service.generate(req, 2981, same_team=True)

    def test_extra_reports_reject_duplicates_and_two_report_modes(self):
        ids = ('A'*16, 'B'*16, 'C'*16)
        args = (*ids[:2], '', True, False, self.root, self.root / 'out')
        with self.assertRaisesRegex(ValueError, 'different report IDs'):
            service.make_request(*args, additional_reports=(ids[0],))
        req = service.make_request(*args, additional_reports=(ids[2],))
        for scope, same_team in ((2981, False), (None, False)):
            with self.subTest(scope=scope, same_team=same_team), self.assertRaisesRegex(ValueError, 'same-team'):
                service.generate(req, scope, same_team=same_team)

    def test_split_night_refuses_shared_name_without_shared_numeric_zone(self):
        b = fixture('BBBBBBBBBBBBBBBB', 'Alpha', start=140000, zone=4567)
        for raw in (self.a, b):
            raw['metadata']['fights'] = raw['metadata']['fights'][:1]
        req = self.request(self.a, b)
        with self.assertRaisesRegex(ValueError, 'No matching numeric fight-zone ID'):
            service.inspect_pair(req, same_team=True)
