"""Semantic fills for WoW Forever; color is not a performance verdict.

Reuse legacy CLA/RPB pastel families where the meaning survives the era:
consumable type, class/ability family, damage/healing, and missing coverage.
Only the measured core-prep percentage gets a conditional compliance grade.
"""

from tbc_colors import ABILITY_COLORS, CLASS_COLORS
from forever_data import ANTI_VENOM, NAMES as CONSUMABLE_NAMES, POTION, HEALTHSTONE, RECOVERY, RUNE, OIL, PREP

PREP_COLORS = {
    "Core": "CCCCCC", "Flask": "D9D2E9", "Elixir": "D9EAD3",
    "Juju": "93C47D", "Well Fed": "F6B26B", "Alcohol": "FCE5CD",
    "Chili": "F9CB9C", "Blasted Lands": "D0E0E3", "Potion": "CFE2F3", "Healthstone": "93C47D",
    "Recovery": "B6D7A8", "Anti-venom": "FFF2CC",
    "Rune": "93C47D", "Weapon enhancement": "A2C4C9",
}
OFFENSIVE_POTION = "D5A6BD"  # Legacy offensive potion family.
# Dark font colors remain legible on the pastel category fill; same thresholds
# as the legacy preparation audit, but only Flask/Elixir/Well Fed are graded.
CORE_THRESHOLDS = (0.9, 0.8, 0.6, 0.4, 0.2, -1)
CORE_GRADE_TEXT = ("1B5E20", "2E7D32", "388E3C", "8D6E00", "B71C1C", "9B1C1C")
ROLE_COLORS = {
    "Deaths on boss pulls": "EA9999", "Deaths on trash": "B7B7B7",
    "Damage done": "E6B8AF", "DPS (participated fight time)": "E6B8AF",
    "Effective healing": "D9EAD3", "HPS (participated fight time)": "D9EAD3",
    "Overhealing": "FFF2CC", "Damage taken": "F4CCCC",
    "Interrupts": "D0E0E3", "Damage by ability": "CCCCCC",
    "Effective healing by ability": "CCCCCC",
}
EVENT_COLORS = {
    "Potion casts": PREP_COLORS["Potion"],
    "Healthstone uses": PREP_COLORS["Healthstone"],
    "Rune uses": PREP_COLORS["Rune"],
    "Interrupts": ROLE_COLORS["Interrupts"],
    "Attributed absorbs": "FFF2CC", "Unattributed absorbs": "D9D9D9",
    "Total casts": "CCCCCC", "Casts on boss pulls": "EAD1DC",
    "Casts on trash": "D0E0E3", "WCL active time %": "CFE2F3",
}


def potion_color(name):
    """Offensive potion type is purple; recovery/utility is pale blue."""
    return OFFENSIVE_POTION if any(word in name.casefold() for word in (
        "frenzy", "spellblast", "dragonfire", "demon slay", "elemental purging")) else PREP_COLORS["Potion"]


def cast_color(class_name, observed_name, spell_ids=()):
    """Visual family cue, not a rotation verdict. Prefer verified spell IDs."""
    families = set()
    for spell in spell_ids:
        if spell in HEALTHSTONE:
            families.add(PREP_COLORS["Healthstone"])
        elif spell in RUNE:
            families.add(PREP_COLORS["Rune"])
        elif spell in RECOVERY:
            families.add(PREP_COLORS["Recovery"])
        elif spell in ANTI_VENOM:
            families.add(PREP_COLORS["Anti-venom"])
        elif spell in POTION:
            families.add(potion_color(CONSUMABLE_NAMES[spell]))
        elif spell in OIL:
            families.add(PREP_COLORS["Weapon enhancement"])
        else:
            families.update(PREP_COLORS[category] for category, ids in PREP.items() if spell in ids)
    if len(families) == 1:
        return families.pop()
    return ABILITY_COLORS.get(class_name, {}).get(observed_name, CLASS_COLORS.get(class_name, "EFEFEF"))
