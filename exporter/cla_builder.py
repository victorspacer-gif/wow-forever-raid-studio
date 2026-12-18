"""Combat Log Analytics worksheets for gear, consumables, drums and fight timing."""

from bisect import bisect_right
from collections import Counter, defaultdict
from datetime import timedelta
from statistics import mean

from openpyxl import Workbook
from openpyxl.styles import Alignment
from openpyxl.utils import get_column_letter

from cla_layout import cla_layout, jump
from excel_style import PERCENT, color_rule, numeric_bands, paint, put, readability, report_header, write_row
from game_profiles import TBC, drops_row, is_forever, is_tbc
from forever_colors import CORE_GRADE_TEXT, PREP_COLORS
from forever_data import (
    CORE_COLUMNS as FOREVER_CORE_COLUMNS, ENCHANT_EFFECTS as FOREVER_ENCHANT_EFFECTS,
    PREP_COLUMNS as FOREVER_PREP_COLUMNS,
    enchant_slots as forever_enchant_slots, prep_uptime,
)
from forever_uses import USE_GROUPS, usage_counts, weapon_snapshot
from mana_workbook import add_mana_sheets
from report_data import ability_id, actor_id, aura_ids, event_type, gear_slots
from tbc_colors import color_player_column
from tbc_data import (
    DRUMS, ENCHANT_ISSUES, ENCHANT_SLOTS, ENCHANTS, ENGINEERING_ACTIVE, ENGINEERING_GEAR, EXCLUDED_ITEMS,
    GEMS, GEM_COLORS, GEM_QUALITY, ITEMS, JC_NECKS, LEGACY, META_REQUIREMENTS, MOTHER, PREP, SCROLLS,
    SHADOW_BUFFS, SHADOW_ENCHANTS, SHADOW_ITEMS, SLOTS, SUBOPTIMAL_PREP, TINNITUS_IDS, is_mother, item_name,
)


CLA_TABS = ("Instructions", "trans", "gear issues", "gear listing", "buff consumables", "drums", "validate",
            "shadow resi (Mother)", "fightsBT", "shadow resistance config")
PREP_COLUMNS = (*PREP, "Scrolls", "Weapon Enhancement")
NO_ISSUES = "---------------------------------------------------------------"
ENCHANTING_RINGS = {2928, 2929, 2930, 2931}
DRUM_SPELLS = {spell: key for key, (ids, _) in DRUMS.items() for spell in ids}
ZONE_RULES = LEGACY["validation"]
ZONE_ALIASES = {value["name"].casefold(): key for key, value in ZONE_RULES.items()}
ZONE_ALIASES.update({key.casefold(): key for key in ZONE_RULES})
PREP_THRESHOLDS = (0.9, 0.8, 0.6, 0.4, 0.2, -1)
PREP_FILLS = ("6AA84F", "93C47D", "B6D7A8", "FFF2CC", "F4CCCC", "EA9999")
PREP_TEXT = ("34A853", "6AA84F", "93C47D", "F1C232", "EA9999", "E06666")
BUFFS_PER_DRUM = ((4, "6AA84F"), (3, "B7E1CD"), (2, "FFE599"), (0, "EA9999"))
ITEM_QUALITY_COLORS = {2: "D9EAD3", 3: "C9DAF8", 4: "D9D2E9"}
CONTROL_FILL = "CCCCCC"
UNAVAILABLE_FILL = "D9D9D9"
MISSING_GEAR_FILL = "F8AAAA"
GEM_SETTING_FILLS = {"ignore": UNAVAILABLE_FILL, "common": "FFFFFF", "uncommon": "E1EFDC",
                     "rare": "DDE6F7", "epic": "D9D2E9"}
GEAR_ISSUE_FILLS = (
    ("B9A3EE", ("[useless SR gear", "[useless engi gear")),
    (MISSING_GEAR_FILL, ("[no enchant]", "[empty gem socket", "[missing gear", "[no usable CombatantInfo")),
    ("F9CB9C", ("[meta gem inactive",)),
    (UNAVAILABLE_FILL, ("[meta gem status unavailable", "[gem quality unavailable")),
    ("FDF2CE", ("[",)),
)
REQUIRED_GEAR_SLOTS = SLOTS.keys() - {16, 17}


def gear_coverage_colors(sheet, row, first_col, snapshot, gear):
    recorded_empty = {
        item.get("slot", index) for index, item in enumerate(snapshot.get("gear") or [])
        if isinstance(item, dict) and item.get("id") == 0
    }
    for col, slot in enumerate(SLOTS, first_col):
        if not gear:
            paint(sheet.cell(row, col), UNAVAILABLE_FILL)
        elif slot in recorded_empty and slot in REQUIRED_GEAR_SLOTS:
            paint(sheet.cell(row, col), MISSING_GEAR_FILL)


def metadata(sheet, report, column, start=1):
    for row, label, value in ((start, "title", report.meta["title"]), (start + 1, "zone", report.zone),
                              (start + 2, "date", report.date)):
        paint(put(sheet, row, column, label), bold=True)
        put(sheet, row, column + 1, value)


def select_fight(report, fight_id, *, mother=False):
    pool = [fight for fight in report.bosses if not mother or is_mother(fight)]
    if fight_id is not None:
        fight = report.fights_by_id.get(fight_id)
        if not fight or (mother and not is_mother(fight)):
            raise ValueError(f"Fight {fight_id} is unavailable for {'Mother Shahraz' if mother else 'gear listing'}.")
        return fight
    usable = [fight for fight in pool if any(gear_slots(snapshot) for snapshot in report.snapshots.get(fight.id, {}).values())]
    kills = [fight for fight in usable if fight.kill] if mother else []
    if not pool:
        return None
    return (kills or usable or pool)[-1]


def gems_for(item):
    return [value if isinstance(value, dict) else {"id": value}
            for value in item.get("gems") or [] if value]


def gem_quality(gem):
    quality = gem.get("quality")
    if isinstance(quality, int):
        return quality
    if isinstance(quality, str) and quality.casefold() in GEM_QUALITY:
        return GEM_QUALITY[quality.casefold()]
    catalog = GEMS.get(gem.get("id"))
    return GEM_QUALITY.get(catalog[1]) if catalog else None


def enchant_id(item):
    value = item.get("permanentEnchant", item.get("permanentEnchantID"))
    return value.get("id", 0) if isinstance(value, dict) else value or 0


def offhand_needs_enchant(item):
    data = ITEMS.get(item["id"], ("", [], 0, ""))
    return bool(data[3]) or item.get("inventoryType") in {14, 22, "Shield", "WeaponOffHand"}


def shadow_for(item):
    if isinstance(item.get("shadowResistance"), (int, float)):
        base = item["shadowResistance"]
    else:
        stats = item.get("stats") or {}
        base = stats.get("shadowResistance", SHADOW_ITEMS.get(item["id"], 0)) if isinstance(stats, dict) else SHADOW_ITEMS.get(item["id"], 0)
    enchant = enchant_id(item)
    base += SHADOW_ENCHANTS.get(enchant, ENCHANTS.get(enchant, ("", 0))[1])
    return base + sum(GEMS.get(gem.get("id"), ("", "", "", 0))[3] for gem in gems_for(item))


