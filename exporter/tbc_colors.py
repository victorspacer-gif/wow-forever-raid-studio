"""Colors used by the legacy TBC report templates."""

import json

from excel_style import paint
from tbc_data import CLASSES, DATA_DIR

PALETTE = json.loads((DATA_DIR / "legacy_colors.json").read_text(encoding="utf-8"))
CLASS_COLORS = {
    "Druid": "F6B26B", "Hunter": "B6D7A8", "Mage": "A4C2F4", "Paladin": "D5A6BD",
    "Priest": "EFEFEF", "Rogue": "FFF2CC", "Shaman": "6D9EEB", "Warlock": "B4A7D6",
    "Warrior": "E2D3C9",
}
COOLDOWN_COLORS = {"Blessing of Protection": "EAD1DC", "Bloodlust / Heroism": "6D9EEB",
                   "Innervate": "F6B26B", "Power Infusion": "FFF2CC"}
ABILITY_COLORS = PALETTE["abilities"]
SPELL_COLORS = {
    class_: {id_: ABILITY_COLORS[class_][rule["name"]] for group in groups.values()
             for rule in group if rule["name"] in ABILITY_COLORS[class_] for id_ in rule["ids"]}
    for class_, groups in CLASSES.items()
}
METRIC_COLORS = PALETTE["metrics"]
GENERAL_COLORS = {
    **METRIC_COLORS["consumables"], **METRIC_COLORS["absorbs"], **METRIC_COLORS["engineering"],
    "total absorbed": "CCCCCC", "damage done with Engineering etc. total": "F47979",
    "Power Word: Shield (excluded from total absorbed!)": "FFF2CC",
    "# of interrupted spells": "F4CCCC",
}
DAMAGE_COLORS = {
    **METRIC_COLORS["avoidable"], "Damage reflected": "FFF2CC",
    "Damage to hostile players": "FCE5CD", "Friendly Fire": "FCE5CD",
}
ROLE_METRIC_COLORS = {
    **METRIC_COLORS["stats"], **METRIC_COLORS["trinkets"], **METRIC_COLORS["debuffs"], **DAMAGE_COLORS,
    "# of deaths in total (just on trash)": "B7B7B7", "Total (partly) avoidable damage taken": "CCCCCC",
}


def color_player(cell, class_):
    paint(cell, CLASS_COLORS.get(class_), bold=True)


def color_player_column(sheet, column, first_row, last_row, players):
    for row in range(first_row, last_row + 1):
        cell = sheet.cell(row, column)
        if cell.value in players:
            color_player(cell, players[cell.value])
