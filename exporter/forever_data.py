"""WoW Forever consumable and enchant rules.

Forever does not use the TBC battle/guardian elixir split. Consumables stack by
category instead: one flask, one elixir per stat, one Well Fed food, one alcohol,
and a separate Blasted Lands buff. Potions are tracked by observed uses, not a
blanket cooldown assumption. The IDs below were observed in real
Forever raid logs and cross-checked against the Wowhead Forever guide (1.60.1).
See data/forever_catalog.json for the provenance note.
"""

import json
from pathlib import Path


DATA_DIR = Path(__file__).resolve().parent / "data"
CATALOG = json.loads((DATA_DIR / "forever_catalog.json").read_text(encoding="utf-8"))

# Sheet order matters: the summary and detail blocks index these positionally.
PREP_COLUMNS = ("Flask", "Elixir", "Juju", "Well Fed", "Alcohol", "Chili", "Blasted Lands")
PREP = {name: {int(key) for key in CATALOG[name]} for name in PREP_COLUMNS}
POTION = {int(key) for key in CATALOG["Potion"]}
HEALTHSTONE = {int(key) for key in CATALOG["Healthstone"]}
RUNE = {int(key) for key in CATALOG["Rune"]}
OIL = {int(key) for key in CATALOG["Oil"]}
RECOVERY = {int(key) for key in CATALOG["Recovery"]}
ANTI_VENOM = {int(key) for key in CATALOG["Anti-venom"]}
WELL_FED_RIDER = {int(key) for key in CATALOG["Well Fed XP Boost"]}
NAMES = {int(key): label for name in PREP_COLUMNS + ("Potion", "Healthstone", "Rune", "Oil", "Recovery",
                                                    "Anti-venom", "Well Fed XP Boost")
         for key, label in CATALOG[name].items()}

# The categories a raider is expected to cover every pull. Alcohol and Juju are
# consumables of opportunity, so they are reported but not scored.
CORE_COLUMNS = ("Flask", "Elixir", "Well Fed")

# These slots accept permanent enchants in Forever. Neck enchant spells are
# real (552/560 neck snapshots in the sample), and slot 16 can hold an
# enchantable shield, held off-hand, or dual-wielded weapon. Never require a
# ranged enchant: many wands/idols/totems cannot take a scope.
CORE_ENCHANT_SLOTS = {0, 1, 4, 6, 7, 8, 9, 14, 15, 16}
ENCHANT_EFFECTS = {int(key): value for key, value in json.loads(
    (DATA_DIR / "forever_enchants.json").read_text(encoding="utf-8")).items() if key.isdigit()}


def enchant_slots(report):
    """Slots that require an enchant for this game version."""
    return set(CORE_ENCHANT_SLOTS)


def prep_uptime(report, who, windows):
    """Measured category uptime; unknown is not the same as an observed zero."""
    has_snapshot = any(
        isinstance(report.snapshots.get(fight.id, {}).get(who, {}).get("auras"), list)
        for fight in report.bosses
        if any(start < fight.end and end > fight.start for start, end in windows)
    )
    result = {}
    for name, ids in PREP.items():
        has_events = any(a < end and b > start for a, b in report.intervals(who, ids)
                         for start, end in windows)
        result[name] = report.uptime(who, ids, windows=windows) if has_snapshot or has_events else None
    return result
