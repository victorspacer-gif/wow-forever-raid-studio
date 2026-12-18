"""Role Performance Breakdown worksheets."""

from bisect import bisect_left
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from openpyxl import Workbook
from openpyxl.styles import Alignment
from openpyxl.utils import get_column_letter

from excel_style import PERCENT, color_rule, numeric_bands, paint, put, readability, report_header
from game_profiles import TBC, drops_row, is_forever, is_tbc
from forever_colors import CORE_GRADE_TEXT, CORE_THRESHOLDS, EVENT_COLORS, PREP_COLORS, ROLE_COLORS, cast_color, potion_color
from forever_data import CORE_COLUMNS as FOREVER_CORE, HEALTHSTONE as FOREVER_STONES, NAMES as FOREVER_NAMES, OIL as FOREVER_OILS, POTION as FOREVER_POTIONS, PREP as FOREVER_PREP, RUNE as FOREVER_RUNES, prep_uptime
from forever_data import ANTI_VENOM as FOREVER_ANTI_VENOM, RECOVERY as FOREVER_RECOVERY
from forever_uses import USE_GROUPS, usage_counts
from mana_workbook import add_mana_sheets
from report_data import ability_id, actor_id, amount, event_type, merged_duration, union_windows
from rpb_legacy_layout import legacy_matrix
from tbc_data import ABSORB_NAMES, AOE_ALIASES, CLASSES, LEGACY, PWS, ROLES
from tbc_colors import (
    ABILITY_COLORS, COOLDOWN_COLORS, DAMAGE_COLORS, GENERAL_COLORS, ROLE_METRIC_COLORS, SPELL_COLORS, color_player,
)


LAYOUTS = LEGACY["layouts"]
CONSUMABLES = {spell["name"]: set(spell["ids"]) for spell in LEGACY["consumables"]}
ENGINEERING = {spell["name"]: set(spell["ids"]) for spell in LEGACY["engineering"]}


@dataclass(frozen=True)
class EngineeringItem:
    name: str
    casts: tuple[int, ...]
    fill: str
    damage: tuple[int, ...] | None = None

    @property
    def damage_ids(self):
        return self.casts if self.damage is None else self.damage


# Spell effects, not item IDs. Verify at https://www.wowhead.com/forever/spell=<id>.
# The Oil item links to 11350; its effect triggers 11351. Target Dummy here
# groups only the three summon effects, not 4049 (the dummy's threat pulse).
IMMOLATION_OIL = EngineeringItem("Oil of Immolation", (11350,), "FFA9A9", (11351,))
FOREVER_ENGINEERING = (
    EngineeringItem("Dense Dynamite", (23063,), "E6B8AF"),
    EngineeringItem("Hi-Explosive Bomb", (12543,), "E6B8AF"),
    EngineeringItem("Thorium Grenade", (19769,), "E6B8AF"),
    EngineeringItem("Goblin Sapper Charge", (13241,), "EAD1DC"),
    EngineeringItem("Stratholme Holy Water", (17291,), "EAD1DC"),
    EngineeringItem("Target Dummy", (4071, 4072, 19805), "CCCCCC", ()),
    EngineeringItem("Ez-Thro Dynamite II", (23000,), "FFA9A9"),
    IMMOLATION_OIL,
)
# Additional use and damage IDs observed in Forever report nbWtLVMfZ9FNyxDm.
FOREVER_ENGINEERING_OBSERVED = (
    EngineeringItem("Iron Grenade", (4068,), "E6B8AF"),
    EngineeringItem("Solid Dynamite", (12419,), "E6B8AF"),
    EngineeringItem("Crystal Charge", (15239,), "EAD1DC"),
    EngineeringItem("SAF-T Clever Dynamite", (1269282,), "E6B8AF"),
    EngineeringItem("EZ-Thro Thorium Grenade", (1269330,), "E6B8AF"),
    EngineeringItem("EZ-Thro Dark Bomb", (1269334,), "E6B8AF"),
)
FOREVER_ENGINEERING_PROCS = {11351, 4049}


AVOIDABLE = {id_: spell["name"] for spell in LEGACY["avoidable"] for id_ in spell["ids"]}
DEBUFFS = {id_: spell["name"] for spell in LEGACY["debuffs"] for id_ in spell["ids"]}
TRINKETS = {spell["name"]: spell for spell in LEGACY["trinkets"]}
HITS = ("miss", "hit", "critical", "absorbed", "blocked", "blockedcritical", "glancing",
        "dodge", "parry", "deflect", "immune", "misfire", "reflect", "evade", "resist", "crushing",
        "partialresisted", "partialresistedcritical")
COOLDOWN_AURAS = {"Blessing of Protection": {1022, 5599, 10278}, "Bloodlust / Heroism": {2825, 32182},
                  "Innervate": {29166}, "Power Infusion": {10060}}
CAST_ROWS = {"Caster": (60, 73, 80), "Healer": (60, 72, 79),
             "Physical": (55, 67, 74), "Tank": (56, 60, 67)}
CAST_AURAS = {
    "WC uptime": {12579}, "Fire Vuln": {22959}, "Shadow Vuln": {15258},
    "Expose Weakness": {34503}, "Deep Wounds": {12834, 12849, 12867, 12721},
    "Flurry": {12966, 12967, 12968, 12969, 12970},
}
VT = {34914, 34916, 34917}
STACKED_DEBUFFS = {
    "Scorch%": ({22959}, {2948, 8444, 8445, 8446, 10205, 10206, 10207, 27073, 27074}),
    "Sunder Armor%": ({7386, 7405, 8380, 11596, 11597, 25225}, {7386, 7405, 8380, 11596, 11597, 25225}),
}


def hit_type(event):
    hit = event.get("missType") or event.get("hitType")
    if isinstance(hit, int) and 0 <= hit < len(HITS):
        return HITS[hit]
    if isinstance(hit, str):
        return hit.casefold().replace("hit", "").replace("blow", "") or "hit"
    if event.get("isCritical") or event.get("isCriticalHit"):
        return "critical"
    if event.get("isCrushingBlow"):
        return "crushing"
    return "miss" if event_type(event) == "miss" else "hit"


def ratio(count, total):
    return f"{count:,} ({count / total:.1%})" if count and total else count


@dataclass
class Performance:
    casts: Counter = field(default_factory=Counter)
    uses: Counter = field(default_factory=Counter)
    cast_events: list = field(default_factory=list)
    cast_starts: dict = field(default_factory=dict)
    boss_swings: list = field(default_factory=list)
    seal_procs: dict = field(default_factory=lambda: defaultdict(set))
    cooldowns: Counter = field(default_factory=Counter)
    damage: Counter = field(default_factory=Counter)
    hits: Counter = field(default_factory=Counter)
    healing: Counter = field(default_factory=Counter)
    overheal: Counter = field(default_factory=Counter)
    absorbs: Counter = field(default_factory=Counter)
    incoming: Counter = field(default_factory=Counter)
    outgoing: Counter = field(default_factory=Counter)
    heals: Counter = field(default_factory=Counter)
    interrupts: Counter = field(default_factory=Counter)
    misc: Counter = field(default_factory=Counter)
    avoidable: Counter = field(default_factory=Counter)
    debuffs: Counter = field(default_factory=Counter)


