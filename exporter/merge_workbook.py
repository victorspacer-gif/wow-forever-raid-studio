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
    write_row(sources,2,('Scope', info['scope'],None,None, 'The timeline follows source order, not real elapsed raid time.'))
    write_row(sources,3,('Observed zone labels', ' / '.join(info['names']),None,None,
                         'Whole-report WCL activity % is withheld for a combined report.'))
    write_row(sources,4,(label,'Report ID','Report title','Report zone ID','Report start UTC','Warcraft Logs'))
    for row,s in enumerate(info['sources'],5):
        write_row(sources,row,(s['team'],s['code'],s['title'],s['zone'],_date(s['start']),s['url']))
        sources.cell(row,6).hyperlink=s['url']
        paint(sources.cell(row,6),font='1155CC')
    heading = max(8, 6 + len(info['sources']))
    if overlaps := info.get('overlaps'):
        write_row(sources,heading-1,('Duplicate recordings omitted',len(overlaps),'See Overlap decisions for both source links.'))
    write_row(sources,heading,('Combined fight ID',label,'Source fight ID','Encounter ID','Fight','Open original pull',
                         'Actual start UTC','Duration','Zone label','Outcome'))
    source = {s['team']:s for s in info['sources']}
    encounters = defaultdict(list)
    for row,f in enumerate(info['fights'],heading+1):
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
    readability(sources,f'C{heading+1}',(1,4,heading),width_limits={1:(23,29),2:(21,40),3:(22,38),4:(16,20),5:(26,42),6:(24,35),7:(27,32)})
    sources.auto_filter.ref=f'A{heading}:J{sources.max_row}'

    match=book.create_sheet('Raid match')
    write_row(match,1,('Encounter matching', 'Counts retained pulls by their stable Warcraft Logs encounter IDs.'))
    write_row(match,2,('Totals',f'Distinct bosses killed ≠ number of kills across all {label.lower()}s.'))
    columns = tuple(f'{label} {name} {metric}' for name in source for metric in ('pulls','kills'))
    write_row(match,4,('Encounter ID','Boss',*columns,'Status'))
    sums=[0]*len(columns)
    for row,(key,items) in enumerate(sorted(encounters.items()),5):
        groups=[[f for f in items if f['source']==name] for name in source]
        values=[value for group in groups for value in (len(group), sum(bool(f['kill']) for f in group))]
        active = [name for name, group in zip(source,groups) if group]
        status = ('Both pulled' if len(active) == 2 and len(source) == 2 else
                  f'Only {label} {active[0]}' if len(active) == 1 else f'{label}s {", ".join(active)}')
        write_row(match,row,(key,items[0]['name'],*values,status))
        for i,v in enumerate(values):
            sums[i]+=v
            paint(match.cell(row,i+3),'CFE2F3' if i//2%2==0 else 'D9D2E9')
    match.auto_filter.ref=f'A4:{match.cell(4,len(columns)+3).column_letter}{match.max_row}'
    write_row(match,match.max_row+2,('Total pulls / kills',None,*sums))
    readability(match,'C5',(1,4),width_limits={1:(22,25),2:(32,57)})

    if overlaps:
        audit = book.create_sheet('Overlap decisions')
        write_row(audit,1,('Duplicate recordings', 'Only the retained recording contributes data to this export.'))
        write_row(audit,2,('Fight','Kept original','Omitted original','Reason','Kept duration','Omitted duration','Start UTC'))
        for row, decision in enumerate(overlaps,3):
            write_row(audit,row,(decision['name'],None,None,decision['reason'],
                                 timedelta(milliseconds=decision['kept_duration']),
                                 timedelta(milliseconds=decision['dropped_duration']),_date(decision['start'])))
            for col, outcome in ((2,'kept'),(3,'dropped')):
                team, fight = decision[f'{outcome}_source'], decision[f'{outcome}_id']
                cell = audit.cell(row,col,f'Log {team} fight {fight}')
                cell.hyperlink = f"{source[team]['url']}#fight={fight}"
                paint(cell,font='1155CC')
        readability(audit,'B3',(2,),auto_filter=f'A2:G{audit.max_row}')

    if warnings := info.get('overlap_warnings'):
        review = book.create_sheet('Overlap review')
        write_row(review,1,('Ambiguous overlaps', 'These pairs were not linked as duplicates. A recording may be omitted for a separate confirmed match.'))
        write_row(review,2,('Fight','First recording','Second recording','Why not matched','First status','Second status'))
        for row, decision in enumerate(warnings,3):
            write_row(review,row,(decision['name'],None,None,decision['reason'],
                                  *('Omitted' if decision[f'{side}_omitted'] else 'Retained' for side in ('first','second'))))
            for col, side in ((2, 'first'), (3, 'second')):
                team, fight = decision[f'{side}_source'], decision[f'{side}_id']
                cell = review.cell(row,col,f'Log {team} fight {fight}')
                cell.hyperlink = f"{source[team]['url']}#fight={fight}"
                paint(cell,font='1155CC')
        readability(review,'B3',(2,),auto_filter=f'A2:F{review.max_row}')