def meta_status(gear):
    colors = Counter()
    metas = []
    unknown_color = False
    for item in gear.values():
        for gem in gems_for(item):
            id_ = gem.get("id")
            if not id_:
                continue
            catalog = GEMS.get(id_)
            color = catalog[2] if catalog else str(gem.get("color", "")).title()
            if color == "Meta" or id_ in META_REQUIREMENTS:
                metas.append((item, gem))
            elif color in GEM_COLORS:
                colors.update(GEM_COLORS[color])
            else:
                unknown_color = True
    for item, gem in metas:
        active = gem.get("active", gem.get("isActive"))
        condition = META_REQUIREMENTS.get(gem["id"])
        if active is None and condition and not unknown_color:
            kind, req = condition
            active = (all(colors[color] >= n for color, n in zip(("Red", "Yellow", "Blue"), req))
                      if kind == "Min" else colors[req[0]] > colors[req[1]])
        yield item, active


def gear_issues(sheet, report, config, exclude):
    paint(put(sheet, 3, 6, "zone"), bold=True)
    put(sheet, 3, 7, report.zone)
    settings = (
        ("Minimum gem quality", config["minimum_gem_quality"]),
        ("Exclude Mother Shahraz", "yes" if config["exclude_mother_from_gear_audit"] else "no"),
        ("List issue-free players", "yes" if config["show_players_without_issues"] else "no"),
    )
    for row, entry in zip((1, 3, 4), settings):
        write_row(sheet, row, entry)
    paint(sheet["B1"], GEM_SETTING_FILLS.get(config["minimum_gem_quality"]))
    write_row(sheet, 5, ("Excluded gear ID", "Item"))
    for row, entry in enumerate(exclude.items(), 6):
        write_row(sheet, row, entry)
        sheet.cell(row, 1).number_format = "0"
    filter_row = len(exclude) + 7
    write_row(sheet, filter_row, ("Player filters",))
    for row, entry in enumerate((
        ("Include players", ", ".join(config["include_players"]) or "All players"),
        ("Exclude players", ", ".join(config["exclude_players"]) or "None"),
        ("Mother player exemptions", ", ".join(config["mother_exempt_players"]) or "None"),
    ), filter_row + 1):
        write_row(sheet, row, entry)
    jump(sheet, "E3", f"A{filter_row}", "Player filters ↓")
    write_row(sheet, 5, ("Player", "Item [Issue]"), 5)
    levels = GEM_QUALITY[config["minimum_gem_quality"]]
    mother_exempt = {name.casefold() for name in config["mother_exempt_players"]}
    engineering_casts = defaultdict(set)
    engineering_used = set().union(*ENGINEERING_ACTIVE.values())
    for kind, side in (("casts", "source"), ("buffs", "target")):
        event_types = {"cast"} if kind == "casts" else {"applybuff", "refreshbuff"}
        for event in report.events(kind):
            if ability_id(event) in engineering_used and event_type(event) in event_types:
                fight = report.fight_for(event)
                if fight:
                    engineering_casts[fight.id, actor_id(event, side)].add(ability_id(event))
    issues = defaultdict(dict)
    checked = Counter()
    eligible = Counter()
    profile = getattr(report, "profile", TBC)
    tbc_audit = is_tbc(profile)
    # Forever has its own enchant coverage; TBC enchant ids and "correct enchant"
    # labels do not apply, so only genuinely missing enchants are reported.
    audit_slots = ENCHANT_SLOTS if tbc_audit else forever_enchant_slots(report) if is_forever(profile) else set()
    audit_issues = ENCHANT_ISSUES if tbc_audit else {}
    fights = report.bosses or report.fights
    for fight in fights:
        mother = is_mother(fight)
        if mother and config["exclude_mother_from_gear_audit"]:
            continue
        for who in report.players:
            if mother and ({report.actor(who).casefold(), report.actors[who]["name"].casefold()} & mother_exempt):
                continue
            if report.participation(who, fight):
                eligible[who] += 1
            snapshot = report.snapshots.get(fight.id, {}).get(who, {})
            gear = gear_slots(snapshot)
            if not gear:
                continue
            checked[who] += 1
            issue = issues[who]
            ring_enchanter = any(enchant_id(gear.get(slot, {})) in ENCHANTING_RINGS for slot in (10, 11))
            if tbc_audit:
                for item, status in meta_status(gear):
                    if status is not True and item["id"] not in exclude:
                        problem = "meta gem inactive" if status is False else "meta gem status unavailable"
                        issue[f"{item_name(item, report.gear_names)} [{problem} on {fight.name}]"] = None
            for slot, item in gear.items():
                id_ = item["id"]
                name = item_name(item, report.gear_names)
                is_sr = bool(SHADOW_ITEMS.get(id_) or "of shadow protection" in name.casefold())
                if tbc_audit and not mother and is_sr and fight.encounter:
                    if not (report.classes[who] == "Warlock" and fight.name.casefold() == "illidan stormrage"):
                        issue[f"{name} [useless SR gear on {fight.name}]"] = None
                if tbc_audit and fight.encounter and not mother and id_ in ENGINEERING_GEAR and not (
                        ENGINEERING_ACTIVE[id_] & engineering_casts[fight.id, who]):
                    issue[f"{name} [useless engi gear on {fight.name}]"] = None
                if id_ in exclude:
                    continue
                if tbc_audit and id_ in LEGACY["legacy_useless_items"]:
                    issue[f"{name} [legacy gear exclusion rule]"] = None
                enchant = enchant_id(item)
                expects = slot in audit_slots or (tbc_audit and slot == 16 and offhand_needs_enchant(item)) or (
                    tbc_audit and slot in {10, 11} and ring_enchanter)
                if expects and not enchant and not item.get("permanentEnchantName"):
                    issue[f"{name} [no enchant]"] = None
                label = audit_issues.get((enchant, slot)) or audit_issues.get((enchant, None))
                if label and not (mother and shadow_for(item)):
                    issue[f"{name} [{label}]"] = None
                if not tbc_audit or levels == GEM_QUALITY["ignore"]:
                    continue
                gems = gems_for(item)
                sockets = item.get("socketCount")
                if not isinstance(sockets, int):
                    sockets = len(ITEMS.get(id_, ("", []))[1])
                filled = [gem for gem in gems if gem.get("id")]
                if len(filled) < sockets:
                    issue[f"{name} [empty gem socket ×{sockets - len(filled)}]"] = None
                for gem in filled:
                    quality = gem_quality(gem)
                    gem_name = gem.get("name") or GEMS.get(gem["id"], (f"Gem {gem['id']}",))[0]
                    if quality is None:
                        issue[f"{name} [gem quality unavailable: {gem_name}]"] = None
                    elif quality < levels:
                        issue[f"{name} [gem below {config['minimum_gem_quality']}: {gem_name}]"] = None
    row = 6
    for who in report.players:
        flags = list(issues[who])
        if not checked[who]:
            status = "[no usable CombatantInfo gear]" if eligible[who] else "No eligible fights"
            flags.append(status)
        elif checked[who] < eligible[who]:
            flags.append(f"[missing gear on {eligible[who] - checked[who]} eligible fight(s)]")
        if flags or config["show_players_without_issues"]:
            write_row(sheet, row, (report.actor(who), *(flags or [NO_ISSUES])), 5)
            for col, flag in enumerate(flags, 6):
                for fill, markers in GEAR_ISSUE_FILLS:
                    if any(marker in flag for marker in markers):
                        paint(sheet.cell(row, col), fill)
                        break
            if not flags:
                sheet.cell(row, 6).alignment = Alignment(shrink_to_fit=True)
            row += 1
    for col in range(7, sheet.max_column + 1):
        put(sheet, 5, col, "Item [Issue]")
    end = get_column_letter(sheet.max_column)
    widths = {1: 23, 2: 29, 3: 2.5, 4: 2.5, 5: 20, **dict.fromkeys(range(6, sheet.max_column + 1), 33)}
    if sheet.max_column < 9:
        widths.update({col: 33 for col in range(sheet.max_column + 1, 10)})
    cla_layout(sheet, widths, "F6", headers=("A5:B5", f"E5:{end}5", f"A{filter_row}:B{filter_row}"),
               center=((f"A6:A{5 + len(exclude)}",) if exclude else ()) + ("B1:B4",), right=("F3:F3",),
               merges=("G3:I3",))
    report_header(sheet, report, end_column=5)


