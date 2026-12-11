"""Drive native widgets through live index preview and/or cached real-report exports."""
import argparse
import os
from pathlib import Path
import sys
import time
import tkinter as tk

from app import RaidStudio
from openpyxl import load_workbook

parser=argparse.ArgumentParser()
parser.add_argument('cache',type=Path)
parser.add_argument('output',type=Path)
parser.add_argument('--online-index',action='store_true')
parser.add_argument('--screenshots',type=Path)
args=parser.parse_args()
A='nbWtLVMfZ9FNyxDm'
B='Jj43FCn9rhZcDpyd'
root=tk.Tk()
studio=RaidStudio(root)
root.update()

def wait_for_job():
    until=time.monotonic()+360
    while studio.busy and time.monotonic()<until:
        root.update()
        time.sleep(.03)
    root.update()
    assert not studio.busy and studio.status_label.cget('fg')!='#ff6861',studio.status.get()

try:
    if args.online_index:
        studio.key.set(os.environ['WCL_API_KEY'])
        studio.refresh.set(True)
    else:
        studio.offline.set(True)
    studio.cache.set(str(args.cache))
    studio.output.set(str(args.output))
    studio.tabs.select(studio.merge_tab)
    assert studio.common_bosses_only.get() is False
    studio.first_merge.set(f'https://forever.warcraftlogs.com/reports/{A}?type=healing&fight=9')
    studio.second_merge.set(B)
    studio.match_button.invoke()
    wait_for_job()
    assert studio.table.exists('2981'),studio.table.get_children()
    assert studio.table.item('2981')['values'][1]==2981
    print('Shared choices:',[studio.table.item(x)['values'] for x in studio.table.get_children()],flush=True)
    assert not studio.key.get() or studio.key.get() not in studio.log.get('1.0','end')
    if args.screenshots:
        from PIL import ImageGrab
        def shot(name):
            root.update_idletasks()
            x,y=root.winfo_rootx(),root.winfo_rooty()
            ImageGrab.grab(bbox=(x,y,x+root.winfo_width(),y+root.winfo_height()),xdisplay=os.environ['DISPLAY']).save(args.screenshots/name)
        shot('Raid-Studio-Merge.png')
    if not args.online_index:
        studio.table.selection_set('2981')
        root.update()
        studio.merge_button.invoke()
        wait_for_job()
        rp,cl=studio.results
        r,c=load_workbook(rp),load_workbook(cl)
        sources=c['Merge sources']; match=c['Raid match']
        rows=list(sources.values)[8:]
        ids=[x[0] for x in rows]; assert len(ids)==len(set(ids))
        assert set((row[1] for row in rows))=={'A','B'} and all(row[8] not in {"Onyxia's Lair"} for row in rows)
        assert len([r for r in match.values if isinstance(r[0],int)])>=4
        timeline=[r[7] for r in c['fight timeline'].values if isinstance(r[7],int)]
        assert set(timeline)==set(ids)
        assert c['enchant effects A']['A6'].value.endswith('[A]') and c['enchant effects B']['A6'].value.endswith('[B]')
        assert all(sources.cell(i,6).hyperlink.target.endswith('#fight='+str(sources.cell(i,3).value)) for i in range(9,sources.max_row+1))
        names=[x.value for x in r['General'][1][1:]]
        assert all(x.endswith(('[A]','[B]')) for x in names)
        print(f'PASS combined: {len(rows)} fights, {len(names)} source-tagged players, workbook links verified.',flush=True)
        if args.screenshots:
            shot('Raid-Studio-Complete.png')
        studio.common_bosses_button.invoke()
        root.update()
        assert studio.common_bosses_only.get() is True
        assert studio.table.selection() == ('2981',)
        studio.merge_button.invoke()
        wait_for_job()
        rp, cl = studio.results
        assert cl.stem.endswith('_SharedBosses')
        for path in (rp, cl):
            wb = load_workbook(path)
            subset = list(wb['Merge sources'].values)[8:]
            assert wb['Merge sources']['B2'].value == 'Shared boss pulls only'
            assert len(subset) == 34
            assert {row[3] for row in subset} == {3339, 3344, 3345, 3346}
            assert {row[9] for row in subset} == {'Kill', 'Wipe'}
        print('PASS opt-in: 34 pulls on four shared bosses; all wipes/unequal counts retained.', flush=True)
        studio.tabs.select(studio.single_tab)
        studio.single.set(A)
        studio.single_button.invoke()
        wait_for_job()
        assert studio.results[1].name==f'CLA_{A}.xlsx' and 'Merge sources' not in load_workbook(studio.results[1]).sheetnames
        print('PASS Single report workflow.',flush=True)
finally:
    root.destroy()
