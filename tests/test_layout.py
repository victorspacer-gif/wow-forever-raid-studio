"""Workbook-level contract for the legacy-inspired WoW Forever layout."""
from io import BytesIO
import unittest

from openpyxl import load_workbook

from main import load_config
from report_data import Report
from rpb_builder import build_rpb


def event(kind, spell=0, *, stamp=1100, source=1, target=4, fight=1, **details):
    return dict(type=kind, timestamp=stamp, fight=fight, sourceID=source,
                targetID=target, abilityGameID=spell, **details)


def workbook(abilities=None, **streams):
    def fight(id_, start, end, encounter):
        return dict(id=id_, name="Pull", encounterID=encounter, startTime=start, endTime=end,
                    friendlyPlayers=[1, 2, 3], friendlySpecs=["Holy", "Holy", "Restoration"])

    names = {17531: "Restore Mana", **(abilities or {})}
    report = Report(dict(host="forever.warcraftlogs.com", metadata=dict(
        code="AAAAAAAAAAAAAAAA", startTime=0, endTime=11000,
        masterData=dict(gameVersion=7, actors=[
            dict(id=1, name="Alyra [A]", type="Player", subType="Priest"),
            dict(id=2, name="Bri [B]", type="Player", subType="Priest"),
            dict(id=3, name="Ciro [A]", type="Player", subType="Druid"),
            dict(id=4, name="The Interruptible Test Boss", type="NPC"),
        ], abilities=[dict(gameID=spell, name=name) for spell, name in names.items()]),
        fights=[fight(1, 1000, 3000, 77), fight(2, 5000, 11000, 77)]),
        streams={name: [dict(data=events)] for name, events in streams.items()}, summary={}), load_config(None))
    data = BytesIO()
    build_rpb(report).save(data)
    data.seek(0)
    return load_workbook(data)


def row_by_label(sheet, label, column=1):
    return next((row for row in range(1, sheet.max_row + 1) if sheet.cell(row, column).value == label), None)


def fill(cell):
    return cell.fill.fgColor.rgb[-6:] if cell.fill.patternType == "solid" else None