def listing(sheet, report, fight):
    metadata(sheet, report, 3)
    put(sheet, 3, 2, fight.caption if fight else "No boss fight recorded")
    write_row(sheet, 4, tuple(SLOTS.values()), 3)
    if fight:
        put(sheet, 2, 6, "Fight ID")
        paint(put(sheet, 2, 7, fight.id), CONTROL_FILL)
        paint(put(sheet, 2, 8, "Required slot empty"), MISSING_GEAR_FILL)
        paint(put(sheet, 2, 9, "Gear snapshot unavailable"), UNAVAILABLE_FILL)
        for row, who in enumerate((who for who in report.players if report.participation(who, fight)), 5):
            snapshot = report.snapshots.get(fight.id, {}).get(who, {})
            gear = gear_slots(snapshot)
            write_row(sheet, row, (report.actor(who), *(item_name(gear[slot], report.gear_names)
                                                       if slot in gear else None for slot in SLOTS)), 2)
            if not gear:
                put(sheet, row, 3, "CombatantInfo gear unavailable")
            gear_coverage_colors(sheet, row, 3, snapshot, gear)
    widths = {1: 3.5, 2: 27, **dict.fromkeys(range(3, 20), 29)}
    cla_layout(sheet, widths, "C5", headers=("B3:B4", "C4:S4"), right=("C1:C3", "F2:F2"),
               center=("G2:I2", f"C5:S{max(5, sheet.max_row)}"), merges=("B3:B4", "D1:H1"))


def enchant_effects(sheet, report, fight):
    """Identify observed Forever enchant effects; never infer a best-in-slot verdict."""
    write_row(sheet, 1, ("WoW Forever enchant effects", report.url))
    write_row(sheet, 2, ("Gear snapshot", fight.caption if fight else "No boss gear snapshot"))
    write_row(sheet, 3, ("Scope", "Effect labels from Forever Warcraft DB; presence is audited, not spec optimality. "
                          "Unknown IDs require review. No ranged scope required for wands/idols."))
    write_row(sheet, 5, ("Player", "Slot", "Item", "Item ID", "Enchant ID", "Observed effect",
                         "Effect reference", "Status"))
    row = 6
    if fight:
        for who in report.players:
            if not report.participation(who, fight):
                continue
            snapshot = report.snapshots.get(fight.id, {}).get(who, {})
            for slot, item in sorted(gear_slots(snapshot).items()):
                enchant = enchant_id(item)
                if slot not in forever_enchant_slots(report) and not enchant:
                    continue
                effect = FOREVER_ENCHANT_EFFECTS.get(enchant)
                status = ("No enchant" if not enchant else "Unknown enchant ID" if not effect
                          else "Observed" if slot in forever_enchant_slots(report) else "Optional slot")
                url = f"https://forever.warcraftdb.com/data/enchantment/{enchant}" if enchant else None
                write_row(sheet, row, (report.actor(who), SLOTS.get(slot, f"Slot {slot}"),
                                       item_name(item, report.gear_names), item["id"],
                                       enchant or None, effect, url, status))
                if url:
                    sheet.cell(row, 7).hyperlink = url
                if status != "Observed":
                    paint(sheet.cell(row, 8), MISSING_GEAR_FILL if status == "No enchant" else UNAVAILABLE_FILL)
                row += 1
    readability(sheet, "A6", (5,), width_limits={1: (20, 26), 2: (18, 26), 3: (24, 45),
                4: (12, 15), 5: (12, 15), 6: (25, 43), 7: (52, 65), 8: (18, 23)})
    sheet.auto_filter.ref = f"A5:H{max(5, row - 1)}"