def collect(report):
    metrics = {who: Performance() for who in report.players}
    consumable_name = {id_: name for name, ids in CONSUMABLES.items() for id_ in ids
                       if not name.startswith("Gift of Arthas")}
    known_uses = defaultdict(list)
    extra_uses = defaultdict(set)
    cast_begins = {}
    ignored_casts = FOREVER_ENGINEERING_PROCS if is_forever(getattr(report, "profile", TBC)) else ()
    for event in report.events("casts"):
        who = actor_id(event, "source")
        spell = ability_id(event)
        if who not in metrics or not spell or spell in ignored_casts:
            continue
        kind = event_type(event)
        if kind == "begincast":
            cast_begins[who, spell] = event["timestamp"]
        elif kind == "cast":
            p = metrics[who]
            p.casts[spell] += 1
            fight = report.fight_for(event)
            p.cast_events.append((fight, event))
            p.cooldowns[(spell, bool(fight and fight.encounter))] += 1
            timestamp = event["timestamp"]
            begin = cast_begins.pop((who, spell), timestamp)
            if 0 < timestamp - begin <= 12000:
                p.cast_starts[timestamp, spell] = begin
            if spell in consumable_name:
                known_uses[who, consumable_name[spell]].append(timestamp)
    for event in report.events("damage_done"):
        source, target = actor_id(event, "source"), actor_id(event, "target")
        who = report.owner(source)
        kind = event_type(event)
        if who not in metrics or kind not in {"damage", "miss"}:
            continue
        p = metrics[who]
        spell = ability_id(event)
        hit = hit_type(event)
        if who == source:
            p.outgoing[hit] += 1
            p.outgoing["total"] += 1
        if kind == "damage":
            fight = report.fight_for(event)
            if fight and target in fight.enemies:
                p.avoidable["Damage to hostile players"] += amount(event)
            if event.get("targetIsFriendly") or report.owner(target) in report.player_set:
                continue
            p.damage[spell] += amount(event)
            p.hits[AOE_ALIASES.get(spell, spell)] += 1
            if source == who and report.classes[who] == "Paladin" and fight and fight.encounter:
                stamp = event["timestamp"]
                if spell in {1, 6603}:
                    p.boss_swings.append((target, stamp))
                elif spell == 20424:
                    p.seal_procs[target, "command"].add(stamp)
                elif spell in {31893, 348701} or report.spell(spell, event).casefold() in {
                    "seal of blood", "seal of the martyr"
                }:
                    p.seal_procs[target, "blood"].add(stamp)
    for event in report.events("damage_taken"):
        who = actor_id(event, "target")
        kind = event_type(event)
        if who not in metrics or kind not in {"damage", "miss"}:
            continue
        p, spell = metrics[who], ability_id(event)
        source = actor_id(event, "source")
        hit = hit_type(event)
        if spell in {1, 6603} or report.spell(spell, event).casefold() == "melee":
            p.incoming[hit] += 1
            p.incoming["total"] += 1
            if event.get("blocked") and hit not in {"blocked", "blockedcritical"}:
                p.incoming["blocked"] += 1
        if kind == "damage":
            raw = event.get("unmitigatedAmount") or amount(event) + (event.get("absorbed") or 0)
            p.misc["raw absorbed"] += event.get("absorbed") or 0
            if event.get("reflected") or hit == "reflect":
                p.avoidable["Damage reflected"] += raw
            elif source and (event.get("sourceIsFriendly") or report.owner(source) in report.player_set):
                p.avoidable["Friendly Fire"] += raw
            elif spell in AVOIDABLE and not (report.roles[who] == "Tank" and spell == 15589):
                p.avoidable[AVOIDABLE[spell]] += raw
    for event in report.events("healing"):
        spell = ability_id(event)
        source, target = report.owner(actor_id(event, "source")), actor_id(event, "target")
        kind = event_type(event)
        if kind == "absorbed" or (kind == "heal" and event.get("absorb") is True):
            if target in metrics:
                metrics[target].absorbs[spell] += amount(event) or event.get("absorbed") or 0
        elif source in metrics and kind == "heal":
            p = metrics[source]
            p.healing[spell] += amount(event)
            p.overheal[spell] += event.get("overheal") or 0
            p.heals[hit_type(event)] += 1
            p.heals["total"] += 1
            if source == target and spell in consumable_name:
                extra_uses[source, consumable_name[spell]].add(event["timestamp"])
    for event in report.events("interrupts"):
        source = report.owner(actor_id(event, "source"))
        if source not in metrics or event_type(event) != "interrupt":
            continue
        interrupted = event.get("extraAbilityGameID") or event.get("interruptAbilityGameID") or 0
        details = event.get("extraAbility") or {}
        spell = details.get("name") or report.spell(interrupted or details.get("guid"))
        enemy = report.actor(actor_id(event, "target"))
        metrics[source].interrupts[f"{spell} ({enemy})"] += 1
    for event in report.events("deaths"):
        who, fight = actor_id(event, "target"), report.fight_for(event)
        if who in metrics and fight and not fight.encounter and event_type(event) == "death":
            metrics[who].misc["trash deaths"] += 1
    for event in report.events("debuffs"):
        who, spell = actor_id(event, "target"), ability_id(event)
        if who in metrics and spell in DEBUFFS and event_type(event) == "applydebuff":
            metrics[who].debuffs[DEBUFFS[spell]] += 1
    standalone = Counter()
    for event in report.events("extras"):
        if event_type(event) == "absorbed":
            target = actor_id(event, "target")
            if target in metrics:
                standalone[target, ability_id(event)] += amount(event) or event.get("absorbed") or 0
            continue
        who = actor_id(event, "target") or actor_id(event, "source")
        if who in metrics and ability_id(event) in {25504, 33750, 8232, 8512, 10608, 10610, 25585, 25587}:
            metrics[who].misc["windfury"] += event.get("extraAttacks") or amount(event) or 1
    for (who, spell), value in standalone.items():
        metrics[who].absorbs[spell] = max(value, metrics[who].absorbs[spell])
    for event in report.events("buffs"):
        who, fight = actor_id(event, "target"), report.fight_for(event)
        spell = ability_id(event)
        if who in metrics and fight and fight.encounter and ability_id(event) == 23060 and event_type(event) == "applybuff":
            metrics[who].misc["squawk"] += 1
        if (who in metrics and spell in consumable_name and who == actor_id(event, "source")
                and event_type(event) in {"applybuff", "refreshbuff"} and spell not in {27031, 18610}):
            extra_uses[who, consumable_name[spell]].add(event["timestamp"])
    for event in report.events("resources"):
        spell = ability_id(event)
        source = actor_id(event, "source")
        if (source in metrics and source == actor_id(event, "target") and spell in consumable_name
                and event_type(event) == "resourcechange"):
            extra_uses[source, consumable_name[spell]].add(event["timestamp"])
    for who, name in known_uses.keys() | extra_uses.keys():
        timestamps = sorted(known_uses[who, name])
        count = len(timestamps)
        for timestamp in sorted(extra_uses[who, name]):
            index = bisect_left(timestamps, timestamp - 900)
            if index == len(timestamps) or timestamps[index] > timestamp + 900:
                timestamps.insert(index, timestamp)
                count += 1
        metrics[who].uses[name] = count
    return metrics