class ForeverLayoutTests(unittest.TestCase):
    def test_consumables_use_legacy_matrix_without_changing_prep(self):
        wb = workbook(casts=[event("cast", 17531, target=1)],
                      resources=[event("resourcechange", 17531, target=1)],
                      combatants=[event("combatantinfo", stamp=1000, auras=[{"ability": 17626}]),
                                  event("combatantinfo", stamp=5000, fight=2, auras=[]),
                                  event("combatantinfo", source=2, stamp=1000, auras=[])])
        sheet = wb["General"]
        self.assertEqual([c.value for c in sheet[1][1:]], ["Ciro [A]", "Alyra [A]", "Bri [B]"])
        self.assertEqual(sheet.freeze_panes, "B3")
        self.assertFalse(sheet.sheet_view.showGridLines)
        self.assertEqual(sheet.column_dimensions["A"].width, 42)
        self.assertLess(sheet.column_dimensions["C"].width, 16)
        self.assertEqual(sheet["C1"].font.name, "Arial")
        self.assertTrue(sheet["C1"].font.bold)
        self.assertNotEqual(fill(sheet["B1"]), fill(sheet["C1"]))
        heading = row_by_label(sheet, "Consumables")
        self.assertIsNotNone(heading)
        self.assertTrue(sheet.cell(heading, 1).font.bold)
        self.assertEqual(sheet.cell(heading, 1).alignment.horizontal, "right")
        potion = row_by_label(sheet, "Potion uses (catalogued effects)")
        self.assertGreater(potion, heading)
        cell = sheet.cell(potion, 3)
        self.assertEqual(cell.value, 1)  # The cast and instant effect are one use.
        self.assertEqual(fill(cell), "CFE2F3")
        self.assertEqual(cell.alignment.horizontal, "center")
        self.assertEqual(cell.border.bottom.style, "thin")
        flask = row_by_label(sheet, "Flask uptime on boss pulls")
        self.assertEqual([sheet.cell(flask, col).value for col in (2, 3, 4)], [None, 0.25, 0])
        self.assertEqual(fill(sheet.cell(flask, 2)), "D9D9D9")
        expected = {f"B{i}:D{i}" for i in (4, flask, row_by_label(sheet, "Elixir uptime on boss pulls"),
                                          row_by_label(sheet, "Well Fed uptime on boss pulls"))}
        self.assertEqual({str(rule.sqref) for rule in sheet.conditional_formatting}, expected)

    def test_mighty_rage_potion_cast_counts_in_consumables(self):
        wb = workbook({17528: "Mighty Rage", 17529: "Vitreous Focuser", 17552: "Mighty Rage Potion"},
                      casts=[event("cast", 17528, source=3, target=3),
                             event("cast", 17529, source=3, target=3),
                             event("cast", 17552, source=3, target=3)])
        sheet = wb["General"]
        potion = row_by_label(sheet, "Mighty Rage Potion (17528) uses")
        self.assertIsNotNone(potion)
        self.assertGreater(potion, row_by_label(sheet, "Consumables"))
        self.assertEqual([cell.value for cell in sheet[potion][1:]], [1, 0, 0])
        total = row_by_label(sheet, "Potion uses (catalogued effects)")
        mana = row_by_label(sheet, "Mana potion uses (included above)")
        self.assertEqual((sheet.cell(total, 2).value, sheet.cell(mana, 2).value), (1, 0))

    def test_mighty_rage_potion_uses_self_buff_fallback_without_double_counting(self):
        sheet = workbook(
            {17528: "Mighty Rage"},
            casts=[event("cast", 17528, stamp=1101, source=3, target=3)],
            buffs=[event("applybuff", 17528, stamp=1100, source=3, target=3),
                   event("applybuff", 17528, stamp=5500, source=3, target=3, fight=2),
                   event("removebuff", 17528, stamp=8000, source=3, target=3, fight=2),
                   event("applybuff", 17528, stamp=9000, source=3, target=2, fight=2)],
            resources=[event("resourcechange", 17528, stamp=1100, source=3, target=3,
                             resourceChangeType=1, resourceChange=66, waste=37)],
        )["General"]
        potion = row_by_label(sheet, "Mighty Rage Potion (17528) uses")
        self.assertEqual([cell.value for cell in sheet[potion][1:]], [2, 0, 0])

    def test_absorbs_show_observed_shields_and_exclude_pws_from_subtotal(self):
        wb = workbook({10901: "Power Word: Shield", 7254: "Nature Protection", 17546: "Nature Protection",
                       1321919: "Anti-Magic Shell"},
                      extras=[event("absorbed", 10901, target=1, amount=500),
                              event("absorbed", 7254, target=1, amount=100),
                              event("absorbed", 17546, target=1, amount=200),
                              event("absorbed", 1321919, target=1, amount=50)],
                      damage_taken=[event("damage", 6603, source=4, target=1, amount=300, absorbed=900)])
        sheet = wb["General"]
        heading = row_by_label(sheet, "Damage absorbed")
        self.assertIsNotNone(heading)
        for label, value, color in (
            ("Nature Protection (7254)", 100, "B6D7A8"),
            ("Nature Protection (17546)", 200, "B6D7A8"),
            ("Anti-Magic Shell (1321919)", 50, "FFF2CC"),
            ("Power Word: Shield (excluded from subtotal)", 500, "FFF2CC"),
            ("Attributed absorbs (excluding Power Word: Shield)", 350, "CCCCCC"),
            ("Unattributed absorbs (estimate)", 50, "D9D9D9"),
        ):
            row = row_by_label(sheet, label)
            self.assertIsNotNone(row, label)
            self.assertGreater(row, heading)
            cell = sheet.cell(row, 3)
            self.assertEqual((cell.value, fill(cell)), (value, color), label)

    def test_engineering_separates_verified_uses_from_damage_and_procs(self):
        wb = workbook({23063: "Dense Dynamite", 23000: "Ez-Thro Dynamite", 11350: "Fire Shield",
                       11351: "Fire Shield", 13241: "Goblin Sapper Charge", 1269282: "SAF-T Clever Dynamite",
                       13233: "Dense Dynamite", 30216: "Fel Iron Bomb", 4049: "Advanced Target Dummy"},
                      casts=[event("begincast", 23063), event("cast", 23063), event("begincast", 13241),
                             event("cast", 11350, target=1), event("cast", 11351), event("cast", 13233),
                             event("cast", 30216), event("cast", 1269282), event("cast", 4049)],
                      damage_done=[event("damage", 23063, amount=300), event("damage", 23063, amount=200),
                                   event("damage", 13241, amount=400), event("damage", 13241, target=1, amount=500),
                                   event("damage", 11351, amount=50), event("damage", 11351, amount=50),
                                   event("damage", 1269282, amount=200), event("damage", 30216, amount=900),
                                   event("damage", 13233, amount=700)])
        sheet = wb["General"]
        heading = row_by_label(sheet, "Engineering etc. (⌀ = avg. hits per use)")
        self.assertIsNotNone(heading)
        for label, value, color in (
            ("Dense Dynamite", "1 (⌀ 2.0)", "E6B8AF"),
            ("Goblin Sapper Charge", "0 (1 hit)", "EAD1DC"),
            ("Target Dummy", 0, "CCCCCC"),
            ("SAF-T Clever Dynamite", "1 (⌀ 1.0)", "E6B8AF"),
            ("Oil of Immolation", "1 (⌀ 2.0)", "FFA9A9"),
            ("Damage done with Engineering etc. (total)", 1200, "F47979"),
            ("Damage done with Oil of Immolation (included above)", 100, "FFA9A9"),
        ):
            row = row_by_label(sheet, label)
            self.assertIsNotNone(row, label)
            self.assertGreater(row, heading)
            cell = sheet.cell(row, 3)
            self.assertEqual((cell.value, fill(cell)), (value, color), label)
        self.assertIsNone(row_by_label(sheet, "Fel Iron Bomb"))

    def test_interrupts_list_the_interrupted_spell_and_caster_below_counts(self):
        wb = workbook({1331071: "Wrath"}, interrupts=[
            event("interrupt", 1769, extraAbilityGameID=1331071),
            event("interrupt", 1769, stamp=1200, extraAbilityGameID=1331071),
            event("interrupt", 1769, stamp=1300, extraAbility={"name": "Arcane Explosion"}),
            event("cast", 1769, stamp=1400, extraAbilityGameID=1331071),
        ])
        sheet = wb["General"]
        heading = row_by_label(sheet, "Interrupted spells")
        self.assertIsNotNone(heading)
        count = sheet.cell(heading + 1, 3)
        detail = sheet.cell(heading + 2, 3)
        self.assertEqual(sheet.cell(heading + 1, 1).value, "# of interrupted spells")
        self.assertEqual((count.value, fill(count)), (3, "F4CCCC"))
        self.assertEqual(detail.value, "Arcane Explosion (The Interruptible Test Boss)\n"
                                       "Wrath (The Interruptible Test Boss) ×2")
        self.assertTrue(detail.alignment.wrap_text)
        self.assertEqual(detail.alignment.vertical, "top")
        self.assertGreater(sheet.row_dimensions[detail.row].height, 19.5)
        self.assertIsNone(sheet.cell(detail.row, 4).value)

    def test_role_summary_has_section_bands_and_preserves_deaths_row_two(self):
        wb = workbook({10917: "Flash Heal"}, deaths=[event("death", target=1)],
                      healing=[event("heal", 10917, target=2, amount=1850, overheal=200)])
        sheet = wb["Healer"]
        self.assertEqual(sheet.freeze_panes, "B2")
        self.assertEqual(sheet["C1"].value, "Alyra [A]")
        self.assertEqual((sheet["A2"].value, sheet["C2"].value), ("Deaths on boss pulls", 1))
        self.assertEqual(sheet["C2"].alignment.horizontal, "center")
        self.assertEqual(sheet["C2"].border.right.style, "thin")
        combat = row_by_label(sheet, "Combat totals")
        self.assertIsNotNone(combat)
        breakdown = row_by_label(sheet, "Effective healing by ability")
        self.assertIsNotNone(breakdown)
        self.assertLess(2, combat)
        self.assertLess(combat, breakdown)
        self.assertTrue(sheet.cell(combat, 1).font.bold)
        self.assertEqual(sheet.cell(combat, 3).border.bottom.style, "thin")
        flash = row_by_label(sheet, "Flash Heal")
        self.assertEqual(sheet.cell(flash, 3).value, 1850)
        self.assertIsNotNone(fill(sheet.cell(flash, 3)))
        self.assertEqual(len(sheet.conditional_formatting), 0)

    def test_casts_keep_wide_class_ability_blocks_with_aligned_observed_totals(self):
        wb = workbook({774: "Rejuvenation", 10917: "Flash Heal", 11350: "Fire Shield", 11351: "Fire Shield",
                       1310927: "Light's Fury"},
                      casts=[event("cast", 774, source=3), event("cast", 10917), event("cast", 11350),
                             event("begincast", 10917), event("cast", 11351)],
                      damage_done=[event("damage", 1310927, amount=100)])
        sheet = wb["Healer - casts"]
        self.assertEqual(sheet.freeze_panes, "B2")
        self.assertEqual([cell.value for cell in sheet[1][1:]], ["Druid", "Ciro [A]", "Priest", "Alyra [A]", "Bri [B]"])
        self.assertEqual(sheet.column_dimensions["D"].width, 40.13)
        self.assertLess(sheet.column_dimensions["E"].width, 16)
        self.assertEqual(sheet["A2"].value, "Observed casts")
        fire_shield = row_by_label(sheet, "Fire Shield", 4)
        self.assertIsNotNone(fire_shield)
        label, alyra, bri = sheet[fire_shield][3:6]
        self.assertEqual(label.alignment.horizontal, "left")
        self.assertEqual(label.border.left.color.rgb, "FF888888")
        self.assertEqual(fill(label), fill(alyra))
        self.assertEqual((alyra.value, bri.value), (1, 0))
        self.assertEqual(alyra.alignment.horizontal, "center")
        self.assertIsNone(row_by_label(sheet, "Light's Fury", 4))
        self.assertEqual(row_by_label(sheet, "Total casts", 2), row_by_label(sheet, "Total casts", 4))
        self.assertEqual(sheet.cell(row_by_label(sheet, "Total casts", 4), 5).value, 2)
        self.assertEqual(len(sheet.conditional_formatting), 0)