def prepare_consumables_forever(sheet, report):
    """Consumable coverage for WoW Forever, which stacks by category rather than
    battle/guardian elixir slots. Categories and IDs come from forever_data."""
    metadata(sheet, report, 2)
    put(sheet, 2, 5, "Boss pulls only. Item counts are observed uses, not grades. "
                     "A blank weapon effect means not recorded, not unenchanted.")
    columns = FOREVER_PREP_COLUMNS
    potion_col = 4 + len(columns)
    extra_groups = tuple(group for group in USE_GROUPS if group != "Potions")
    write_row(sheet, 5, ("Player", "Core prep (Flask/Elixir/Food)", *columns, "Potions per boss pull",
                         *(f"{group} per boss pull" for group in extra_groups), "Weapon effects observed"), 2)
    _, boss_uses = usage_counts(report)
    records = defaultdict(list)
    detail = []
    for fight in report.bosses:
        if not fight.duration:
            continue
        for who in report.players:
            if not report.participation(who, fight):
                continue
            snapshot = report.snapshots.get(fight.id, {}).get(who, {})
            coverage = isinstance(snapshot.get("auras"), list)
            data = prep_uptime(report, who, [(fight.start, fight.end)])
            core = [data[name] for name in FOREVER_CORE_COLUMNS if data[name] is not None]
            counts = {group: sum(boss_uses[who, fight.id, spell] for spell in ids)
                      for group, ids in USE_GROUPS.items()}
            weapon = weapon_snapshot(snapshot)
            records[who].append((fight.duration, data, core, counts, weapon))
            detail.append(((report.actor(who), fight.caption, mean(core) if core else None,
                            *(data[name] for name in columns), counts["Potions"],
                            "Pull auras" if coverage else "Event coverage only", fight.id,
                            *(counts[group] for group in extra_groups), weapon), coverage))
    for row, who in enumerate(report.players, 6):
        def weighted(pick):
            valid = [(length, value) for length, data, core, counts, _ in records[who]
                     if (value := pick(data, core, counts)) is not None]
            return sum(length * value for length, value in valid) / sum(length for length, _ in valid) if valid else None

        put(sheet, row, 2, report.actor(who))
        put(sheet, row, 3, weighted(lambda d, core, used: mean(core) if core else None), PERCENT)
        for col, name in enumerate(columns, 4):
            put(sheet, row, col, weighted(lambda d, core, used, name=name: d[name]), PERCENT)
        for col, group in enumerate(USE_GROUPS, potion_col):
            counts = [entry[3][group] for entry in records[who]]
            put(sheet, row, col, mean(counts) if counts else None, "0.00")
        weapons = sorted({entry[4] for entry in records[who] if entry[4]})
        put(sheet, row, potion_col + len(USE_GROUPS), " | ".join(weapons) or None)
    header = len(report.players) + 8
    write_row(sheet, header, ("Player", "Boss pull", "Core prep", *columns, "Potions", "Coverage", "Fight ID",
                              *extra_groups, "Weapon effects at pull"), 2)
    for row, (entry, coverage) in enumerate(detail, header + 1):
        write_row(sheet, row, entry, 2)
        sheet.cell(row, 3).alignment = Alignment(shrink_to_fit=True)
        for col in range(4, potion_col + 1):
            if col != potion_col:
                sheet.cell(row, col).number_format = PERCENT
        if not coverage:
            paint(sheet.cell(row, potion_col + 2), UNAVAILABLE_FILL)
    last = 5 + len(report.players)
    if report.players:
        numeric_bands(sheet, f"C6:C{last}", tuple(zip(PREP_THRESHOLDS, PREP_FILLS)), operator=">")
    put(sheet, 3, 10, "Column fill = consumable type; core prep color/text = measured uptime. "
                      "See Mana potions for tier evidence; potion counts are not graded.")
    jump(sheet, "E3", f"B{header}", "Per-fight consumable detail ↓")
    jump(sheet, f"E{header - 1}", "B5", "Back to summary ↑")
    summary_end = potion_col + len(USE_GROUPS)
    detail_end = summary_end + 3
    summary_letter, detail_letter = map(get_column_letter, (summary_end, detail_end))
    summary_center, detail_center = map(get_column_letter, (summary_end - 1, detail_end - 1))
    widths = {1: 2.5, 2: 22, 3: 28, **dict.fromkeys(range(4, potion_col - 1), 13),
              **dict.fromkeys(range(potion_col - 1, detail_end), 20), detail_end: 40}
    widths[summary_end] = 28
    centered = ("G1:G1",)
    if report.players:
        centered += (f"D6:{summary_center}{last}",)
    if detail:
        centered += (f"D{header + 1}:{detail_center}{sheet.max_row}",)
    cla_layout(sheet, widths, "C6", headers=(f"B5:{summary_letter}5", f"B{header}:{detail_letter}{header}"),
               center=centered, right=("B1:B3", "F1:F3"), merges=("G1:H1", "E2:I2", f"J3:{summary_letter}3"))
    # Header and value fills encode TYPE, not quality. Grade only the measured
    # Flask/Elixir/Well Fed categories; unknown coverage stays gray, not red.
    for summary_col, category in enumerate(columns, 4):
        paint(sheet.cell(5, summary_col), PREP_COLORS[category], bold=True)
    paint(sheet.cell(5, potion_col), PREP_COLORS["Potion"], bold=True)
    paint(sheet.cell(5, 3), PREP_COLORS["Core"], bold=True)
    for col, category in enumerate(columns, 5):
        paint(sheet.cell(header, col), PREP_COLORS[category], bold=True)
    paint(sheet.cell(header, 4), PREP_COLORS["Core"], bold=True)
    paint(sheet.cell(header, potion_col + 1), PREP_COLORS["Potion"], bold=True)
    for row in range(6, last + 1):
        if sheet.cell(row, 3).value is None:
            paint(sheet.cell(row, 3), UNAVAILABLE_FILL)
        for col, category in enumerate(columns, 4):
            cell = sheet.cell(row, col)
            paint(cell, PREP_COLORS[category] if cell.value is not None else UNAVAILABLE_FILL)
        paint(sheet.cell(row, potion_col), PREP_COLORS["Potion"])
    for row in range(header + 1, sheet.max_row + 1):
        if sheet.cell(row, 4).value is None:
            paint(sheet.cell(row, 4), UNAVAILABLE_FILL)
        for col, category in enumerate(columns, 5):
            cell = sheet.cell(row, col)
            paint(cell, PREP_COLORS[category] if cell.value is not None else UNAVAILABLE_FILL)
        paint(sheet.cell(row, potion_col + 1), PREP_COLORS["Potion"])
    use_colors = (PREP_COLORS["Potion"], PREP_COLORS["Potion"], PREP_COLORS["Healthstone"],
                  PREP_COLORS["Rune"], PREP_COLORS["Weapon enhancement"], PREP_COLORS["Recovery"],
                  PREP_COLORS["Anti-venom"], PREP_COLORS["Weapon enhancement"])
    for row in (5, *range(6, last + 1)):
        for col, color in enumerate(use_colors, potion_col):
            cell = sheet.cell(row, col)
            paint(cell, color if cell.value is not None else UNAVAILABLE_FILL)
    for row in (header, *range(header + 1, sheet.max_row + 1)):
        for col, color in enumerate(use_colors[1:], potion_col + 4):
            cell = sheet.cell(row, col)
            paint(cell, color if cell.value is not None else UNAVAILABLE_FILL)
    if report.players:
        for col in ("D", "E", "G"):
            numeric_bands(sheet, f"{col}6:{col}{last}", tuple(zip(PREP_THRESHOLDS, CORE_GRADE_TEXT)),
                          operator=">", use_font=True)
    if detail:
        for col in ("E", "F", "H"):
            numeric_bands(sheet, f"{col}{header + 1}:{col}{sheet.max_row}",
                          tuple(zip(PREP_THRESHOLDS, CORE_GRADE_TEXT)), operator=">", use_font=True)