def general_metric(sheet, label, values, color=None):
    row = sheet.max_row + 1
    put(sheet, row, 1, label)
    for col, value in enumerate(values, 2):
        paint(put(sheet, row, col, value), color)
    return row


# Group observed shield names visually, without inferring item IDs or ranks.
ABSORB_FAMILIES = (
    (("nature protection", "nature absorption"), "B6D7A8"),
    (("arcane protection", "arcane absorption"), "FFF2CC"),
    (("fire protection", "fire absorption", "fire ward"), "EA9999"),
    (("frost protection", "frost absorption", "frost ward", "ice deflector", "ice barrier"), "A4C2F4"),
    (("shadow protection", "shadow absorption", "shadow ward"), "B4A7D6"),
    (("mana shield",), "D0E0E3"),
)


def forever_absorbs(sheet, report, metrics):
    section = sheet.max_row + 2
    put(sheet, section, 1, "Damage absorbed")
    spells = {spell: report.abilities.get(spell, "Unknown shield")
              for p in metrics.values() for spell, value in p.absorbs.items() if spell and value}
    priest_shields = {spell for spell, name in spells.items() if name.casefold() == "power word: shield"}

    def family(spell):
        name = spells[spell].casefold()
        return next((i for i, (labels, _) in enumerate(ABSORB_FAMILIES) if any(label in name for label in labels)),
                    len(ABSORB_FAMILIES))

    other = spells.keys() - priest_shields
    palette = [color for _, color in ABSORB_FAMILIES] + [EVENT_COLORS["Attributed absorbs"]]
    for spell in sorted(other, key=lambda spell: (family(spell), spells[spell].casefold(), spell)):
        general_metric(sheet, f"{spells[spell]} ({spell})",
                       (metrics[who].absorbs[spell] for who in report.players), palette[family(spell)])

    def total(who, ids):
        return sum(metrics[who].absorbs[spell] for spell in ids)

    general_metric(sheet, "Power Word: Shield (excluded from subtotal)",
                   (total(who, priest_shields) for who in report.players), "FFF2CC")
    general_metric(sheet, "Attributed absorbs (excluding Power Word: Shield)",
                   (total(who, other) for who in report.players), "CCCCCC")
    general_metric(sheet, "Unattributed absorbs (estimate)",
                   (max(0, metrics[who].absorbs[0], metrics[who].misc["raw absorbed"] - total(who, spells))
                    for who in report.players), EVENT_COLORS["Unattributed absorbs"])
    return section


def forever_engineering(sheet, report, metrics):
    section = sheet.max_row + 2
    put(sheet, section, 1, "Engineering etc. (⌀ = avg. hits per use)")
    observed = [item for item in FOREVER_ENGINEERING_OBSERVED if any(
        any(p.casts[spell] for spell in item.casts) or any(p.hits[spell] for spell in item.damage_ids)
        for p in metrics.values())]
    items = (*FOREVER_ENGINEERING, *observed)

    def uses(p, item):
        casts = sum(p.casts[spell] for spell in item.casts)
        hits = sum(p.hits[spell] for spell in item.damage_ids)
        if casts and item.damage_ids:
            return f"{casts:,} (⌀ {hits / casts:.1f})"
        return f"0 ({hits:,} {'hit' if hits == 1 else 'hits'})" if hits else casts

    for item in items:
        general_metric(sheet, item.name, (uses(metrics[who], item) for who in report.players), item.fill)
    ids = {spell for item in items for spell in item.damage_ids}
    general_metric(sheet, "Damage done with Engineering etc. (total)",
                   (sum(metrics[who].damage[spell] for spell in ids) for who in report.players), "F47979")
    general_metric(sheet, "Damage done with Oil of Immolation (included above)",
                   (sum(metrics[who].damage[spell] for spell in IMMOLATION_OIL.damage_ids)
                    for who in report.players), IMMOLATION_OIL.fill)
    return section


