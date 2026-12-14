import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import time
import tkinter as tk
import unittest
from unittest.mock import patch

from openpyxl import load_workbook

import app
from app import RaidStudio
from report_merge import RaidMatch
from service import make_request, generate
from test_merge import fixture
from wcl_client import EVENT_STREAMS, write_cache


class RequestTests(unittest.TestCase):
    def test_merge_rejects_same_report_even_when_url_filter_differs(self):
        with self.assertRaisesRegex(ValueError,'different report IDs'):
            make_request('AAAAAAAAAAAAAAAA','https://forever.warcraftlogs.com/reports/AAAAAAAAAAAAAAAA#fight=2','',True,False,Path('.'),Path('.'))

    def test_bare_ids_resolve_to_forever_and_key_does_not_appear_in_repr(self):
        request=make_request('AAAAAAAAAAAAAAAA','BBBBBBBBBBBBBBBB','abcSECRET',False,False,Path('.'),Path('.'))
        self.assertEqual(request.first.host,'forever.warcraftlogs.com')
        self.assertNotIn('abcSECRET',repr(request))

    def test_offline_missing_cache_cannot_fetch(self):
        with TemporaryDirectory() as tmp:
            request=make_request('AAAAAAAAAAAAAAAA','','',True,False,Path(tmp),Path(tmp))
            with self.assertRaisesRegex(Exception,'not cached'):
                generate(request)


