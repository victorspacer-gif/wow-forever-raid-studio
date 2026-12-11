import unittest
from report_merge import shared_raids, merge_reports
from report_data import Report
from main import load_config


def fixture(code, name, start=100000, zone=2981, era=7):
    def fight(id_, encounter, z, name_):
        return dict(id=id_, name=name_, encounterID=encounter, startTime=id_*10000,
                    endTime=id_*10000+5000, kill=bool(encounter), friendlyPlayers=[1, 2],
                    friendlySpecs=['Holy','Arms'], gameZone={'id':z,'name':name_})
    def event(f, who):
        return dict(timestamp=f*10000+300, type='damage', fight=f, sourceID=who,
                    targetID=3, abilityGameID=10, amount=100)
    return dict(version=2,host='forever.warcraftlogs.com' if era==7 else 'fresh.warcraftlogs.com',
                metadata=dict(code=code,title=code,startTime=start,endTime=start+35000,zone={'id':3002,'name':'Hyjal Summit'},
                              masterData=dict(gameVersion=era,actors=[{'id':1,'name':name,'type':'Player','subType':'Priest'},
                               {'id':2,'name':name+' Tank','type':'Player','subType':'Warrior'},
                               {'id':3,'name':'Boss','type':'NPC'}, {'id':4,'name':'Pet','type':'Pet','petOwner':2}],
                               abilities=[{'gameID':10,'name':'Hit'}]),
                              fights=[fight(1,77,zone,'Hyjal Summit'),fight(2,78,1,'Other'),fight(3,0,zone,'The Undergrove')]),
                streams={'damage_done':[{'data':[event(1,1),event(2,1),event(3,4)]}]},summary={})


class MergeTests(unittest.TestCase):
    def setUp(self):
        self.a = fixture('AAAAAAAAAAAAAAAA','Alpha')
        self.b = fixture('BBBBBBBBBBBBBBBB','Beta')

    def test_shared_raid_matches_numeric_identity_and_displays_aliases(self):
        options = shared_raids(self.a,self.b)
        hyjal = next(z for z in options if z.id == 2981)
        self.assertEqual(hyjal.names, ('Hyjal Summit','The Undergrove'))
        self.assertEqual(hyjal.pulls, (1,1))

    def test_namespace_fights_and_actors_filter_other_zone_and_keep_pets(self):
        merged = merge_reports(self.a,self.b,2981)
        report = Report(merged, load_config(None))
        self.assertEqual(len(report.players),4)
        self.assertEqual([f.encounter for f in report.fights],[77,0,77,0])
        self.assertEqual(len({f.id for f in report.fights}),4)
        events = list(report.events('damage_done'))
        self.assertEqual(len(events),4)
        self.assertEqual({x['fight'] for x in events},{1,2,3,4})
        self.assertEqual({report.actor(report.owner(e['sourceID'])) for e in events},
                         {'Alpha [A]','Beta [B]','Alpha Tank [A]','Beta Tank [B]'})
        self.assertEqual([(p['source'],p['original_id']) for p in merged['merge']['fights']],
                         [('A',1),('A',3),('B',1),('B',3)])

    def test_default_keeps_selected_zone_while_opt_in_keeps_all_shared_boss_attempts(self):
        source = self.a['metadata']['fights']
        source.append(dict(source[0], id=4, startTime=40000, endTime=45000, kill=False))
        source.append(dict(source[0], id=5, encounterID=90, startTime=50000, endTime=55000))
        default = merge_reports(self.a, self.b, 2981)
        self.assertEqual([f['encounter'] for f in default['merge']['fights']], [77, 0, 77, 90, 77, 0])
        reduced = merge_reports(self.a, self.b, 2981, common_bosses_only=True)
        self.assertEqual([(f['source'], f['original_id'], f['kill']) for f in reduced['merge']['fights']],
                         [('A', 1, True), ('A', 4, False), ('B', 1, True)])
        self.assertEqual({e['fight'] for e in reduced['streams']['damage_done'][0]['data']}, {1, 3})
        self.assertNotEqual(default['metadata']['code'], reduced['metadata']['code'])

    def test_common_only_refuses_no_shared_bosses_but_default_keeps_both(self):
        self.b['metadata']['fights'][0]['encounterID'] = 99
        self.assertEqual(len(merge_reports(self.a, self.b, 2981)['metadata']['fights']), 4)
        with self.assertRaisesRegex(ValueError, 'No boss encounter IDs'):
            merge_reports(self.a, self.b, 2981, common_bosses_only=True)

    def test_duplicate_parallel_log_refused_but_different_raiders_allowed(self):
        same_raid = fixture('BBBBBBBBBBBBBBBB','Alpha')
        with self.assertRaisesRegex(ValueError,'overlap'):
            merge_reports(self.a,same_raid,2981)
        self.assertEqual(len(merge_reports(self.a,self.b,2981)['merge']['fights']),4)
        with self.assertRaisesRegex(ValueError,'different report IDs'):
            merge_reports(self.a,self.a,2981)

    def test_refuse_unsupported_branch_or_zone(self):
        with self.assertRaisesRegex(ValueError,'Forever'):
            shared_raids(self.a,fixture('BBBBBBBBBBBBBBBB','Beta',era=3))
        with self.assertRaisesRegex(ValueError,'both reports'):
            merge_reports(self.a,self.b,1234)

    def test_export_adds_clickable_provenance_and_team_breakdown(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from main import export
        from openpyxl import load_workbook
        config = load_config(None)
        report = Report(merge_reports(self.a,self.b,2981),config)
        with TemporaryDirectory() as folder:
            paths = export(report,None,config,Path(folder))
            for path in paths:
                with path.open('rb') as f:
                    wb=load_workbook(f)
                    self.assertIn('Merge sources',wb.sheetnames)
                    self.assertIn('Raid match',wb.sheetnames)
                    self.assertEqual(wb['Merge sources']['F5'].hyperlink.target,'https://forever.warcraftlogs.com/reports/AAAAAAAAAAAAAAAA')
                    self.assertEqual(wb['Raid match']['D5'].value,1)
            with paths[1].open('rb') as f:
                cla=load_workbook(f)
                self.assertIn('gear listing A',cla.sheetnames)
                self.assertIn('enchant effects B',cla.sheetnames)

    def test_match_gear_prep_coverage_cannot_cross_source(self):
        self.a['streams']['combatants']=[{'data':[dict(timestamp=9990,type='combatantinfo',fight=1,sourceID=1,auras=[{'ability':17626}],gear=[])]}]
        self.b['streams']['combatants']=[{'data':[dict(timestamp=9990,type='combatantinfo',fight=1,sourceID=1,auras=[],gear=[])]}]
        report=Report(merge_reports(self.a,self.b,2981),load_config(None))
        alpha=next(p for p in report.players if report.actor(p)=='Alpha [A]')
        beta=next(p for p in report.players if report.actor(p)=='Beta [B]')
        self.assertTrue(report.aura_present(alpha,{17626},report.fights[0].start))
        self.assertFalse(report.aura_present(beta,{17626},report.fights[2].start))

if __name__=='__main__': unittest.main()