def general_forever(sheet, report, metrics):
    """Forever General: measured prep and observed events, never TBC checklists."""
    from statistics import mean

    put(sheet, 1, 1, "WoW Forever — report-wide performance")
    put(sheet, 3, 1, "Boss-pull preparation (duration-weighted)")
    put(sheet, 4, 1, "Core prep: Flask / Elixir / Well Fed")
    categories = tuple(FOREVER_PREP)
    for row, name in enumerate(categories, 5):
        put(sheet, row, 1, f"{name} uptime on boss pulls")
    event_start = 6 + len(categories)
    put(sheet, event_start, 1, "Consumables")
    use_totals, _ = usage_counts(report)
    groups = (
        ("Potion uses (catalogued effects)", "Potions", PREP_COLORS["Potion"]),
        ("Healthstone uses (observed)", "Healthstones", PREP_COLORS["Healthstone"]),
        ("Rune uses (observed)", "Runes", PREP_COLORS["Rune"]),
        ("Mana potion uses (included above)", "Mana potions", PREP_COLORS["Potion"]),
        ("Oil applications (observed casts)", "Oil applications", PREP_COLORS["Weapon enhancement"]),
        ("Other recovery uses (observed)", "Other recovery", PREP_COLORS["Recovery"]),
        ("Anti-venom uses (observed casts)", "Anti-venom", PREP_COLORS["Anti-venom"]),
    )
    for row, (label, _, _) in enumerate(groups, event_start + 1):
        put(sheet, row, 1, label)
    spell_start = event_start + len(groups) + 2
    item_ids = sorted(set().union(*USE_GROUPS.values()),
                      key=lambda spell: (spell not in FOREVER_POTIONS, spell not in FOREVER_STONES,
                                         spell not in FOREVER_RUNES, spell not in FOREVER_OILS,
                                         spell not in FOREVER_RECOVERY,
                                         FOREVER_NAMES[spell], spell))
    for row, spell in enumerate(item_ids, spell_start):
        put(sheet, row, 1, f"{FOREVER_NAMES[spell]} ({spell}) uses")

    for col, who in enumerate(report.players, 2):
        color_player(put(sheet, 1, col, report.actor(who)), report.classes[who])
        attempts = [fight for fight in report.bosses if fight.duration and report.participation(who, fight)]
        observed = [(fight.duration, prep_uptime(report, who, [(fight.start, fight.end)]))
                    for fight in attempts]

        def weighted(category):
            values = [(length, data[category]) for length, data in observed if data[category] is not None]
            return (sum(length * value for length, value in values) / sum(length for length, _ in values)
                    if values else None)

        per_pull_core = [(length, mean(values)) for length, data in observed
                         if (values := [data[name] for name in FOREVER_CORE if data[name] is not None])]
        put(sheet, 4, col, (sum(length * value for length, value in per_pull_core) /
                            sum(length for length, _ in per_pull_core)) if per_pull_core else None, PERCENT)
        for row, category in enumerate(categories, 5):
            put(sheet, row, col, weighted(category), PERCENT)
        for row, (_, group, _) in enumerate(groups, event_start + 1):
            put(sheet, row, col, sum(use_totals[who, spell] for spell in USE_GROUPS[group]))

        for row, spell in enumerate(item_ids, spell_start):
            put(sheet, row, col, use_totals[who, spell])
    for row, category in enumerate(categories, 5):
        for col in range(1, sheet.max_column + 1):
            cell = sheet.cell(row, col)
            paint(cell, PREP_COLORS[category] if col == 1 or cell.value is not None else "D9D9D9")
        if category in FOREVER_CORE and sheet.max_column > 1:
            numeric_bands(sheet, f"B{row}:{get_column_letter(sheet.max_column)}{row}",
                          tuple(zip(CORE_THRESHOLDS, CORE_GRADE_TEXT)), operator=">", use_font=True)
    if sheet.max_column > 1:
        for col in range(2, sheet.max_column + 1):
            if sheet.cell(4, col).value is None:
                paint(sheet.cell(4, col), "D9D9D9")
        numeric_bands(sheet, f"B4:{get_column_letter(sheet.max_column)}4",
                      tuple(zip(CORE_THRESHOLDS, ("6AA84F", "93C47D", "B6D7A8",
                                                        "FFF2CC", "F4CCCC", "EA9999"))), operator=">")
    for row, (_, _, color) in enumerate(groups, event_start + 1):
        for col in range(1, sheet.max_column + 1):
            paint(sheet.cell(row, col), color)
    for row, spell in enumerate(item_ids, spell_start):
        color = (PREP_COLORS["Healthstone"] if spell in FOREVER_STONES else
                 PREP_COLORS["Rune"] if spell in FOREVER_RUNES else
                 PREP_COLORS["Recovery"] if spell in FOREVER_RECOVERY else
                 PREP_COLORS["Anti-venom"] if spell in FOREVER_ANTI_VENOM else
                 PREP_COLORS["Weapon enhancement"] if spell in FOREVER_OILS else potion_color(FOREVER_NAMES[spell]))
        for col in range(1, sheet.max_column + 1):
            paint(sheet.cell(row, col), color)
    absorbs = forever_absorbs(sheet, report, metrics)
    engineering = forever_engineering(sheet, report, metrics)
    interrupts = sheet.max_row + 2
    put(sheet, interrupts, 1, "Interrupted spells")
    general_metric(sheet, "# of interrupted spells", (sum(metrics[who].interrupts.values()) for who in report.players),
                   "F4CCCC")
    detail = general_metric(sheet, "Names and sources of interrupted spells", (
        "\n".join(f"{name} ×{count}" if count > 1 else name
                  for name, count in sorted(metrics[who].interrupts.items(), key=lambda pair: pair[0].casefold())) or None
        for who in report.players))
    put(sheet, sheet.max_row + 2, 1, "Fills identify item families, not grades. Core prep is graded; unknown is gray. "
        "Consumable uses deduplicate casts and eligible instant effects. Shared effect IDs cannot identify the exact item. "
        "See Mana potions for tiers and logged gains. Engineering uses count logged casts only; hits include Oil ticks.")
    legacy_matrix(sheet, sections={3, event_start, absorbs, engineering, interrupts},
                  detail_rows={detail}, freeze="B3")


def general_other(sheet, report, metrics):
    put(sheet, 1, 1, "Unsupported game version — observed events only")
    put(sheet, 3, 1, "No consumable, enchant, or mechanics rule set for this game version.")
    for row, label in enumerate(("Casts", "Interrupts", "Damage done", "Effective healing", "Attributed absorbs"), 5):
        put(sheet, row, 1, label)
    for col, who in enumerate(report.players, 2):
        p = metrics[who]
        color_player(put(sheet, 1, col, report.actor(who)), report.classes[who])
        for row, value in enumerate((sum(p.casts.values()), sum(p.interrupts.values()),
                                     sum(p.damage.values()), sum(p.healing.values()),
                                     sum(p.absorbs.values())), 5):
            put(sheet, row, col, value)
    readability(sheet, "B5", (1, 3), width_limits={1: (48, 70), "default": (16, 28)})


