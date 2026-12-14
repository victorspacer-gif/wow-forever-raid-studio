"""Source/encounter reconciliation tabs for locally combined workbooks."""
from collections import defaultdict
from datetime import UTC, datetime, timedelta

from excel_style import paint, readability, write_row


def _date(ms):
    return datetime.fromtimestamp(ms/1000, UTC).replace(tzinfo=None)


def add_merge_sheets(book, info):
    sources = book.create_sheet('Merge sources')
    label = 'Log' if info.get('same_team') else 'Team'
    game = 'TBC Classic' if info.get('game_version') == 3 else 'WoW Forever'
    write_row(sources,1,(f'{game} · Combined raid', 'Fight-zone ID' if info['zone_id'] else 'Zones',
                         info['zone_id'] or 'All logged zones'))
    write_row(sources,2,('Scope', info['scope'],None,None, 'The timeline is ordered A then B, not real elapsed raid time.'))
    write_row(sources,3,('Observed zone labels', ' / '.join(info['names']),None,None,
                         'Whole-report WCL activity % is withheld for a combined report.'))
    write_row(sources,4,(label,'Report ID','Report title','Report zone ID','Report start UTC','Warcraft Logs'))
    for row,s in enumerate(info['sources'],5):
        write_row(sources,row,(s['team'],s['code'],s['title'],s['zone'],_date(s['start']),s['url']))
        sources.cell(row,6).hyperlink=s['url']
        paint(sources.cell(row,6),font='1155CC')
    write_row(sources,8,('Combined fight ID',label,'Source fight ID','Encounter ID','Fight','Open original pull',
                         'Actual start UTC','Duration','Zone label','Outcome'))
    source = {s['team']:s for s in info['sources']}
    encounters = defaultdict(list)
    for row,f in enumerate(info['fights'],9):
        if f['encounter']:
            encounters[f['encounter']].append(f)
        url = f"{source[f['source']]['url']}#fight={f['original_id']}"
        write_row(sources,row,(f['id'], f['source'],f['original_id'],f['encounter'] or None,f['name'],
                                f"Open {label.lower()} {f['source']} fight {f['original_id']}",_date(f['absolute_start']),
                                timedelta(milliseconds=f['duration']),f['zone'],
                                ('Kill' if f['kill'] else 'Wipe') if f['encounter'] else 'Trash'))
        sources.cell(row,6).hyperlink=url
        paint(sources.cell(row,6),font='1155CC')
        paint(sources.cell(row,2),'CFE2F3' if f['source']=='A' else 'D9D2E9')
    readability(sources,'C9',(1,4,8),width_limits={1:(23,29),2:(21,40),3:(22,38),4:(16,20),5:(26,42),6:(24,35),7:(27,32)})
    sources.auto_filter.ref=f'A8:J{sources.max_row}'

    match=book.create_sheet('Raid match')
    write_row(match,1,('Encounter matching', 'Stable Warcraft Logs encounter IDs; A and B pulls are not collapsed.'))
    write_row(match,2,('Totals',f'Distinct bosses killed ≠ number of kills across both {label.lower()}s.'))
    write_row(match,4,('Encounter ID','Boss',f'{label} A pulls',f'{label} A kills',f'{label} B pulls',f'{label} B kills','Status'))
    sums=[0,0,0,0]
    for row,(key,items) in enumerate(sorted(encounters.items()),5):
        groups=[[f for f in items if f['source']==name] for name in 'AB']
        values=[len(groups[0]), sum(bool(f['kill']) for f in groups[0]),len(groups[1]),sum(bool(f['kill']) for f in groups[1])]
        status='Both pulled' if all(groups) else f'Only {label} A' if groups[0] else f'Only {label} B'
        write_row(match,row,(key,items[0]['name'],*values,status))
        for i,v in enumerate(values):
            sums[i]+=v
            paint(match.cell(row,i+3),'CFE2F3' if i<2 else 'D9D2E9')
    match.auto_filter.ref=f'A4:G{match.max_row}'
    write_row(match,match.max_row+2,('Total pulls / kills',None,*sums))
    readability(match,'C5',(1,4),width_limits={1:(22,25),2:(32,57)})