def prepare_consumables(sheet, report):
    metadata(sheet, report, 2)
    put(sheet, 2, 5, "Boss attempts. Blank values indicate missing pull coverage.")
    write_row(sheet, 5, ("Player", "Total average (excl. Scrolls)", "Elixir or Flask", *PREP,
                        "Scrolls (* if lower than lvl 5)", "Weapon Enhancement", "JC necks used on boss fights",
                        "Suboptimal consumables"), 2)
    records = defaultdict(list)
    flagged_columns = defaultdict(set)
    detail = []
    cast_by_fight = defaultdict(set)
    jc_ids = set(JC_NECKS.values())
    for stream, side, types in (("casts", "source", {"cast"}), ("buffs", "source", {"applybuff", "refreshbuff"})):
        for event in report.events(stream):
            if ability_id(event) in jc_ids and event_type(event) in types:
                fight = report.fight_for(event)
                if fight:
                    cast_by_fight[fight.id, actor_id(event, side)].add(ability_id(event))
    for fight in report.bosses:
        if not fight.duration:
            continue
        for who in report.players:
            if not report.participation(who, fight):
                continue
            snapshot = report.snapshots.get(fight.id, {}).get(who, {})
            windows = [(fight.start, fight.end)]
            coverage = isinstance(snapshot.get("auras"), list)
            data = {}
            for label, ids in (*PREP.items(), ("Scrolls", set(SCROLLS))):
                data[label] = report.uptime(who, ids, windows=windows)
            data["Elixir or Flask"] = min(1, data["Flask"] + mean((data["Battle Elixir"], data["Guardian Elixir"])))
            gear = gear_slots(snapshot)
            weapons = [gear[slot] for slot in (15, 16, 17) if slot in gear and
                       ITEMS.get(gear[slot]["id"], ("", [], 0, ""))[3] != "Shield"]
            data["Weapon Enhancement"] = (int(any(item.get("temporaryEnchant") or item.get("temporaryEnchantName")
                                               for item in weapons)) if weapons else None)
            offspec_ids = {spell for spell in SUBOPTIMAL_PREP if report.uptime(who, {spell}, windows=windows)}
            offspec = {report.spell(spell) for spell in offspec_ids}
            marked = {col for col, ids in enumerate(PREP.values(), 5) if offspec_ids & ids}
            flagged_columns[who].update(marked)
            scrolls = {label for id_, label in SCROLLS.items() if report.uptime(who, {id_}, windows=windows)}
            neck = JC_NECKS.get(gear.get(1, {}).get("id"))
            activated = bool(neck and neck in cast_by_fight[fight.id, who])
            if not coverage:
                data = {label: value if value or label == "Weapon Enhancement" else None for label, value in data.items()}
            records[who].append((fight.duration, data, scrolls, neck, activated, offspec))
            entry = (report.actor(who), fight.caption, data["Elixir or Flask"],
                     *(data[column] for column in PREP_COLUMNS), "yes" if activated else "no" if neck else None,
                     ", ".join(sorted(offspec)) or None, "Pull auras" if coverage else "Event coverage only", fight.id)
            detail.append((entry, marked, coverage))
    for row, who in enumerate(report.players, 6):
        def weighted(label):
            valid = [(length, data[label]) for length, data, *_ in records[who] if data[label] is not None]
            return sum(length * value for length, value in valid) / sum(length for length, _ in valid) if valid else None

        totals = [weighted(name) for name in ("Elixir or Flask", *PREP_COLUMNS)]
        grade = [totals[index] for index in (0, 4) if totals[index] is not None]
        if totals[6]:
            grade.append(totals[6])
        necks = sum(bool(neck) for _, _, _, neck, _, _ in records[who])
        active = sum(activated for _, _, _, _, activated, _ in records[who])
        scrolls = sorted({scroll for _, _, used, *_ in records[who] for scroll in used})
        suboptimal = sorted({name for *_, labels in records[who] for name in labels})
        put(sheet, row, 2, report.actor(who))
        for col, value in enumerate((mean(grade) if grade else None, *totals), 3):
            cell = put(sheet, row, col, value, PERCENT)
            if col in flagged_columns[who]:
                paint(cell, CONTROL_FILL, italic=True)
        if scrolls:
            put(sheet, row, 9, f"{totals[5]:.0%} ({', '.join(scrolls)})")
        put(sheet, row, 11, f"{active} — inactive on {necks - active} fight(s)" if necks > active else active)
        put(sheet, row, 12, ", ".join(suboptimal) or None)
    header = len(report.players) + 8
    write_row(sheet, header, ("Player", "Boss pull", "Elixir or Flask", *PREP_COLUMNS,
                             "JC neck activated", "Suboptimal consumables", "Coverage", "Fight ID"), 2)
    for row, (entry, marked, coverage) in enumerate(detail, header + 1):
        write_row(sheet, row, entry, 2)
        sheet.cell(row, 3).alignment = Alignment(shrink_to_fit=True)
        for col in range(4, 11):
            sheet.cell(row, col).number_format = PERCENT
        for col in marked:
            paint(sheet.cell(row, col), CONTROL_FILL, italic=True)
        if not coverage:
            paint(sheet.cell(row, 13), UNAVAILABLE_FILL)
    if report.players:
        last = 5 + len(report.players)
        numeric_bands(sheet, f"C6:C{last}", tuple(zip(PREP_THRESHOLDS, PREP_FILLS)), operator=">")
        for col in ("D", "H", "J"):
            numeric_bands(sheet, f"{col}6:{col}{last}", tuple(zip(PREP_THRESHOLDS, PREP_TEXT)),
                          operator=">", use_font=True)
        scroll_percent = 'IFERROR(IF(ISNUMBER(I6),I6,VALUE(LEFT(I6,FIND("%",I6)-1))/100),-1)'
        for operator, limit, color in (
            (">=", 1, "34A853"), (">", 0.8, "6AA84F"), (">", 0.6, "8ABA75"),
            (">", 0.4, "F1C232"), (">", 0.2, "EA9999"), (">=", 0, "E06666"),
        ):
            condition = f"{scroll_percent}{operator}{limit}"
            color_rule(sheet, f"I6:I{last}", f'AND({condition},ISNUMBER(SEARCH("~*",I6)))', "CCCCCC", color)
            color_rule(sheet, f"I6:I{last}", condition, font=color)
    jump(sheet, "E3", f"B{header}", "Per-fight consumable detail ↓")
    jump(sheet, f"E{header - 1}", "B5", "Back to summary ↑")
    widths = {1: 2.5, 2: 20, 3: 25, 4: 17, 5: 13, 6: 13, 7: 12, 8: 16, 9: 22, 10: 20,
              11: 28, 12: 37, 13: 19, 14: 11}
    last = max(header + 1, sheet.max_row)
    cla_layout(sheet, widths, "E6", headers=("B5:L5", f"B{header}:N{header}"),
               center=(f"C6:K{max(6, header - 3)}", f"D{header + 1}:K{last}", f"N{header + 1}:N{last}"),
               right=("B1:B3",), merges=("E2:J2", "E3:J3", f"E{header - 1}:J{header - 1}"))


def drums(sheet, report):
    metadata(sheet, report, 5)
    write_row(sheet, 6, ("Player", "# of battle drums", "# of war drums", "# of restoration drums",
                         "# of drums on Tinnitus", "# of drums total", "Buffs per drum (⌀)", "Weighted score"), 2)
    casts = defaultdict(list)
    relevant = {"applybuff", "refreshbuff"}
    for event in report.events("casts"):
        key = DRUM_SPELLS.get(ability_id(event))
        source = actor_id(event, "source")
        if key and source in report.player_set and event_type(event) == "cast":
            casts[source, key].append(event["timestamp"])
    for pair, timestamps in casts.items():
        unique = []
        for ts in sorted(timestamps):
            if not unique or ts - unique[-1] > 150:
                unique.append(ts)
        casts[pair] = unique
    groups = defaultdict(set)
    for event in report.events("buffs"):
        source, target = actor_id(event, "source"), actor_id(event, "target")
        key = DRUM_SPELLS.get(ability_id(event))
        if not key or source not in report.player_set or not target or event_type(event) not in relevant:
            continue
        ts = event["timestamp"]
        candidates = casts[source, key]
        index = bisect_right(candidates, ts + 150) - 1
        if index < 0 or ts - candidates[index] > 1800:
            candidates.insert(index + 1, ts)
            index += 1
        groups[source, key, candidates[index]].add(target)
    counts, recipients, locked = Counter(), Counter(), Counter()
    detail = []
    for (source, key), timestamps in casts.items():
        for ts in timestamps:
            targets = groups[source, key, ts]
            on_tinnitus = report.aura_present(source, TINNITUS_IDS, ts - 1)
            locked[source] += on_tinnitus
            counts[source, key] += 1
            recipients[source, key] += len(targets)
            if fight := report.fight_for({"timestamp": ts}):
                fight_name = fight.name
            else:
                fight_name = "Between fights"
            detail.append((ts, fight_name, report.actor(source), key.title(), len(targets),
                           ", ".join(sorted(report.actor(who) for who in targets)), "yes" if on_tinnitus else "no"))
    for row, who in enumerate(report.players, 7):
        total = sum(counts[who, name] for name in DRUMS)
        score = sum(recipients[who, name] for name in DRUMS)
        summary = [f"{counts[who, name]} (⌀ {recipients[who, name] / counts[who, name]:.1f})"
                   if counts[who, name] else 0 for name in ("battle", "war", "restoration")]
        write_row(sheet, row, (report.actor(who), *summary, locked[who], total, round(score / total, 2) if total else None,
                               score), 2)
        for col, name in enumerate(("battle", "war", "restoration"), 3):
            if counts[who, name] and recipients[who, name] < 3 * counts[who, name]:
                paint(sheet.cell(row, col), CONTROL_FILL)
        for cell in sheet[row][2:9]:
            if cell.value == 0:
                cell.number_format = '#,##0;-#,##0;;@'
    header = len(report.players) + 9
    write_row(sheet, header, ("Caster", "Fight", "Report time", "Drum", "On Tinnitus", "Recipients", "Buffed players"), 2)
    for row, (ts, fight_name, caster, drum, recipients_count, names, on_tinnitus) in enumerate(sorted(detail), header + 1):
        write_row(sheet, row, (caster, fight_name, timedelta(milliseconds=ts), drum, on_tinnitus, recipients_count, names), 2)
    if report.players:
        last = 6 + len(report.players)
        color_rule(sheet, f"F7:F{last}", "F7>0", "EA9999")
        numeric_bands(sheet, f"H7:H{last}", BUFFS_PER_DRUM)
        for col, bands in (
            ("G", ((1.25, "B7E1CD"), (0.75, "FFE599"), (0, "EA9999"))),
            ("I", ((1.25, "93C47D"), (1, "B6D7A8"), (0.75, "FFF2CC"), (0, "F4CCCC"))),
        ):
            average = f'AVERAGEIF(${col}$7:${col}${last},">0")'
            for limit, color in bands:
                condition = f"IFERROR({col}7>{limit}*{average},FALSE)"
                color_rule(sheet, f"{col}7:{col}{last}", condition, color)
    if detail:
        numeric_bands(sheet, f"G{header + 1}:G{sheet.max_row}", BUFFS_PER_DRUM)
        color_rule(sheet, f"F{header + 1}:F{sheet.max_row}", f'F{header + 1}="yes"', "EA9999")
    jump(sheet, "B3", f"B{header}", "Drum rotation detail ↓")
    jump(sheet, f"B{header - 1}", "B6", "Back to summary ↑")
    widths = {1: 3.5, 2: 26, 3: 22, 4: 19, 5: 21, 6: 21, 7: 17, 8: 19, 9: 19}
    last = max(header + 1, sheet.max_row)
    cla_layout(sheet, widths, "A7", headers=("B6:I6", f"B{header}:I{header}"),
               center=(f"C7:I{max(7, header - 3)}", f"D{header + 1}:G{last}"), right=("E1:E3",),
               merges=("F1:I1", *(f"H{row}:I{row}" for row in range(header, sheet.max_row + 1))))