def general(sheet, report, metrics):
    profile = getattr(report, "profile", TBC)
    if is_forever(profile):
        return general_forever(sheet, report, metrics)
    if not is_tbc(profile):
        return general_other(sheet, report, metrics)
    groups = {2, 21, 32, 42, 46}
    layout = {int(row): name for row, name in LAYOUTS["General"].items()}
    gift = report.uptime(None, {11374}, "enemy_debuffs") or 0
    layout[19] = f"Gift of Arthas (uptime% - overall: {gift:.0%})"
    layout[46] = "Additional consumables and absorb breakdown"
    # TBC-only rows are dropped before anything is written, and their names are
    # remembered so the trailing blocks do not re-add them below.
    dropped = {name for name in layout.values() if drops_row(profile, "General", name)}
    dropped |= {name for name in set(CONSUMABLES) | set(ENGINEERING) if drops_row(profile, "General", name)}
    layout = {row: name for row, name in layout.items() if name not in dropped}
    groups &= set(layout)
    engineering = {name: ids for name, ids in ENGINEERING.items() if name not in dropped}
    for row, label in layout.items():
        put(sheet, row, 1, label)
    printed = set(layout.values())
    extra_spells = [(group, name) for group, names in (
        ("uses", CONSUMABLES), ("absorbed", sorted(set(ABSORB_NAMES.values()))))
        for name in names if name not in printed and name not in dropped
        and name not in {"Power Word: Shield", "Gift of Arthas (uptime%)"}]
    for row, (group, name) in enumerate(extra_spells, 47):
        put(sheet, row, 1, f"{name} ({group})")
    extra_row = 47 + len(extra_spells)
    put(sheet, extra_row, 1, "Absorbed damage without shield attribution")
    put(sheet, extra_row + 2, 1, "Engineering hits and damage by ability")
    groups.add(extra_row + 2)
    for index, name in enumerate(engineering):
        put(sheet, extra_row + 3 + 2 * index, 1, f"{name} (hits)")
        put(sheet, extra_row + 4 + 2 * index, 1, f"{name} (damage)")
    for col, who in enumerate(report.players, 2):
        p = metrics[who]
        color_player(put(sheet, 1, col, report.actor(who)), report.classes[who])
        absorbed = Counter()
        for spell, numeric in p.absorbs.items():
            name = ABSORB_NAMES.get(spell)
            if name:
                absorbed[name] += numeric
        uses = {name: p.uses[name] for name in CONSUMABLES}
        hits = {name: sum(p.hits[id_] for id_ in ids) for name, ids in engineering.items()}
        for row, label in layout.items():
            if label in uses:
                put(sheet, row, col, uses[label])
            elif label in absorbed or label in ABSORB_NAMES.values():
                put(sheet, row, col, absorbed[label])
            elif label in ENGINEERING:
                count = sum(p.casts[id_] for id_ in ENGINEERING[label])
                put(sheet, row, col, f"{count:,} (⌀ {hits[label] / count:.1f})" if count else hits[label])
        engineering_total = sum(p.damage[id_] for id_ in set().union(*engineering.values()))
        put(sheet, 19, col, report.uptime(None, {11374}, "enemy_debuffs", source=who, windows=report.windows(who)), PERCENT)
        put(sheet, 28, col, sum(p.absorbs[id_] for id_ in PWS))
        put(sheet, 30, col, sum(value for id_, value in p.absorbs.items() if id_ and id_ not in PWS))
        put(sheet, 39, col, engineering_total)
        put(sheet, 40, col, sum(p.damage[id_] for id_ in ENGINEERING["Oil of Immolation"]))
        put(sheet, 43, col, sum(p.interrupts.values()))
        put(sheet, 44, col, ", ".join(p.interrupts) if p.interrupts else None)
        for row, (group, name) in enumerate(extra_spells, 47):
            put(sheet, row, col, {"uses": uses, "absorbed": absorbed}[group][name])
        unattributed = max(0, p.misc["raw absorbed"] - sum(v for id_, v in p.absorbs.items() if id_))
        put(sheet, extra_row, col, unattributed)
        for index, (name, ids) in enumerate(engineering.items()):
            put(sheet, extra_row + 3 + 2 * index, col, hits[name])
            put(sheet, extra_row + 4 + 2 * index, col, sum(p.damage[id_] for id_ in ids))
    color_rows = {row: GENERAL_COLORS.get(label) for row, label in layout.items()}
    color_rows[19] = GENERAL_COLORS["Gift of Arthas (uptime%)"]
    color_rows[extra_row] = "CCCCCC"
    color_rows.update({row: GENERAL_COLORS.get(name) for row, (_, name) in enumerate(extra_spells, 47)})
    for index, name in enumerate(engineering):
        color_rows[extra_row + 3 + 2 * index] = color_rows[extra_row + 4 + 2 * index] = GENERAL_COLORS.get(name)
    for row, color in color_rows.items():
        if color:
            for col in range(2, sheet.max_column + 1):
                paint(sheet.cell(row, col), color)
    # This legacy matrix has no formulas or ranges yet; reserve row 2 before styling.
    sheet.insert_rows(2)
    readability(sheet, "B3", (1,), {row + 1 for row in groups}, {1: (40, 59), "default": (14, 28)})


def role_values(report, who, p):
    out, inc, heals = p.outgoing, p.incoming, p.heals
    values = dict(p.avoidable)
    values.update(p.debuffs)
    values.update({
        "Battle Shout uptime on you%": report.uptime(who, {6673, 5242, 6192, 11549, 11550, 11551, 25289, 2048}),
        "Commanding Shout uptime on you%": report.uptime(who, {469}),
        "Critical heals done": ratio(heals["critical"], heals["total"]),
        "Critical outgoing": ratio(sum(out[key] for key in ("critical", "blockedcritical", "partialresistedcritical")), out["total"]),
        "Critical incoming (Melee hits)": ratio(sum(inc[key] for key in ("critical", "blockedcritical")), inc["total"]),
        "Crushing Blow incoming (Melee hits)": ratio(inc["crushing"], inc["total"]),
        "Blocked incoming (Melee hits)": ratio(inc["blocked"] + inc["blockedcritical"], inc["total"]),
        "# of extra Windfury Attacks": p.misc["windfury"],
        "# of Battle Squawk buffs on bosses": p.misc["squawk"],
        "# of deaths in total (just on trash)": p.misc["trash deaths"],
        "Total (partly) avoidable damage taken": sum(p.avoidable.values()),
    })
    for key in ("dodge", "miss", "parry", "resist"):
        values[f"{key.title()} outgoing"] = ratio(out[key], out["total"])
    for key in ("dodge", "immune", "miss", "parry"):
        values[f"{key.title()} incoming (Melee hits)"] = ratio(inc[key], inc["total"])
    for name, rule in TRINKETS.items():
        if rule.get("aura"):
            values[name] = report.uptime(who, set(rule["ids"]))
        else:
            values[name] = sum(p.casts[id_] for id_ in rule["ids"])
    return values


