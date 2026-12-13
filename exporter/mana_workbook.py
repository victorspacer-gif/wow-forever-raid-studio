"""Identical evidence tabs in CLA and RPB. Nothing is reconstructed between samples."""
from openpyxl.utils import get_column_letter

from excel_style import PERCENT, paint, put, write_row
from mana_data import POTION_TIERS, gain_key, is_mana_gain, number, owned_pool, potion_uses
from report_data import ability_id, actor_id, event_type


CONTEXT = ('Source report', 'Fight ID', 'Fight', 'Report ms', 'Fight s', 'Actor ID', 'Player')
CONTEXT_WIDTHS = (21, 11, 30, 15, 12, 11, 24)


class Context:
    def __init__(self, report):
        self.report = report
        merge = report.raw.get('merge') or {}
        self.sources = {source['team']: source for source in merge.get('sources', [])}
        self.fights = {fight['id']: fight for fight in merge.get('fights', [])}

    def fields(self, fight, stamp):
        origin = self.fights.get(fight.id) if fight else None
        fight_s = (stamp - fight.start) / 1000 if fight else None
        if origin:
            source = self.sources[origin['source']]
            return (source['code'], origin['original_id'], fight.name,
                    stamp - fight.start + origin['absolute_start'] - source['start'], fight_s)
        return (self.report.code, fight.id if fight else None, fight.name if fight else None, stamp, fight_s)

    def row(self, fight, stamp, who):
        return (*self.fields(fight, stamp), who, self.report.actor(who))


def evidence_sheet(workbook, name, note, coverage, fields, widths):
    sheet = workbook.create_sheet(name)
    sheet.sheet_view.showGridLines = False
    sheet.freeze_panes = 'B5'
    for row, text in enumerate((name, note, coverage), 1):
        paint(put(sheet, row, 1, text), font='234E78', bold=row == 1)
    write_row(sheet, 4, CONTEXT + fields)
    for index, width in enumerate(CONTEXT_WIDTHS + widths, 1):
        sheet.column_dimensions[get_column_letter(index)].width = width
        paint(sheet.cell(4, index), 'DDEBF7', bold=True)
    return sheet


def combat_window(report, event):
    fight = report.fight_for(event)
    if fight and fight.encounter and fight.start <= event['timestamp'] <= fight.end:
        return fight
    return None


def potion_sheet(workbook, report, context):
    uses = potion_uses(report)
    sheet = evidence_sheet(workbook, 'Mana potions',
                           'Whole report: one row per observed use of a catalogued instant mana-potion effect. Tier comes from the spell ID, never the restore amount.',
                           'Shared spells cannot identify the item. Legacy effect only = gain type missing; refresh for mana details.'
                           if uses else 'No catalogued instant mana-potion use observed. This does not rule out uncatalogued items or missing log coverage.',
                           ('Tier', 'Possible items', 'Spell ID', 'Evidence', 'Gain report ms', 'Logged change', 'Waste', 'Mana at gain', 'Cap at gain'),
                           (12, 110, 12, 22, 18, 17, 11, 17, 16))
    tiers = POTION_TIERS[report.profile]
    for row, use in enumerate(uses, 5):
        event, gain = use.event, use.gain
        fight = report.fight_for(event)
        tier = tiers[use.spell]
        if use.cast:
            evidence = 'Cast + gain' if gain else 'Cast only'
        else:
            evidence = 'Gain only' if gain else 'Legacy effect only'
        pool = owned_pool(gain, use.who) if gain else None
        gain_stamp = context.fields(fight, gain['timestamp'])[3] if gain else None
        write_row(sheet, row, (*context.row(fight, event['timestamp'], use.who), tier.name, tier.items,
                               use.spell, evidence, gain_stamp, number(gain.get('resourceChange')) if gain else None,
                               number(gain.get('waste')) if gain else None, pool.amount if pool else None,
                               pool.cap if pool else None))
    sheet.auto_filter.ref = f'A4:P{sheet.max_row}'


def timeline_sheet(workbook, report, context):
    sheet = evidence_sheet(workbook, 'Mana timeline',
                           'Boss pulls, healer role. Cast samples and recipient gains are separate records; their order at the same millisecond is unknown.',
                           'Blank mana, cost or waste means unrecorded. A gain may show the same snapshot as a cast; do not add it to the pool reading. Refresh older caches for v1 mana fields.',
                           ('Event', 'Spell', 'Spell ID', 'Mana', 'Cap', 'Mana %', 'Logged cost', 'Logged change', 'Waste', 'Gain source ID'),
                           (16, 32, 12, 11, 11, 12, 14, 17, 11, 17))
    gains_seen = set()
    healers = {who for who in report.players if report.roles[who] == 'Healer'}
    records = []
    for stream in ('casts', 'resources'):
        is_cast = stream == 'casts'
        for event in report.events(stream):
            who = actor_id(event, 'source' if is_cast else 'target')
            if who not in healers:
                continue
            if is_cast:
                if event_type(event) != 'cast' or event.get('resourceActor') != 1:
                    continue
            elif not is_mana_gain(event):
                continue
            pool = owned_pool(event, who)
            if is_cast and pool is None:
                continue
            fight = combat_window(report, event)
            if fight is None:
                continue
            if not is_cast:
                key = (fight.id, gain_key(event, who))
                if key in gains_seen:
                    continue
                gains_seen.add(key)
            stamp, spell = event['timestamp'], ability_id(event)
            percent = pool.amount / pool.cap if pool else None
            values = (*context.row(fight, stamp, who), 'Cast sample' if is_cast else 'Gain',
                      report.spell(spell, event), spell, pool.amount if pool else None,
                      pool.cap if pool else None, percent, pool.cost if is_cast else None,
                      number(event.get('resourceChange')) if not is_cast else None,
                      number(event.get('waste')) if not is_cast else None,
                      (actor_id(event, 'source') or None) if not is_cast else None)
            records.append((stamp, values))
    for row, (_, values) in enumerate(sorted(records, key=lambda record: record[0]), 5):
        write_row(sheet, row, values)
        if values[12] is not None:
            sheet.cell(row, 13).number_format = PERCENT
    sheet.auto_filter.ref = f'A4:Q{sheet.max_row}'


def add_mana_sheets(workbook, report):
    if report.profile not in POTION_TIERS:
        return
    context = Context(report)
    potion_sheet(workbook, report, context)
    timeline_sheet(workbook, report, context)