def zone_key(fight, profile=TBC):
    # TBC zone rules only apply to TBC reports. WoW Forever reuses zone names
    # ("Hyjal Summit") and even ids, so name matching would misfire.
    if not is_tbc(profile):
        return None
    for short, rule in ZONE_RULES.items():
        if fight.zone_id == rule["game_zone"] or fight.encounter in rule["bosses"]:
            return short
    return ZONE_ALIASES.get(fight.zone_name.casefold())


def raid_zones(report):
    profile = getattr(report, "profile", TBC)
    zones = {fight.id: zone_key(fight, profile) for fight in report.fights}
    next_zone = None
    following = {}
    for fight in reversed(report.fights):
        following[fight.id] = next_zone
        next_zone = zones[fight.id] or next_zone
    previous = None
    principal = ZONE_ALIASES.get(report.zone.casefold()) if is_tbc(profile) else None
    for fight in report.fights:
        if zones[fight.id]:
            previous = zones[fight.id]
        elif not fight.zone_name:
            upcoming = following[fight.id]
            if previous is None or upcoming is None or previous == upcoming:
                zones[fight.id] = previous or upcoming or principal
    return zones


def validation(sheet, report, config):
    metadata(sheet, report, 8)
    profile = getattr(report, "profile", TBC)
    put(sheet, 1, 3, "Game profile")
    paint(put(sheet, 1, 4, "TBC Classic" if is_tbc(profile) else
              "WoW Forever" if is_forever(profile) else "Other game version — log-derived metrics only"), CONTROL_FILL)
    put(sheet, 2, 3, "Zones logged")
    zones_present = list(dict.fromkeys(fight.zone_name or report.zone for fight in report.fights))
    paint(put(sheet, 2, 4, ", ".join(zones_present) or report.zone), CONTROL_FILL)
    write_row(sheet, 5, ("IDs", "Zone", "Boss", "Pulls", "Kills", "Longest pull (s)", "Status"))
    paint(put(sheet, 5, 8, "Bosses and trash requirements met?" if is_tbc(profile) else "All bosses killed?"),
          bold=True)
    paint(put(sheet, 8, 8, "Total characters used"), bold=True)
    put(sheet, 8, 10, len(report.players))

    # Boss results come from the log itself, so this table is correct for any
    # game version. TBC zone rules are only appended for TBC reports.
    bosses = {}
    for fight in report.bosses:
        entry = bosses.setdefault(fight.encounter % 50000, {
            "name": fight.name, "zone": fight.zone_name or report.zone,
            "ids": set(), "pulls": 0, "kills": 0, "longest": 0.0})
        entry["ids"].add(fight.encounter)
        entry["pulls"] += 1
        entry["kills"] += 1 if fight.kill else 0
        entry["longest"] = max(entry["longest"], fight.duration)

    row = 6
    for entry in bosses.values():
        write_row(sheet, row, (", ".join(map(str, sorted(entry["ids"]))), entry["zone"], entry["name"],
                               entry["pulls"], entry["kills"], round(entry["longest"] / 1000),
                               "killed" if entry["kills"] else "not killed"))
        row += 1
    if not bosses:
        write_row(sheet, row, (None, report.zone, "No boss pulls recorded", 0, 0, 0, "n/a"))
        row += 1
    killed = sum(1 for entry in bosses.values() if entry["kills"])
    put(sheet, 5, 10, "yes" if bosses and killed == len(bosses) else "no")
    put(sheet, 3, 3, "Boss score")
    paint(put(sheet, 3, 4, f"{killed}/{len(bosses)} killed"), CONTROL_FILL)
    results = [bool(bosses) and killed == len(bosses)]

    if is_tbc(profile):
        zones = raid_zones(report)
        deaths = Counter()
        seen = set()
        for event in report.events("enemy_deaths"):
            if event_type(event) != "death":
                continue
            target, fight = actor_id(event, "target"), report.fight_for(event)
            game_id = report.actors.get(target, {}).get("gameID")
            if not game_id or not fight:
                continue
            instance = event.get("targetInstance", event.get("targetInstanceID"))
            key = (fight.id, target, instance or event["timestamp"])
            if key not in seen:
                deaths[zones[fight.id], game_id] += 1
                seen.add(key)
        selected = config["validation_zones"] or sorted({key for key in zones.values() if key})
        if selected:
            paint(put(sheet, row, 3, "TBC trash requirements"), bold=True)
            row += 1
            write_row(sheet, row, ("IDs", "Raid", "Requirement", "Required", "Killed", None, "Met?"))
            row += 1
        for short in selected:
            rule = ZONE_RULES[short]
            for ids, name, required in rule["trash"]:
                count = sum(deaths[short, id_] for id_ in ids)
                passed = count >= required
                results.append(passed)
                write_row(sheet, row, (", ".join(map(str, ids)), short, name, required, count, None,
                                       "yes" if passed else "no"))
                row += 1

    put(sheet, 5, 10, "yes" if all(results) else "no")
    last = max(6, row - 1)
    for status, color in (("yes", "93C47D"), ("killed", "93C47D"), ("no", "EA9999"), ("not killed", "EA9999")):
        color_rule(sheet, f"G6:G{last}", f'G6="{status}"', color)
    color_rule(sheet, "J5:J5", 'J5="yes"', "93C47D")
    color_rule(sheet, "J5:J5", 'J5="no"', "EA9999")
    numeric_bands(sheet, "J8:J8", ((51, "EA9999"), (0, "93C47D")))
    widths = {1: 16, 2: 18, 3: 39, 4: 10, 5: 10, 6: 16, 7: 14, 8: 18, 9: 22, 10: 14}
    cla_layout(sheet, widths, "A6", headers=("A5:G5",),
               center=(f"A6:B{last}", f"D6:G{last}", "J5:J8"),
               right=("H1:H3", "H5:H8"), merges=("I1:J1", "H5:I5", "H8:I8"))