def role_summary_forever(sheet, report, players, metrics, role):
    """Era-neutral role view. No TBC encounter, trinket, or spell assumptions."""
    put(sheet, 1, 1, f"{'WoW Forever' if is_forever(report.profile) else 'Other game version'} — {role} (observed events)")
    death_rows = ("Deaths on boss pulls", "Deaths on trash")
    combat_rows = ("Damage done", "DPS (participated fight time)", "Effective healing", "HPS (participated fight time)",
                   "Overhealing", "Damage taken", "Interrupts")
    combat = 5
    breakdown = combat + len(combat_rows) + 2
    put(sheet, combat, 1, "Combat totals")
    put(sheet, breakdown, 1, "Damage by ability" if role != "Healer" else "Effective healing by ability")
    rows = dict((*enumerate(death_rows, 2), *enumerate(combat_rows, combat + 1)))
    for row, label in rows.items():
        put(sheet, row, 1, label)
    deaths, taken = Counter(), Counter()
    for event in report.events("deaths"):
        who = actor_id(event, "target")
        fight = report.fight_for(event)
        if who in players and fight and event_type(event) == "death":
            deaths[who, bool(fight.encounter)] += 1
    for event in report.events("damage_taken"):
        who = actor_id(event, "target")
        if who in players and event_type(event) == "damage":
            taken[who] += amount(event)
    abilities = defaultdict(set)
    for who in players:
        for spell, total in (metrics[who].healing if role == "Healer" else metrics[who].damage).items():
            if total:
                abilities[report.spell(spell)].add(spell)
    names = sorted(abilities, key=str.casefold)
    for row, name in enumerate(names, breakdown + 1):
        put(sheet, row, 1, name)
    for col, who in enumerate(players, 2):
        p = metrics[who]
        color_player(put(sheet, 1, col, report.actor(who)), report.classes[who])
        seconds = sum(end - start for start, end in union_windows(report.windows(who))) / 1000
        damage, healing = sum(p.damage.values()), sum(p.healing.values())
        values = (deaths[who, True], deaths[who, False], damage, round(damage / seconds, 1) if seconds else None,
                  healing, round(healing / seconds, 1) if seconds else None,
                  sum(p.overheal.values()), taken[who], sum(p.interrupts.values()))
        for (row, label), value in zip(rows.items(), values):
            paint(put(sheet, row, col, value), ROLE_COLORS[label] if value is not None else "D9D9D9")
        totals = p.healing if role == "Healer" else p.damage
        for row, name in enumerate(names, breakdown + 1):
            ids = abilities[name]
            cell = put(sheet, row, col, sum(totals[spell] for spell in ids))
            if cell.value:
                paint(cell, cast_color(report.classes[who], name, ids))
    legacy_matrix(sheet, sections={combat, breakdown})


def role_summary(sheet, report, players, metrics, role):
    if not is_tbc(getattr(report, "profile", TBC)):
        return role_summary_forever(sheet, report, players, metrics, role)
    profile = getattr(report, "profile", TBC)
    sections = {"Stats and Miscellanous", "Trinkets and Racials", "Raw avoidable damage taken by tracked abilities",
                "Avoidable debuffs applied by tracked abilities"}
    layout = {int(row): label for row, label in LAYOUTS[role].items()}
    # Drop rows that only describe TBC (BT mechanics, TBC trinkets) instead of
    # leaving them at zero, which would read as "nobody did this".
    layout = {row: label for row, label in layout.items() if not drops_row(profile, "role", label)}
    dropped = {label.partition(" (")[0] for label in LAYOUTS[role].values() if drops_row(profile, "role", label)}
    first_extra = max(layout) + 3
    existing = {label.partition(" (")[0] for label in layout.values()}
    other = sorted({key for who in players for key in (metrics[who].avoidable | metrics[who].debuffs)
                    if key.partition(" (")[0] not in existing | dropped})
    if other:
        layout[first_extra] = "Other tracked encounter mechanics"
        sections.add(layout[first_extra])
        layout.update({row: key for row, key in enumerate(other, first_extra + 1)})
    performance = max(layout) + 2
    put(sheet, performance, 1, "Combat totals")
    for row, title in enumerate(("Damage done", "DPS", "Effective healing", "HPS", "Overhealing"), performance + 1):
        put(sheet, row, 1, title)
    abilities = defaultdict(set)
    for who in players:
        for id_, total in (metrics[who].healing if role == "Healer" else metrics[who].damage).items():
            if total:
                abilities[report.spell(id_)].add(id_)
    breakdown = performance + 7
    put(sheet, breakdown, 1, "Effective healing by ability" if role == "Healer" else "Damage by ability")
    for row, name in enumerate(sorted(abilities), breakdown + 1):
        put(sheet, row, 1, name)
    for row, label in layout.items():
        put(sheet, row, 1, label)
    for col, who in enumerate(players, 2):
        color_player(put(sheet, 1, col, report.actor(who)), report.classes[who])
        p = metrics[who]
        values = role_values(report, who, p)
        for row, label in layout.items():
            if label in sections:
                continue
            short = label.partition(" (")[0]
            value = values.get(label, values.get(short, 0))
            cell = put(sheet, row, col, value, PERCENT if isinstance(value, float) and
                       (label.endswith("%") or label in TRINKETS) else None)
            paint(cell, ROLE_METRIC_COLORS.get(label) or ROLE_METRIC_COLORS.get(short),
                  font="0000FF" if value and short in DAMAGE_COLORS else None)
        seconds = sum(b - a for a, b in union_windows(report.windows(who))) / 1000
        damage, healing = sum(p.damage.values()), sum(p.healing.values())
        for row, val in enumerate((damage, round(damage / seconds, 1) if seconds else None, healing,
                                   round(healing / seconds, 1) if seconds else None, sum(p.overheal.values())),
                                  performance + 1):
            put(sheet, row, col, val)
        totals = p.healing if role == "Healer" else p.damage
        spells = SPELL_COLORS.get(report.classes[who], {})
        for row, name in enumerate(sorted(abilities), breakdown + 1):
            ids = abilities[name]
            cell = put(sheet, row, col, sum(totals[id_] for id_ in ids))
            if cell.value:
                paint(cell, spells.get(max(sorted(ids), key=totals.__getitem__)))
    section_rows = [row for row, label in layout.items() if label in sections]
    readability(sheet, "B2", (1,), (*section_rows, performance, breakdown), {1: (44, 65), "default": (15, 24)})
    if players:
        first = next(row + 1 for row, label in layout.items() if label.startswith("Raw avoidable damage"))
        last = next(row for row, label in layout.items() if label.startswith("Total (partly)"))
        col = get_column_letter(sheet.max_column)
        for limit, color in ((1.75, "EA9999"), (1.25, "F9CB9C")):
            base = f'AVERAGEIF($B{first}:${col}{first},">0")'
            color_rule(sheet, f"B{first}:{col}{last}", f"IFERROR(B{first}>{limit}*{base},FALSE)", color)


def activity_table(report, key):
    table = (report.raw.get("summary") or {}).get(key) or {}
    table = table.get("data", table) if isinstance(table, dict) else {}
    if not isinstance(table, dict):
        return {}
    return {row["id"]: row["activeTime"] for row in table.get("entries") or []
            if isinstance(row, dict) and "id" in row and isinstance(row.get("activeTime"), (int, float))}


def cast_activity(player, single, aoe):
    ranges = [[], []]
    last_end = defaultdict(int)
    for fight, event in sorted(player.cast_events, key=lambda row: row[1]["timestamp"]):
        id_ = ability_id(event)
        if not fight or id_ not in single and id_ not in aoe:
            continue
        is_aoe = id_ in aoe
        duration = (aoe if is_aoe else single)[id_]
        if duration <= 0:
            continue
        ts = event["timestamp"]
        observed = player.cast_starts.get((ts, id_))
        if observed is not None:
            start, end = observed, ts
        elif duration > 1500:
            start, end = ts - duration, ts
        else:
            start, end = ts, ts + duration
        start = max(fight.start, start, last_end[fight.id])
        end = min(fight.end, end)
        if start < end:
            ranges[is_aoe].append((start, end))
            last_end[fight.id] = end
    return [merged_duration(group, 0, float("inf")) for group in ranges]