@unittest.skipUnless(os.environ.get('DISPLAY') or os.name=='nt','requires native display or Xvfb')
class UiTests(unittest.TestCase):
    def setUp(self):
        self.root=tk.Tk()
        self.addCleanup(self._close_window)
        self.studio=RaidStudio(self.root)
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory=Path(temp.name)
        self.studio.cache.set(str(self.directory))
        self.studio.output.set(str(self.directory/'out'))
        self.studio.offline.set(True)
        self.root.update()

    def _close_window(self):
        for callback in self.root.tk.splitlist(self.root.tk.call('after','info')):
            self.root.after_cancel(callback)
        self.root.destroy()

    def wait_for_job(self):
        until=time.monotonic()+15
        while self.studio.busy and time.monotonic()<until:
            self.root.update()
            time.sleep(.01)
        self.root.update()
        self.assertFalse(self.studio.busy,self.studio.status.get())
        self.assertNotEqual(self.studio.status_label.cget('fg'),app.RED,self.studio.status.get())

    def cache_report(self,report):
        for name in EVENT_STREAMS:
            report['streams'].setdefault(name,[dict(data=[])])
        write_cache(self.directory/(report['metadata']['code']+'.json'),report)

    def set_merge_reports(self,first,second):
        self.cache_report(first)
        self.cache_report(second)
        self.studio.tabs.select(self.studio.merge_tab)
        self.studio.first_merge.set(first['metadata']['code'])
        self.studio.second_merge.set(second['metadata']['code'])

    def test_entries_and_validation_run_in_native_window(self):
        studio=self.studio
        self.assertTrue(self.root.winfo_ismapped())
        self.assertEqual(studio.key_entry.cget('show'),'•')
        self.assertIn('Look up shared zones',studio.match_button.cget('text'))
        studio.first_merge.set('AAAAAAAAAAAAAAAA')
        studio.second_merge.set('AAAAAAAAAAAAAAAA')
        studio.match_button.invoke()
        self.root.update()
        self.assertIn('different report IDs',studio.status.get())
        self.assertEqual(studio.merge_button.cget('state'),'disabled')
        self.assertNotIn('AAAAAAAAAAAAAAAA',studio.key.get())

    def test_merge_scope_help_wraps_at_minimum_window_width(self):
        studio=self.studio
        self.root.geometry('850x710')
        studio.tabs.select(studio.merge_tab)
        self.root.update()
        note=next(label for card in studio.merge_tab.winfo_children() for label in card.winfo_children()
                  if isinstance(label,tk.Label) and label.cget('text').startswith('Same-team logs:'))
        self.assertLessEqual(int(note.cget('wraplength')),note.winfo_width())

    def test_single_scope_defaults_to_full_and_can_export_a_zone_by_numeric_id(self):
        studio=self.studio
        code='AAAAAAAAAAAAAAAA'
        self.cache_report(fixture(code,'Alpha'))
        studio.single.set(f'https://forever.warcraftlogs.com/reports/{code}#fight=2')
        studio.single_button.invoke()
        self.wait_for_job()
        full=studio.results
        self.assertEqual([p.name for p in full],[f'RPB_{code}.xlsx',f'CLA_{code}.xlsx'])

        studio.single_lookup_button.invoke()
        self.wait_for_job()
        choices=studio.single_zone_box.cget('values')
        self.assertEqual(len(choices),3)
        chosen=next(i for i,label in enumerate(choices) if 'Zone 2981' in label)
        self.assertIn('Hyjal Summit / The Undergrove',choices[chosen])
        self.assertEqual(studio.single_zone_box.current(),0)

        studio.single_zone_box.current(chosen)
        studio.single_button.invoke()
        self.wait_for_job()
        for original,scoped in zip(full,studio.results):
            self.assertTrue(original.is_file())
            self.assertTrue(scoped.name.endswith('_Z2981.xlsx'))
            workbook=load_workbook(scoped)
            self.addCleanup(workbook.close)
            self.assertIn('Zone 2981',workbook.active['A2'].value)

    def test_split_night_exports_a_shared_zone_even_without_shared_bosses(self):
        studio=self.studio
        a=fixture('AAAAAAAAAAAAAAAA','Alpha')
        b=fixture('BBBBBBBBBBBBBBBB','Alpha',start=140000)
        b['metadata']['fights'][0]['encounterID']=88
        self.set_merge_reports(a,b)
        studio.common_bosses_button.invoke()
        studio.merge_mode.set('split_night')
        self.root.update()
        self.assertFalse(studio.common_bosses_button.winfo_ismapped())
        self.assertEqual(studio.merge_button.cget('state'),'disabled')
        studio.match_button.invoke()
        self.wait_for_job()
        self.assertEqual(int(studio.table.set('2981','enc')),0)
        studio.table.selection_set('2981')
        self.root.update()
        self.assertEqual(studio.merge_button.cget('state'),'normal')
        studio.merge_button.invoke()
        self.wait_for_job()
        self.assert_merge_workbooks(2981,{77,88},4,'Log')

    def test_same_team_all_fights_exports_without_looking_up_a_zone(self):
        studio=self.studio
        a=fixture('AAAAAAAAAAAAAAAA','Alpha')
        b=fixture('BBBBBBBBBBBBBBBB','Alpha',start=140000,zone=4567)
        b['metadata']['fights'][1]['gameZone']['id']=5555
        self.set_merge_reports(a,b)
        studio.merge_mode.set('all_fights')
        studio.second_merge.set('')
        self.assertEqual(studio.merge_button.cget('state'),'disabled')
        studio.second_merge.set('BBBBBBBBBBBBBBBB')
        self.root.update()
        self.assertFalse(studio.match_button.winfo_ismapped())
        self.assertFalse(studio.table.winfo_ismapped())
        self.assertFalse(studio.common_bosses_button.winfo_ismapped())
        self.assertEqual(studio.merge_button.cget('state'),'normal')
        studio.merge_button.invoke()
        self.wait_for_job()
        self.assert_merge_workbooks('All logged zones',{77,78},6,'Log')

    def test_extra_reports_are_removable_and_parked_with_a_notice_in_two_report_modes(self):
        studio=self.studio
        studio.tabs.select(studio.merge_tab)
        studio.first_merge.set('AAAAAAAAAAAAAAAA')
        studio.second_merge.set('BBBBBBBBBBBBBBBB')
        self.root.update()
        add=next((w for w in self.widgets(studio.merge_tab)
                  if isinstance(w,tk.Button) and w.cget('text')=='+ Add report'),None)
        assert add is not None,'The merge tab should offer + Add report in all-fights mode'
        self.assertFalse(add.winfo_ismapped())
        studio.merge_mode.set(app.ALL_FIGHTS)
        self.root.update()
        self.assertTrue(add.winfo_ismapped())
        primary=self.visible_widgets(tk.Entry)
        add.invoke()
        self.root.update()
        extra,=[w for w in self.visible_widgets(tk.Entry) if w not in primary]
        extra.insert(0,'CCCCCCCCCCCCCCCC')
        for mode in (app.SPLIT_NIGHT,app.INDEPENDENT):
            studio.merge_mode.set(mode)
            self.root.update()
            self.assertFalse(add.winfo_ismapped())
            self.assertFalse(extra.winfo_ismapped())
            self.assertTrue(studio.match_button.winfo_ismapped())
            self.assertTrue(any('not included in this mode' in w.cget('text')
                                for w in self.visible_widgets(tk.Label)))
        studio.merge_mode.set(app.ALL_FIGHTS)
        self.root.update()
        self.assertTrue(extra.winfo_ismapped())
        self.assertEqual(extra.get(),'CCCCCCCCCCCCCCCC')
        remove,=[w for w in self.visible_widgets(tk.Button) if w.cget('text')=='Remove']
        remove.invoke()
        self.root.update()
        self.assertFalse(extra.winfo_exists())

    def test_all_fights_exports_three_cached_reports_with_original_links_in_both_workbooks(self):
        studio=self.studio
        codes=('AAAAAAAAAAAAAAAA','BBBBBBBBBBBBBBBB','CCCCCCCCCCCCCCCC')
        first,second,third=(fixture(code,'Alpha',start=start,zone=zone) for code,start,zone in
                            zip(codes,(100000,140000,180000),(2981,4567,5678)))
        self.set_merge_reports(first,second)
        self.cache_report(third)
        studio.merge_mode.set(app.ALL_FIGHTS)
        self.root.update()
        primary=self.visible_widgets(tk.Entry)
        studio.add_report_button.invoke()
        studio.add_report_button.invoke()
        self.root.update()
        blank,extra=[w for w in self.visible_widgets(tk.Entry) if w not in primary]
        blank.insert(0,'  ')
        extra.insert(0,f'  {codes[2]}  ')
        studio.merge_button.invoke()
        self.wait_for_job()

        self.assertEqual(len(studio.results),2)
        prefix='https://forever.warcraftlogs.com/reports/'
        expected=[f'{prefix}{code}{suffix}' for code in codes for suffix in ('','#fight=1','#fight=2','#fight=3')]
        for path in studio.results:
            with self.subTest(workbook=path.name):
                workbook=load_workbook(path)
                self.addCleanup(workbook.close)
                sources=workbook['Merge sources']
                self.assertEqual(sources['C1'].value,'All logged zones')
                self.assertCountEqual([cell.hyperlink.target for row in sources.iter_rows()
                                       for cell in row if cell.hyperlink],expected)

    def test_twenty_report_limit_keeps_actions_visible_and_rows_keyboard_accessible(self):
        studio=self.studio
        self.root.geometry('850x710')
        studio.tabs.select(studio.merge_tab)
        studio.merge_mode.set(app.ALL_FIGHTS)
        self.root.update()
        add=studio.add_report_button
        primary=self.visible_widgets(tk.Entry)
        for _ in range(19):
            add.invoke()
        self.root.update()
        entries=[w for w in self.visible_widgets(tk.Entry) if w not in primary]
        self.assertEqual(len(entries)+len(primary),20)
        self.assertEqual(add.cget('state'),'disabled')
        for button in (add,studio.merge_button):
            self.assertTrue(button.winfo_ismapped())
            self.assertLessEqual(button.winfo_rooty()+button.winfo_height(),
                                 studio.merge_tab.winfo_rooty()+studio.merge_tab.winfo_height())

        first,last=entries[0],entries[-1]
        self.assertLess(first.winfo_rooty(),studio.extra_canvas.winfo_rooty())
        first.event_generate('<FocusIn>')
        self.root.update()
        self.assertGreaterEqual(first.winfo_rooty(),studio.extra_canvas.winfo_rooty())
        last.event_generate('<FocusIn>')
        self.root.update()
        self.assertLessEqual(last.winfo_rooty()+last.winfo_height(),
                             studio.extra_canvas.winfo_rooty()+studio.extra_canvas.winfo_height())
        remove=next(w for w in last.master.winfo_children() if isinstance(w,tk.Button))
        remove.invoke()
        self.root.update()
        self.assertEqual(add.cget('state'),'normal')

    def widgets(self,parent):
        for child in parent.winfo_children():
            yield child
            yield from self.widgets(child)

    def visible_widgets(self,kind):
        return [w for w in self.widgets(self.studio.merge_tab) if isinstance(w,kind) and w.winfo_ismapped()]

    def test_independent_teams_can_reduce_the_selected_zone_to_shared_bosses(self):
        studio=self.studio
        self.set_merge_reports(fixture('AAAAAAAAAAAAAAAA','Alpha'),fixture('BBBBBBBBBBBBBBBB','Beta'))
        self.root.update()
        self.assertTrue(studio.common_bosses_button.winfo_ismapped())
        self.assertFalse(studio.common_bosses_only.get())
        studio.match_button.invoke()
        self.wait_for_job()
        studio.table.selection_set('2981')
        self.root.update()
        studio.merge_button.invoke()
        self.wait_for_job()
        self.assert_merge_workbooks(2981,{77},4,'Team')

        studio.common_bosses_button.invoke()
        studio.merge_button.invoke()
        self.wait_for_job()
        self.assert_merge_workbooks(2981,{77},2,'Team')
        self.assertTrue(all(p.stem.endswith('_SharedBosses') for p in studio.results))

    def assert_merge_workbooks(self,scope,bosses,count,source_label):
        self.assertEqual(len(self.studio.results),2)
        for path in self.studio.results:
            workbook=load_workbook(path)
            self.addCleanup(workbook.close)
            source=workbook['Merge sources']
            self.assertEqual((source['C1'].value,source['A4'].value),(scope,source_label))
            rows=list(source.iter_rows(min_row=9))
            self.assertEqual(len(rows),count)
            self.assertEqual({row[3].value for row in rows if row[3].value},bosses)
            for row in rows:
                code={'A':'AAAAAAAAAAAAAAAA','B':'BBBBBBBBBBBBBBBB'}[row[1].value]
                self.assertTrue(row[5].hyperlink.target.endswith(f'/{code}#fight={row[2].value}'))

    def test_single_discards_lookup_if_report_changes_and_changes_back(self):
        studio=self.studio
        studio.single.set('AAAAAAAAAAAAAAAA')
        ready,release=Event(),Event()
        zone=RaidMatch(2981,('Hyjal Summit',),(3,),(7,),((77,),))

        def inspect(*_):
            ready.set()
            release.wait(5)
            return [zone],()

        with patch('app.inspect_single',side_effect=inspect):
            studio.single_lookup_button.invoke()
            try:
                self.assertTrue(ready.wait(5))
                studio.single.set('BBBBBBBBBBBBBBBB')
                studio.single.set('AAAAAAAAAAAAAAAA')
            finally:
                release.set()
            self.wait_for_job()
            self.assertEqual(len(studio.single_zone_box.cget('values')),1)

            studio.single_lookup_button.invoke()
            self.wait_for_job()
            studio.single_zone_box.current(1)
            studio.single.set('BBBBBBBBBBBBBBBB')
            self.assertEqual(studio.single_zone_box.current(),-1)
            self.assertEqual(len(studio.single_zone_box.cget('values')),1)
            studio.single_button.invoke()
            self.assertFalse(studio.busy)
            self.assertIn('Choose Full report',studio.status.get())

    def test_pair_discards_lookup_if_merge_mode_changes_and_changes_back(self):
        studio=self.studio
        studio.tabs.select(studio.merge_tab)
        studio.first_merge.set('AAAAAAAAAAAAAAAA')
        studio.second_merge.set('BBBBBBBBBBBBBBBB')
        ready,release=Event(),Event()
        zone=RaidMatch(2981,('Hyjal Summit',),(3,2),(7,4),((77,),(77,)))

        def inspect(*_,**__):
            ready.set()
            release.wait(5)
            return [zone],()

        with patch('app.inspect_pair',side_effect=inspect):
            studio.match_button.invoke()
            try:
                self.assertTrue(ready.wait(5))
                studio.merge_mode.set('split_night')
                studio.merge_mode.set('independent')
            finally:
                release.set()
            self.wait_for_job()
            self.assertEqual(studio.table.get_children(),())
            self.assertEqual(studio.merge_button.cget('state'),'disabled')

            studio.match_button.invoke()
            self.wait_for_job()
            self.assertEqual(studio.table.selection(),('2981',))
            studio.merge_mode.set('split_night')
            self.assertEqual(studio.table.get_children(),())
            self.assertEqual(studio.merge_button.cget('state'),'disabled')
            self.assertNotIn('Select a row',studio.status.get())

if __name__=='__main__':unittest.main()
