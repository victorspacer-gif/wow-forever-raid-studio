"""One deduplicated Forever consumable ledger shared by CLA and RPB."""
from bisect import bisect_left, insort
from collections import Counter, defaultdict

from forever_data import ANTI_VENOM, HEALTHSTONE, OIL, POTION, RECOVERY, RUNE
from game_profiles import FOREVER
from mana_data import MATCH_MS, POTION_TIERS, potion_uses
from report_data import ability_id, actor_id, event_type, gear_slots

MANA_POTION = frozenset(POTION_TIERS[FOREVER])
USE_GROUPS = {
    'Potions': POTION, 'Mana potions': MANA_POTION, 'Healthstones': HEALTHSTONE,
    'Runes': RUNE, 'Oil applications': OIL, 'Other recovery': RECOVERY,
    'Anti-venom': ANTI_VENOM,
}
RESOURCE_TYPES = dict.fromkeys(RUNE | {10057, 10058, 15701, 22729}, 0) | {9512: 3}
# Fallback evidence only for verified *instant* effects. Never count periodic
# resource ticks, buff removals or pre-pull aura snapshots as item uses.
FALLBACK = (
    ('resources', {'resourcechange'}, RESOURCE_TYPES.keys()),
    ('healing', {'heal'}, {4042, 17534, 15700, 15701, 22729, 1231578} | HEALTHSTONE),
    ('buffs', {'applybuff', 'refreshbuff'}, {11406, 17528, 17540, 1251932, 1251937, 1251940, 1252554}),
    ('buffs', {'applybuff'}, {2379, 3169, 17543, 17544, 17546, 17548, 17549, 1252558}),
)
WEAPON_LABELS = {2625: 'Lesser Mana Oil', 2627: 'Wizard Oil'}


def usage_counts(report):
    """Return report and encounter counts keyed by actor ID and use spell ID."""
    cast = defaultdict(dict)
    effects = defaultdict(dict)
    tracked = set().union(*USE_GROUPS.values()) - MANA_POTION
    for e in report.events('casts'):
        who, spell = actor_id(e, 'source'), ability_id(e)
        if event_type(e) == 'cast' and who in report.player_set and spell in tracked:
            cast[who, spell].setdefault(e['timestamp'], e)
    for stream, kinds, ids in FALLBACK:
        for e in report.events(stream):
            who, spell = actor_id(e, 'source'), ability_id(e)
            if (event_type(e) in kinds and spell in ids and who in report.player_set
                    and who == actor_id(e, 'target') and not e.get('tick')
                    and (stream != 'resources'
                         or e.get('resourceChangeType', RESOURCE_TYPES[spell]) == RESOURCE_TYPES[spell])):
                effects[who, spell].setdefault(e['timestamp'], e)
    total, boss = Counter(), Counter()
    for use in potion_uses(report):
        total[use.who, use.spell] += 1
        fight = report.fight_for(use.event)
        if fight and fight.encounter:
            boss[use.who, fight.id, use.spell] += 1
    for who, spell in cast.keys() | effects.keys():
        chosen = cast[who, spell]
        stamps = sorted(chosen)
        for stamp, event in sorted(effects[who, spell].items()):
            i = bisect_left(stamps, stamp - MATCH_MS)
            if i == len(stamps) or stamps[i] > stamp + MATCH_MS:
                insort(stamps, stamp)
                chosen[stamp] = event
        total[who, spell] = len(chosen)
        for event in chosen.values():
            fight = report.fight_for(event)
            if fight and fight.encounter:
                boss[who, fight.id, spell] += 1
    return total, boss


def weapon_snapshot(snapshot):
    """Name recorded temporary weapon effects; blanks never mean unenchanted."""
    labels = []
    for slot, item in sorted(gear_slots(snapshot).items()):
        if slot not in {15, 16, 17}:
            continue
        enchant = item.get('temporaryEnchant') or item.get('temporaryEnchantID')
        if isinstance(enchant, dict):
            enchant = enchant.get('id')
        if enchant:
            effect = WEAPON_LABELS.get(enchant, f'Temporary enchant #{enchant}')
            labels.append(f"{('MH', 'OH', 'Ranged')[slot-15]}: {effect}")
    return '; '.join(labels) or None