def stacks_index(report):
    ids = {spell: label for label, (aura, _) in STACKED_DEBUFFS.items() for spell in aura}
    stacks = defaultdict(list)
    types = {"applydebuff": 1, "applydebuffstack": 1, "removedebuff": 0, "removedebuffstack": 0}
    for event in report.events("enemy_debuffs"):
        kind = event_type(event)
        label = ids.get(ability_id(event))
        if label and kind in types and (fight := report.fight_for(event)):
            stacks[label, fight.id, actor_id(event, "target")].append(
                (event["timestamp"], event.get("stack") or event.get("stacks") or types[kind]))
    return {key: sorted(points, key=lambda point: point[0]) for key, points in stacks.items()}


def cast_value(report, who, player, row, stacks):
    ids = set(row["ids"])
    casts = sum(player.casts[id_] for id_ in ids)
    name = row["name"]
    if name.startswith("Melee"):
        casts = casts or player.hits[1] + player.hits[6603]
    if "twisted swings" in name and player.boss_swings:
        procs = {key: sorted(times) for key, times in player.seal_procs.items()}

        def within(target, seal, timestamp):
            times = procs.get((target, seal), [])
            idx = bisect_left(times, timestamp - 400)
            return idx < len(times) and times[idx] <= timestamp + 400

        twisted = sum(within(target, "command", timestamp) and within(target, "blood", timestamp)
                      for target, timestamp in player.boss_swings)
        return f"{casts:,} ({twisted / len(player.boss_swings):.1%})"
    if "VT efficiency" in name and casts:
        covered = sum(report.aura_present(actor_id(event, "target"), VT, event["timestamp"], "enemy_debuffs", who)
                      for _, event in player.cast_events if ability_id(event) in ids)
        return f"{casts:,} ({covered / casts:.1%})"
    if "overheal%" in name and casts:
        overheal = sum(player.overheal[id_] for id_ in ids)
        total = overheal + sum(player.healing[id_] for id_ in ids)
        return f"{casts:,} ({overheal / total:.1%})" if total else casts
    if "uptime" in name:
        aura = next((aura for label, aura in CAST_AURAS.items() if label in name), ids)
        friendly = any(word in name for word in ("Battle Shout", "Commanding Shout", "Slice and Dice",
                                                  "Earth Shield", "Water Shield", "Flurry"))
        uptime = report.uptime(None, aura, "buffs" if friendly else "enemy_debuffs", source=who,
                               windows=report.windows(who))
        if uptime or casts:
            return f"{casts:,} ({uptime or 0:.0%})"
    for label, (_, spells) in STACKED_DEBUFFS.items():
        if name.startswith(label):
            eligible = below = 0
            for fight, event in player.cast_events:
                target = actor_id(event, "target")
                if not fight or not target or ability_id(event) not in spells:
                    continue
                points = stacks.get((label, fight.id, target), [])
                index = bisect_left(points, event["timestamp"], key=lambda point: point[0])
                below += not index or points[index - 1][1] < 5
                eligible += 1
            return below / eligible if eligible else None
    return casts


def cast_sheet_forever(sheet, report, players, metrics, role):
    """Wide class spell lists with aligned totals, without inferring a rotation."""
    groups = defaultdict(list)
    for who in players:
        groups[report.classes[who]].append(who)
    put(sheet, 1, 1, f"{'WoW Forever' if is_forever(report.profile) else 'Other game version'} — {role} observed casts")
    put(sheet, 2, 1, "Observed casts")
    blocks = {}
    for class_, members in groups.items():
        names = defaultdict(set)
        for who in members:
            for spell, count in metrics[who].casts.items():
                if count:
                    names[report.spell(spell)].add(spell)
        blocks[class_] = names
    totals = max(map(len, blocks.values()), default=0) + 4
    put(sheet, totals, 1, "Cast totals and activity")
    totals_labels = ("Total casts", "Casts on boss pulls", "Casts on trash", "WCL active time % (not GCD uptime)")
    totals_colors = tuple(EVENT_COLORS[label.partition(" (")[0]] for label in totals_labels)
    ability_columns = []
    col = 2
    activity = activity_table(report, "healingActivity" if role == "Healer" else "damageActivity")
    for class_, members in groups.items():
        names = blocks[class_]
        ordered = sorted(names, key=str.casefold)
        ability_columns.append(col)
        put(sheet, 1, col, class_)
        for row, name in enumerate(ordered, 3):
            paint(put(sheet, row, col, name), cast_color(class_, name, names[name]))
        for offset, (label, color) in enumerate(zip(totals_labels, totals_colors), 1):
            paint(put(sheet, totals + offset, col, label), color, bold=offset == 1)
        for player_col, who in enumerate(members, col + 1):
            p = metrics[who]
            color_player(put(sheet, 1, player_col, report.actor(who)), class_)
            for row, name in enumerate(ordered, 3):
                paint(put(sheet, row, player_col, sum(p.casts[spell] for spell in names[name])),
                      cast_color(class_, name, names[name]))
            boss = sum(1 for fight, _ in p.cast_events if fight and fight.encounter)
            trash = sum(1 for fight, _ in p.cast_events if fight and not fight.encounter)
            total = sum(p.casts.values())
            duration = sum(b - a for a, b in union_windows(report.windows(who)))
            active = activity.get(who)
            values = (total, boss, trash, min(1, active / duration) if active is not None and duration else None)
            for offset, (value, color) in enumerate(zip(values, totals_colors), 1):
                paint(put(sheet, totals + offset, player_col, value, PERCENT if offset == 4 else None),
                      color if value is not None else "D9D9D9", bold=offset == 1)
        col += len(members) + 1
    put(sheet, sheet.max_row + 2, 1, "Names are reported abilities, not an expected rotation or cooldown score.")
    legacy_matrix(sheet, ability_columns=ability_columns, sections={2, totals})