def shadow(sheet, report, fight, threshold):
    metadata(sheet, report, 6)
    put(sheet, 2, 2, "Select boss")
    paint(put(sheet, 2, 3, MOTHER), CONTROL_FILL)
    put(sheet, 3, 2, fight.caption if fight else "No Mother Shahraz fight recorded")
    write_row(sheet, 3, ("SR from gear + buffs", "SR from gear", "SR from buffs"), 3)
    write_row(sheet, 4, tuple(SLOTS.values()), 6)
    put(sheet, 1, 9, "Pull resistance target")
    put(sheet, 1, 10, threshold)
    if fight:
        put(sheet, 1, 2, "Fight ID")
        put(sheet, 1, 3, fight.id)
        paint(put(sheet, 1, 12, "Required slot empty"), MISSING_GEAR_FILL)
        paint(put(sheet, 1, 13, "Gear snapshot unavailable"), UNAVAILABLE_FILL)
        for row, who in enumerate((who for who in report.players if report.participation(who, fight)), 5):
            snapshot = report.snapshots.get(fight.id, {}).get(who, {})
            gear = gear_slots(snapshot)
            auras = aura_ids(snapshot) | report.auras_at(who, fight.start)
            bonuses = {slot: shadow_for(item) for slot, item in gear.items()}
            from_gear = sum(bonuses.values()) if gear else None
            from_buffs = sum(max((group.get(spell, 0) for spell in auras), default=0) for group in SHADOW_BUFFS)
            if not auras and not isinstance(snapshot.get("auras"), list):
                from_buffs = None
            total = from_gear + from_buffs if from_gear is not None and from_buffs is not None else None
            write_row(sheet, row, (report.actor(who), total, from_gear, from_buffs), 2)
            for col, slot in enumerate(SLOTS, 6):
                if bonuses.get(slot):
                    item = gear[slot]
                    cell = put(sheet, row, col, f"{item_name(item, report.gear_names)} (+{bonuses[slot]} SR)")
                    if item.get("shadowResistance", SHADOW_ITEMS.get(item["id"])):
                        paint(cell, ITEM_QUALITY_COLORS.get(item.get("quality")))
            if total is None:
                paint(put(sheet, row, 3, "Unavailable"), UNAVAILABLE_FILL)
            if from_gear is None:
                paint(sheet.cell(row, 4), UNAVAILABLE_FILL)
            if from_buffs is None:
                paint(sheet.cell(row, 5), UNAVAILABLE_FILL)
            gear_coverage_colors(sheet, row, 6, snapshot, gear)
        if sheet.max_row > 4:
            numeric_bands(sheet, f"C5:C{sheet.max_row}",
                          ((threshold, "93C47D"), (threshold - 50, "B7E1CD"), (threshold - 100, "FCE8B2"),
                           (threshold - 140, "F4CCCC"), (0, "EA9999")))
    widths = {1: 3.5, 2: 28, 3: 18, 4: 17, 5: 17, **dict.fromkeys(range(6, 23), 29)}
    cla_layout(sheet, widths, "F5", headers=("B3:E4", "F4:V4"),
               center=("C1:C2", "J1:J1", "L1:M1", f"C5:V{max(5, sheet.max_row)}"),
               right=("B1:B2", "F1:F3", "I1:I1"),
               merges=("B3:B4", "C3:C4", "D3:D4", "E3:E4", "G1:H1"))


def timeline(sheet, report, comparison, zone):
    same_team = (report.raw.get('merge') or {}).get('same_team', False)
    scoped = report.raw.get('zone_scope')
    speedrun = is_tbc(getattr(report, "profile", TBC)) and not (same_team or scoped)
    short = ZONE_ALIASES.get(zone.casefold())
    metadata(sheet, report, 8, 2)
    write_row(sheet, 2, ("Speedrun zone" if speedrun else "Timeline scope",
                         zone if speedrun else
                         f"{report.raw['merge']['scope']}; source order (not wall clock)" if report.raw.get("merge")
                         else f"Zone {scoped}" if scoped else "All logged zones"), 2)
    paint(sheet["C2"], CONTROL_FILL)
    write_row(sheet, 3, ("First log", report.url), 2)
    write_row(sheet, 4, ("Second log", comparison.url if comparison else "Pass --compare REPORT to add a second timeline."), 2)
    if comparison:
        metadata(sheet, comparison, 11, 2)
    headers = ("Name", "Idle", "Start time", "Duration", "End time", "Boss fight", "Fight ID")
    write_row(sheet, 6, headers, 2)
    write_row(sheet, 6, (*headers, "Duration difference (s)") if comparison else headers[:5], 10)
    comparisons = {}
    for current, col in ((report, 2), (comparison, 10)):
        if current is None:
            continue
        zones = raid_zones(current)
        if (not is_tbc(getattr(current, "profile", TBC)) or current.raw.get('zone_scope') is not None
                or (current.raw.get('merge') or {}).get('same_team')):
            fights = current.fights
        else:
            fights = [f for f in current.fights if zones[f.id] == short] if short else [
                f for f in current.fights if f.zone_name.casefold() == zone.casefold()]
            if not fights and (current.zone.casefold() == zone.casefold() or not any(f.zone_name for f in current.fights)):
                fights = current.fights if current.zone.casefold() == zone.casefold() else []
        if not fights:
            put(sheet, 7, col, f"No {zone} fights found")
            continue
        base = previous_end = fights[0].start
        counts = Counter()
        for row, fight in enumerate(fights, 7):
            key = fight.encounter % 50000 if fight.encounter else fight.name.casefold()
            counts[key] += 1
            ordinal = (key, counts[key])
            write_row(sheet, row, (fight.name, timedelta(milliseconds=max(fight.start - previous_end, 0)),
                                   timedelta(milliseconds=fight.start - base), timedelta(milliseconds=fight.duration),
                                   timedelta(milliseconds=fight.end - base), "kill" if fight.kill else
                                   "wipe" if fight.encounter else "trash", fight.id), col)
            previous_end = max(previous_end, fight.end)
            if col == 2:
                comparisons[ordinal] = fight.duration
            elif ordinal in comparisons:
                put(sheet, row, col + 7, round((fight.duration - comparisons[ordinal]) / 1000, 1))
        write_row(sheet, row + 2, ("Total elapsed", timedelta(milliseconds=previous_end - base)), col)
    widths = {1: 3.5, 2: 33, **dict.fromkeys(range(3, 9), 14), 9: 11, 10: 33,
              **dict.fromkeys(range(11, 17), 14), 17: 18}
    last_col = "Q" if comparison else "N"
    last_row = max(7, sheet.max_row)
    if comparison:
        for operator, fill in ((">=", "EA9999"), ("<", "B7E1CD")):
            color_rule(sheet, f"Q7:Q{last_row}", f"AND(ISNUMBER(Q7),Q7{operator}0)", fill)
    for address in ("B6:H6", f"J6:{last_col}6"):
        for cell in sheet[address][0]:
            paint(cell, "CCCCCC")
    cla_layout(sheet, widths, "A7", headers=("B6:H6", f"J6:{last_col}6"),
               center=(f"C7:H{last_row}", f"K7:{last_col}{last_row}"),
               right=("B2:B4", "H2:H4", "K2:K4"),
               merges=("C2:F2", "C3:F3", "C4:F4", "I2:J2", "I3:J3", "I4:J4",
                       *(("L2:N2", "L3:N3", "L4:N4") if comparison else ())))


