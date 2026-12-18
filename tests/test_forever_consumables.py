"""Forever's live-verified item families: count uses, not effect packets."""
from contextlib import contextmanager
from io import BytesIO
import unittest

from openpyxl import load_workbook

from cla_builder import build_cla
from forever_uses import usage_counts
from main import load_config
from report_data import Report
from rpb_builder import build_rpb
from test_layout import event, row_by_label
from test_merge import fixture


@contextmanager
def reopened(raw, *, cla=False):
    config = load_config(None)
    report = Report(raw, config)
    book = build_cla(report, config) if cla else build_rpb(report)
    data = BytesIO()
    try:
        book.save(data)
    finally:
        book.close()
    data.seek(0)
    loaded = load_workbook(data)
    try:
        yield loaded
    finally:
        loaded.close()


def cached_pull(**streams):
    raw = fixture('A' * 16, 'Alpha')
    raw['metadata']['fights'] = raw['metadata']['fights'][:1]
    raw['metadata']['masterData']['actors'][0].update(subType='Rogue')
    raw['streams'] = {name: [dict(data=items)] for name, items in streams.items()}
    return raw


def player_column(sheet, player='Alpha'):
    return next(c.column for c in sheet[1] if c.value == player)


class ForeverConsumableCoverageTests(unittest.TestCase):
    def test_school_shields_and_invulnerability_count_casts_or_initial_self_buffs_only(self):
        raw = cached_pull(casts=[event('cast', 17546, stamp=10200, target=0),
                                  event('cast', 3169, stamp=10500, target=0)],
                          buffs=[event('applybuff', 17546, stamp=10199, target=1),
                                 event('applybuff', 17543, stamp=10300, target=1),
                                 event('applybuff', 17544, stamp=10400, target=2),
                                 event('removebuff', 17543, stamp=12000, target=1)],
                          extras=[event('absorbed', 17546, stamp=11000, target=1, amount=65),
                                  event('absorbed', 17549, stamp=11100, target=1, amount=44),
                                  event('absorbed', 17549, stamp=13000, target=1, amount=50)],
                          combatants=[event('combatantinfo', stamp=10000, auras=[{'ability': 17548}])])
        with reopened(raw) as book:
            sheet = book['General']
            col = player_column(sheet)
            for label, expected in (
                ('Potion uses (catalogued effects)', 3),
                ('Greater Nature Protection Potion (17546) uses', 1),
                ('Greater Fire Protection Potion (17543) uses', 1),
                ('Greater Frost Protection Potion (17544) uses', 0),
                ('Greater Arcane Protection Potion (17549) uses', 0),
                ('Greater Shadow Protection Potion (17548) uses', 0),
                ('Limited Invulnerability Potion (3169) uses', 1),
            ):
                with self.subTest(label=label):
                    row = row_by_label(sheet, label)
                    self.assertIsNotNone(row)
                    self.assertEqual(sheet.cell(row, col).value, expected)

    def test_recovery_items_have_their_own_rpb_and_cla_totals(self):
        raw = cached_pull(casts=[event('cast', 9512, stamp=10101, target=0),
                                  event('cast', 10054, stamp=11500, target=0)],
                          resources=[event('resourcechange', 9512, stamp=10100, target=1, resourceChangeType=3),
                                     event('resourcechange', 9512, stamp=12500, target=1, resourceChangeType=0),
                                     event('resourcechange', 10057, stamp=11000, target=1, resourceChangeType=0),
                                     event('resourcechange', 10058, stamp=13000, target=1, resourceChangeType=0),
                                     event('resourcechange', 18385, stamp=13100, target=1, resourceChangeType=0),  # Gear, not a gem.
                                     event('resourcechange', 10057, stamp=13500, source=2, target=1, resourceChangeType=0),
                                     event('resourcechange', 15701, stamp=14000, target=1, resourceChangeType=0)],
                          healing=[event('heal', 15700, stamp=12000, target=1, amount=1000),
                                   event('heal', 15701, stamp=14001, target=1, amount=850),
                                   event('heal', 15700, stamp=14500, target=1, amount=250, tick=True)])
        with reopened(raw) as book:
            sheet = book['General']
            col = player_column(sheet)
            values = {row[0].value: row[col - 1].value for row in sheet.iter_rows()}
            for label in ('Thistle Tea (9512) uses', 'Mana Citrine (10057) uses', 'Mana Ruby (10058) uses',
                          'Whipper Root Tuber (15700) uses', "Night Dragon's Breath (15701) uses"):
                self.assertEqual(values.get(label), 1, label)
            self.assertEqual(values.get('Other recovery uses (observed)'), 5)
            self.assertEqual(values.get('Potion uses (catalogued effects)'), 0)
            self.assertEqual(values.get('Rune uses (observed)'), 0)
        with reopened(raw, cla=True) as book:
            sheet = book['buff consumables']
            headings = {cell.value: cell.column for cell in sheet[5] if cell.value}
            row = row_by_label(sheet, 'Alpha', column=2)
            col = headings.get('Other recovery per boss pull')
            self.assertIsNotNone(col)
            self.assertEqual(sheet.cell(row, col).value, 5)
            self.assertEqual(sheet.cell(row, headings['Potions per boss pull']).value, 0)

    def test_verified_potions_deduplicate_heal_mana_and_buff_echoes(self):
        raw = cached_pull(casts=[event('cast', 22729, stamp=10200, target=0),
                                  event('cast', 1251752, stamp=10300, target=0),  # Crafting only.
                                  event('cast', 1231583, stamp=10300, target=0)],
                          resources=[event('resourcechange', 22729, stamp=10201, target=1, resourceChangeType=0),
                                     event('resourcechange', 22729, stamp=12900, target=1, resourceChangeType=0)],
                          buffs=[event('applybuff', 1252558, stamp=10500, target=1)],
                          healing=[event('heal', 22729, stamp=10200, target=1, amount=1600),
                                   event('heal', 1231578, stamp=11000, target=1, amount=3500)],
                          damage_taken=[event('damage', 1231578, stamp=14000, target=1, amount=500, tick=True)])
        with reopened(raw) as book:
            sheet = book['General']
            col = player_column(sheet)
            values = {row[0].value: row[col - 1].value for row in sheet.iter_rows()}
            self.assertEqual(values.get('Major Rejuvenation Potion (22729) uses'), 2)
            self.assertEqual(values.get('Major Discolored Healing Potion (1231578) uses'), 1)
            self.assertEqual(values.get('Potion of Elemental Purging (1252558) uses'), 1)
            self.assertEqual(values.get('Potion uses (catalogued effects)'), 4)
            self.assertEqual(values.get('Mana potion uses (included above)'), 0)

    def test_anti_venom_counts_completed_casts_not_dispel_events_or_potions(self):
        raw = cached_pull(casts=[event('cast', 1259326, stamp=10100, target=2),
                                  event('cast', 23786, stamp=12000, target=1),
                                  event('begincast', 23786, stamp=13000, target=1)],
                          dispels=[event('dispel', 1259326, stamp=10100, target=2),
                                   event('dispel', 1259326, stamp=10100, target=2),
                                   event('dispel', 23786, stamp=12500, target=1)])
        with reopened(raw) as book:
            sheet = book['General']
            col = player_column(sheet)
            values = {row[0].value: row[col - 1].value for row in sheet.iter_rows()}
            self.assertEqual(values.get('Potent Anti-Venom (1259326) uses'), 1)
            self.assertEqual(values.get('Powerful Anti-Venom (23786) uses'), 1)
            self.assertEqual(values.get('Anti-venom uses (observed casts)'), 2)
            self.assertEqual(values.get('Potion uses (catalogued effects)'), 0)
            self.assertEqual(values.get('Other recovery uses (observed)'), 0)

    def test_swiftness_counts_one_potion_not_one_per_cast_and_buff(self):
        raw = cached_pull(casts=[event('cast', 2379, stamp=10800, target=0)],
                          buffs=[event('applybuff', 2379, stamp=10800, target=1),
                                 event('removebuff', 2379, stamp=14000, target=1)])
        with reopened(raw) as book:
            sheet = book['General']
            col = player_column(sheet)
            values = {row[0].value: row[col - 1].value for row in sheet.iter_rows()}
            self.assertEqual(values.get('Swiftness Potion (2379) uses'), 1)
            self.assertEqual(values.get('Potion uses (catalogued effects)'), 1)

    def test_recovery_echo_across_pull_boundary_counts_on_the_completed_cast(self):
        raw = cached_pull(casts=[event('cast', 9512, stamp=15000, target=0)],
                          resources=[event('resourcechange', 9512, stamp=15001, target=1, fight=2,
                                           resourceChangeType=3)])
        boss = raw['metadata']['fights'][0]
        raw['metadata']['fights'].append(dict(boss, id=2, startTime=15001, endTime=20000, encounterID=0))
        totals, per_pull = usage_counts(Report(raw, load_config(None)))
        self.assertEqual(totals[1, 9512], 1)
        self.assertEqual(dict(per_pull), {(1, 1, 9512): 1})

    def test_blasted_lands_buffs_do_not_fill_the_core_elixir_slot(self):
        raw = cached_pull(combatants=[event('combatantinfo', stamp=10000, auras=[{'ability': 10667}]),
                                       event('combatantinfo', stamp=10000, source=2,
                                             auras=[{'ability': 10692}, {'ability': 3593}])])
        with reopened(raw) as book:
            sheet = book['General']
            blasting = row_by_label(sheet, 'Blasted Lands uptime on boss pulls')
            elixir = row_by_label(sheet, 'Elixir uptime on boss pulls')
            self.assertIsNotNone(blasting)
            for player, prep in (('Alpha', 0), ('Alpha Tank', 1)):
                col = player_column(sheet, player)
                self.assertEqual(sheet.cell(blasting, col).value, 1)
                self.assertEqual(sheet.cell(elixir, col).value, prep)
        with reopened(raw, cla=True) as book:
            sheet = book['buff consumables']
            headings = {cell.value: cell.column for cell in sheet[5] if cell.value}
            row = row_by_label(sheet, 'Alpha', column=2)
            self.assertEqual(sheet.cell(row, headings['Blasted Lands']).value, 1)
            self.assertEqual(sheet.cell(row, headings['Elixir']).value, 0)