def cast_sheet(sheet, report, players, metrics, role, stacks):
    if not is_tbc(getattr(report, "profile", TBC)):
        return cast_sheet_forever(sheet, report, players, metrics, role)
    classes = defaultdict(list)
    for who in players:
        classes[report.classes[who]].append(who)
    aoe_row, activity_row, cooldown_row = CAST_ROWS[role]
    longest = max((len(CLASSES.get(class_, {}).get("single", [])) for class_ in classes), default=0)
    aoe_row = max(aoe_row, longest + 4)
    longest_aoe = max((len(CLASSES.get(class_, {}).get("aoe", [])) for class_ in classes), default=0)
    activity_row = max(activity_row, aoe_row + longest_aoe + 3)
    cooldown_row = activity_row + 7
    bands = {2: "# of single target casts", aoe_row: "# of aoe casts", cooldown_row: "Class specific cooldowns"}
    for row, label in bands.items():
        put(sheet, row, 1, label)
    for row, label in enumerate(("seconds active on single target", "relative active % on single target",
                                 "relative active % total", "relative active % on aoe", "seconds active on aoe",
                                 "active % overall from WarcraftLogs"), activity_row):
        put(sheet, row, 1, label)
    wcl_activity = activity_table(report, "healingActivity" if role == "Healer" else "damageActivity")
    col = 2
    for class_, members in classes.items():
        rules = CLASSES.get(class_, {"single": [], "aoe": [], "cooldown": []})
        colors = ABILITY_COLORS.get(class_, {})
        put(sheet, 1, col, class_ + "s" if class_ != "Unknown" else class_)
        cooldowns = {rule["name"]: set(rule["ids"]) for rule in rules["cooldown"]
                     if rule["name"] not in {"Bloodlust", "Heroism"}}
        cooldowns = {**COOLDOWN_AURAS, **cooldowns}
        for group, start in (("single", 3), ("aoe", aoe_row + 1)):
            for row, rule in enumerate(rules[group], start):
                paint(put(sheet, row, col, rule["name"]), colors.get(rule["name"]))
        average_row = aoe_row + len(rules["aoe"]) + 1
        put(sheet, average_row, col, "# of hits per AoE cast on average")
        for index, name in enumerate(cooldowns):
            for suffix, part in enumerate(("on trash", "on bosses", "total")):
                cell = put(sheet, cooldown_row + 1 + index * 3 + suffix, col, f"{name} {part}")
                paint(cell, (COOLDOWN_COLORS.get(name) or colors.get(name)) if suffix < 2 else None,
                      bold=suffix == 2)
        known = {id_ for group in rules.values() for rule in group for id_ in rule["ids"]}
        single = {id_: rule.get("seconds", 1.5) * 1000 for rule in rules["single"] for id_ in rule["ids"]}
        aoe = {id_: rule.get("seconds", 1.5) * 1000 for rule in rules["aoe"] for id_ in rule["ids"]}
        extras = defaultdict(set)
        for who in members:
            for id_ in metrics[who].casts.keys() - known:
                extras[report.spell(id_)].add(id_)
        extra_row = cooldown_row + len(cooldowns) * 3 + 2
        if extras:
            put(sheet, extra_row, col, "Other observed casts")
        for row, name in enumerate(sorted(extras), extra_row + 1):
            paint(put(sheet, row, col, name), colors.get(name))
        for pcol, who in enumerate(members, col + 1):
            player = metrics[who]
            color_player(put(sheet, 1, pcol, report.actor(who)), class_)
            for group, start in (("single", 3), ("aoe", aoe_row + 1)):
                for row, rule in enumerate(rules[group], start):
                    value = cast_value(report, who, player, rule, stacks)
                    cell = put(sheet, row, pcol, value, PERCENT if isinstance(value, float) else None)
                    ranks = rule.get("lower_ranks", ())
                    lower_rank_used = 0 < len(ranks) < len(rule["ids"]) and any(player.casts[id_] for id_ in ranks)
                    paint(cell, colors.get(rule["name"]), font="980000" if lower_rank_used else None,
                          bold=True if lower_rank_used else None)
            aoe_ids = {id_ for rule in rules["aoe"] if "doesn't count" not in rule["name"] for id_ in rule["ids"]}
            cast_count = sum(player.casts[id_] for id_ in aoe_ids)
            if cast_count:
                put(sheet, average_row, pcol, round(sum(player.hits[id_] for id_ in aoe_ids) / cast_count, 2))
            st, splash = cast_activity(player, single, aoe)
            total = sum(end - start for start, end in union_windows(report.windows(who)))
            activity = wcl_activity.get(who)
            for offset, value in enumerate((round(st / 1000, 1), st / total if total else None,
                                             (st + splash) / total if total else None,
                                             splash / total if total else None, round(splash / 1000, 1),
                                             min(1, activity / total) if activity is not None and total else None)):
                put(sheet, activity_row + offset, pcol, value, PERCENT if offset in {1, 2, 3, 5} else None)
            for index, (name, ids) in enumerate(cooldowns.items()):
                ids = COOLDOWN_AURAS.get(name, ids)
                trash, boss = (sum(player.cooldowns[id_, scope] for id_ in ids) for scope in (False, True))
                if name in COOLDOWN_AURAS:
                    # Incoming grants and outgoing casts share self-casts. Count each application once.
                    ranges = set(report.intervals(who, ids))
                    boss = sum(bool(f := report.fight_for({"timestamp": start})) and bool(f.encounter) for start, _ in ranges)
                    trash = len(ranges) - boss
                for offset, value in enumerate((trash, boss, trash + boss)):
                    cell = put(sheet, cooldown_row + 1 + index * 3 + offset, pcol, value)
                    paint(cell, (COOLDOWN_COLORS.get(name) or colors.get(name)) if offset < 2 else None,
                          bold=offset == 2)
            for row, name in enumerate(sorted(extras), extra_row + 1):
                paint(put(sheet, row, pcol, sum(player.casts[id_] for id_ in extras[name])), colors.get(name))
        col += len(members) + 1
    for offset, color in ((0, "CCCCCC"), (2, "B7B7B7"), (4, "CCCCCC")):
        for column in range(1, sheet.max_column + 1):
            paint(sheet.cell(activity_row + offset, column), color, bold=True if offset == 2 else None)
    readability(sheet, "B2", (1,), bands, {1: (37, 44), "default": (14, 44)})


def build_rpb(report):
    workbook = Workbook()
    workbook.properties.description = f"{report.source_api} report {report.code}"
    metrics = collect(report)
    stacks = stacks_index(report) if is_tbc(getattr(report, "profile", TBC)) else {}
    workbook.active.title = "General"
    general(workbook.active, report, metrics)
    report_header(workbook.active, report)
    for cell in workbook.active[1][1:]:
        if cell.value is not None:
            dimension = workbook.active.column_dimensions[cell.column_letter]
            dimension.width = max(dimension.width, min(30, len(cell.value) * 1.2 + 3))
            cell.alignment = Alignment(horizontal="center", vertical="center", shrink_to_fit=True,
                                       wrap_text=False)
    for role in ROLES:
        players = [who for who in report.players if report.roles[who] == role]
        role_summary(workbook.create_sheet(role), report, players, metrics, role)
        cast_sheet(workbook.create_sheet(role + " - casts"), report, players, metrics, role, stacks)
    add_mana_sheets(workbook, report)
    return workbook
