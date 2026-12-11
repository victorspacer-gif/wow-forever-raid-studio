"""TBC rules used by the workbook builders. IDs refer to the game, not report actors."""

import json
from pathlib import Path


DATA_DIR = Path(__file__).resolve().parent / "data"
LEGACY = json.loads((DATA_DIR / "legacy_rules.json").read_text(encoding="utf-8"))
CATALOG = json.loads((DATA_DIR / "tbc_catalog.json").read_text(encoding="utf-8"))
ITEMS = {int(key): value for key, value in CATALOG["items"].items()}
GEMS = {int(key): value for key, value in CATALOG["gems"].items()}
ENCHANTS = {int(key): value for key, value in CATALOG["enchants"].items()}
META_REQUIREMENTS = {int(key): value for key, value in CATALOG["meta"].items()}
EXCLUDED_ITEMS = {int(key): value for key, value in LEGACY["excluded_items"].items()}
EXCLUDED_ITEMS.update({32837: "Warglaive of Azzinoth (main hand)", 32838: "Warglaive of Azzinoth (off hand)",
                       34334: "Thori'dal, the Stars' Fury"})
SHADOW_ITEMS = {int(key): value for key, value in LEGACY["shadow_items"].items()}
SHADOW_ITEMS.update({item: row[2] for item, row in ITEMS.items() if row[2]})
PREP = {key: set(values) for key, values in LEGACY["prep"].items()}
PREP["Guardian Elixir"].discard(11374)
PREP["Guardian Elixir"].add(11371)
PREP["Food Buff"].add(45619)
SCROLLS = {int(key): value for key, value in LEGACY["scrolls"].items()}
JC_NECKS = {int(key): value for key, value in LEGACY["jc_necks"].items()}
CLASSES = LEGACY["classes"]
ROLES = ("Caster", "Healer", "Physical", "Tank")
MOTHER = "Mother Shahraz"
MOTHER_IDS = {607, 50607, 100607}
ENGINEERING_GEAR = {
    23824: "Rocket Boots Xtreme", 35581: "Rocket Boots Xtreme Lite",
    10716: "Gnomish Shrink Ray", 10720: "Gnomish Net-o-Matic Projector",
    10721: "Gnomish Harm Prevention Belt", 10725: "Gnomish Battle Chicken",
    10726: "Gnomish Mind Control Cap", 10588: "Goblin Rocket Helmet",
}
ENGINEERING_ACTIVE = {
    23824: {30452}, 35581: {46168}, 10716: {13003}, 10720: {13120},
    10721: {13234}, 10725: {13166, 23060}, 10726: {13181}, 10588: {12724},
}
SHADOW_ENCHANTS = {1889: 10, 2620: 15, 2984: 8, 3009: 20, 2998: 7}
SHADOW_BUFFS = (
    {976: 30, 10957: 45, 10958: 60, 25433: 70, 27683: 60, 39374: 70,
     46091: 70, 19876: 30, 19895: 45, 19896: 60, 27151: 70,
     9884: 15, 9885: 20, 26990: 25, 21849: 15, 21850: 20, 26991: 25},
    {28540: 35, 17629: 25, 11371: 10},
    {45619: 8},
)
DRUMS = {
    "battle": ({35476, 351771, 351355}, 30),
    "war": ({35475, 351766, 351360}, 30),
    "restoration": ({35478, 351769, 351358}, 15),
    "speed": ({35477, 351768, 351359}, 30),
    "panic": ({35474}, 2),
}
TINNITUS_IDS = {51120, 369770}
PWS = next(set(spell["ids"]) for spell in LEGACY["absorbs"] if spell["name"] == "Power Word: Shield")
ABSORB_NAMES = {spell_id: spell["name"] for spell in LEGACY["absorbs"] for spell_id in spell["ids"]}
ABSORB_NAMES.update(dict.fromkeys((1463, 8494, 8495, 10191, 10192, 10193), "Mana Shield"))
SPELLS = {spell_id: spell["name"] for group in ("consumables", "absorbs", "engineering", "trinkets")
          for spell in LEGACY[group] for spell_id in spell["ids"]}
SPELLS.update({6603: "Melee", 51120: "Tinnitus", 369770: "Tinnitus", 11374: "Gift of Arthas", 23060: "Battle Squawk"})
GEM_QUALITY = {"ignore": -1, "poor": 0, "common": 1, "uncommon": 2, "rare": 3, "epic": 4, "legendary": 5}
GEM_COLORS = {
    "Red": ("Red",), "Yellow": ("Yellow",), "Blue": ("Blue",),
    "Orange": ("Red", "Yellow"), "Green": ("Yellow", "Blue"), "Purple": ("Red", "Blue"),
    "Prismatic": ("Red", "Yellow", "Blue"), "Meta": (),
}
SLOTS = {
    0: "Head", 1: "Neck", 2: "Shoulders", 14: "Cloak", 4: "Chest", 8: "Bracers",
    9: "Hands", 5: "Waist", 6: "Legs", 7: "Feet", 10: "Ring1", 11: "Ring2",
    12: "Trinket1", 13: "Trinket2", 15: "Weapon", 16: "Off-Hand", 17: "Wand/Idol/Relic etc.",
}
ENCHANT_SLOTS = {0, 2, 14, 4, 8, 9, 6, 7, 15}
ENCHANT_ISSUES = {(id_, slot): label for id_, slots, label in LEGACY["enchants"] for slot in slots or [None]}
SUBOPTIMAL_PREP = {
    10667, 10668, 10669, 10692, 10693, 11334, 11348, 11371, 11374, 11396, 11405, 11406,
    11474, 16323, 16329, 17535, 17537, 17538, 17539, 26276, 19705, 19706, 19708, 19709, 19710, 19711,
}
PREP_DURATIONS = {
    **{id_: 3_600 for key in ("Battle Elixir", "Guardian Elixir") for id_ in PREP[key]},
    **dict.fromkeys(PREP["Flask"], 3_600),
    **dict.fromkeys(PREP["Food Buff"], 1_800),
    **dict.fromkeys(SCROLLS, 1_800),
    **{id_: duration for ids, duration in DRUMS.values() for id_ in ids},
    **dict.fromkeys(TINNITUS_IDS, 120),
    2825: 40, 32182: 40, 29166: 20, 10060: 15, 11371: 1800,
}
PREP_DURATIONS.update({id_: rule["duration"] for rule in LEGACY["trinkets"] if rule.get("aura") and "duration" in rule
                       for id_ in rule["ids"]})
PREP_AURAS = set().union(*PREP.values(), SCROLLS)
AOE_ALIASES = {42208: 27085, 42223: 27212, 27285: 27243, 42231: 27012}


def item_name(item, observed=None):
    id_ = item.get("id")
    return (item.get("name") or (observed or {}).get(id_) or EXCLUDED_ITEMS.get(id_)
            or ENGINEERING_GEAR.get(id_) or ITEMS.get(id_, (f"Item {id_}",))[0])


def is_mother(fight):
    return fight.name.casefold() == MOTHER.casefold() or fight.encounter in MOTHER_IDS