def instructions(sheet, report):
    rows = (
        ("Combat Log Analytics", report.code), ("Warcraft Logs report", report.url), ("Report date (UTC)", report.date),
        ("Game profile", "TBC Classic" if is_tbc(getattr(report, "profile", TBC)) else
         "WoW Forever: category prep and enchant presence/effects, no spec-optimality or TBC mechanics." if is_forever(getattr(report, "profile", TBC)) else
         f"Unsupported gameVersion {report.game_version}: log-derived metrics only; no consumable or gear verdicts."),
        ("Refresh locally", "Run python main.py REPORT_ID --refresh to download the latest data."),
        ("Audit settings", "Edit audit_config.json or pass --config, then rerun the CLI."),
        ("Gear coverage", "Each audited boss needs a CombatantInfo gear snapshot. The gear listing uses the last observed boss snapshot by default."),
        ("Consumable coverage", "The summary weights measured uptime by fight length. The per-fight table shows pull aura coverage. Weapon enhancement uses the pull gear snapshot."),
        ("Shadow resistance", "Uses gear, enchant and gem IDs plus recorded pull auras. The strongest class resistance buff applies. TBC only."),
        ("Validation", "Boss pulls and kills are counted from the log for every game version. TBC trash requirements are only appended for TBC reports."),
        ("RPB scope", "All report pulls and observed casts. Activity from cast times is estimated. Absorb totals use attributed shield events. Rows that only describe TBC are omitted for other game versions."),
        ("Drum score", "Counts observed buff recipients across drum uses. Tinnitus is checked immediately before the use. TBC only."),
        ("Data source", report.source_api),
    )
    for row, entry in enumerate(rows, 1):
        write_row(sheet, row, entry)
    readability(sheet, "A2", (1,), width_limits={1: (22, 26), 2: (72, 93)})


def translations(sheet, exclude):
    write_row(sheet, 1, ("Suboptimal enchant", "Excluded gear", None, None, "Quality",
                         None, "Archetype", None, "Key", "English"))
    for row, (_, _, label) in enumerate(LEGACY["enchants"], 2):
        put(sheet, row, 1, label)
    for row, name in enumerate(exclude.values(), 2):
        put(sheet, row, 2, name)
    for row, label in enumerate(GEM_QUALITY, 2):
        put(sheet, row, 5, label)
    for row, label in enumerate(("Caster", "Healer", "Physical", "Tank"), 2):
        put(sheet, row, 7, label)
    for row, entry in enumerate((("title", "title"), ("zone", "zone"), ("date", "date"),
                                 ("noEnchant", "no enchant"), ("metaInactive", "meta gem inactive")), 2):
        write_row(sheet, row, entry, 9)
    readability(sheet, "A2", (1,))


def build_cla(report, config, comparison=None):
    workbook = Workbook()
    workbook.properties.description = f"{report.source_api} report {report.code}"
    workbook.remove(workbook.active)
    sheets = {name: workbook.create_sheet(name) for name in CLA_TABS}
    exclude = (EXCLUDED_ITEMS if is_tbc(getattr(report, "profile", TBC)) else {}) | {
        int(key): label for key, label in config["extra_excluded_items"].items()}
    instructions(sheets["Instructions"], report)
    translations(sheets["trans"], exclude)
    gear_issues(sheets["gear issues"], report, config, exclude)
    if info := report.raw.get("merge"):
        for team in "AB":
            candidate_ids = {f["id"] for f in info["fights"] if f["source"] == team}
            candidates = [f for f in report.bosses if f.id in candidate_ids]
            fight = next((f for f in reversed(candidates) if report.snapshots.get(f.id)), None)
            if team == "A":
                gear = sheets["gear listing"]
                gear.title = "gear listing A"
            else:
                gear = workbook.create_sheet("gear listing B", 4)
            listing(gear, report, fight)
            color_player_column(gear, 2, 5, gear.max_row,
                                {report.actor(who): report.classes[who] for who in report.players})
            if is_forever(report.profile):
                enchant_effects(workbook.create_sheet(f"enchant effects {team}", 5 if team == "A" else 6), report, fight)
    else:
        fight = select_fight(report, config["gear_fight_id"])
        listing(sheets["gear listing"], report, fight)
        if is_forever(getattr(report, "profile", TBC)):
            enchant_effects(workbook.create_sheet("enchant effects", 4), report, fight)
    if is_tbc(getattr(report, "profile", TBC)):
        prepare_consumables(sheets["buff consumables"], report)
        drums(sheets["drums"], report)
    elif is_forever(getattr(report, "profile", TBC)):
        prepare_consumables_forever(sheets["buff consumables"], report)
        metadata(sheets["drums"], report, 2)
        put(sheets["drums"], 2, 5, "Drums are a TBC Leatherworking item and do not exist in this game version. "
                                   "No drum rotation is scored for this report.")
    else:
        put(sheets["buff consumables"], 2, 2, "No consumable catalog for this game version; no prep score.")
        put(sheets["drums"], 2, 2, "No drum rule set for this game version; no drum score.")
    validation(sheets["validate"], report, config)
    tbc_audit = is_tbc(getattr(report, "profile", TBC))
    if tbc_audit:
        shadow(sheets["shadow resi (Mother)"], report,
               select_fight(report, config["shadow_fight_id"], mother=True),
               config["shadow_resistance_target"])
    else:
        put(sheets["shadow resi (Mother)"], 1, 2,
            "TBC-only Mother Shahraz resistance audit; not applicable to WoW Forever.")
    timeline(sheets["fightsBT"], report, comparison,
             config["timeline_zone"] if tbc_audit else report.zone)
    if not tbc_audit:
        sheets["fightsBT"].title = "fight timeline"
    sheet = sheets["shadow resistance config"]
    write_row(sheet, 1, ("Item ID", "Shadow resistance"))
    for row, item in enumerate(sorted(SHADOW_ITEMS.items()), 2):
        write_row(sheet, row, item)
        sheet.cell(row, 1).number_format = "0"
    readability(sheet, "A2", (1,), auto_filter=f"A1:B{sheet.max_row}")
    players = {report.actor(who): report.classes[who] for who in report.players}
    for name, col, first, last in (
        ("gear issues", 5, 6, sheets["gear issues"].max_row),
        ("gear listing", 2, 5, sheets["gear listing"].max_row),
        ("buff consumables", 2, 6, 5 + len(players)),
        ("buff consumables", 2, 9 + len(players), sheets["buff consumables"].max_row),
        ("drums", 2, 7, 6 + len(players)), ("drums", 2, 10 + len(players), sheets["drums"].max_row),
        ("shadow resi (Mother)", 2, 5, sheets["shadow resi (Mother)"].max_row),
    ):
        color_player_column(sheets[name], col, first, last, players)
    for name in ("Instructions", "trans", "shadow resistance config"):
        sheets[name].sheet_state = "hidden"
    add_mana_sheets(workbook, report)
    workbook.active = sheets["gear issues"]
    return workbook
