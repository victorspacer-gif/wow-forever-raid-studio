"""Observed mana snapshots, gains, and instant mana-potion evidence."""
from bisect import bisect_left, bisect_right, insort
from collections import defaultdict
from dataclasses import dataclass
from math import isfinite

from game_profiles import FOREVER, TBC
from report_data import ability_id, actor_id, event_type


@dataclass(frozen=True)
class PotionTier:
    name: str
    items: str


# These are logged use/effect spells, not item IDs or recipe spells. See
# Forever-consumables.md for branch-specific spell and item sources.
GREATER = PotionTier('Greater', 'Greater Mana Potion')
SUPERIOR = PotionTier('Superior', 'Superior Mana Potion / Combat Mana Potion')
POTION_TIERS = {
    FOREVER: {
        11903: GREATER,
        17530: SUPERIOR,
        17531: PotionTier('Major', 'Major Mana Potion / Diet McWeaksauce'),
    },
    TBC: {
        11903: GREATER,
        17530: SUPERIOR,
        17531: PotionTier('Major', 'Major Mana Potion / Major Combat Mana Potion / Unstable Mana Potion / Diet McWeaksauce'),
        28499: PotionTier('Super', 'Super Mana Potion / Auchenai Mana Potion / Crystal Mana Potion / Mana Potion Injector / Rulkster’s Brain Juice'),
    },
}
MATCH_MS = 1000


@dataclass(frozen=True)
class ManaPool:
    amount: int | float
    cap: int | float
    cost: int | float | None = None


def number(value):
    return value if type(value) in (int, float) and isfinite(value) else None


def owned_pool(event, who):
    ownership = event.get('resourceActor')
    side = {1: 'source', 2: 'target'}.get(ownership)
    if not who or not side or who != actor_id(event, side):
        return None
    for item in event.get('classResources') or ():
        if not isinstance(item, dict) or item.get('type') != 0:
            continue
        amount, cap = number(item.get('amount')), number(item.get('max'))
        if amount is not None and cap is not None and 0 <= amount <= cap and cap > 0:
            return ManaPool(amount, cap, number(item.get('cost')))
    return None


def is_mana_gain(event):
    return event_type(event) == 'resourcechange' and event.get('resourceChangeType') == 0


def gain_key(event, recipient):
    """Deduplicate identical observations, not merely equal timestamps."""
    return (actor_id(event, 'source'), recipient, ability_id(event), event['timestamp'],
            number(event.get('resourceChange')), number(event.get('waste')),
            owned_pool(event, recipient), bool(event.get('tick')))


@dataclass(frozen=True)
class PotionUse:
    who: int
    spell: int
    cast: dict | None
    gain: dict | None
    legacy_effect: dict | None = None

    @property
    def event(self):
        return self.cast or self.gain or self.legacy_effect


def potion_uses(report):
    """Match cast and effect by actor, spell and time before assigning a fight."""
    tiers = POTION_TIERS.get(report.profile, {})
    casts, gains, legacy = defaultdict(dict), defaultdict(dict), defaultdict(dict)
    for event in report.events('casts'):
        who, spell = actor_id(event, 'source'), ability_id(event)
        if spell in tiers and who in report.player_set and event_type(event) == 'cast':
            casts[who, spell].setdefault(event['timestamp'], event)
    for event in report.events('resources'):
        who, spell = actor_id(event, 'target'), ability_id(event)
        if (spell not in tiers or who not in report.player_set or actor_id(event, 'source') != who
                or event_type(event) != 'resourcechange' or event.get('tick')):
            continue
        if is_mana_gain(event):
            gains[who, spell].setdefault(gain_key(event, who), event)
        elif 'resourceChangeType' not in event:
            # Legacy v1 caches stripped the type. The allowlisted self-effect
            # can attest item use, but not a verified mana gain or pool.
            legacy[who, spell].setdefault(event['timestamp'], event)
    uses = []
    for key in casts.keys() | gains.keys() | legacy.keys():
        who, spell = key
        cast_by_time = casts[key]
        times = sorted(cast_by_time)
        matched = {}
        used_times = set(times)
        for gain in sorted(gains[key].values(), key=lambda event: event['timestamp']):
            stamp = gain['timestamp']
            start = bisect_left(times, stamp - MATCH_MS)
            stop = bisect_right(times, stamp + MATCH_MS)
            eligible = (t for t in times[start:stop] if t not in matched)
            candidate = min(eligible, key=lambda t: (abs(t - stamp), t), default=None)
            if candidate is not None:
                matched[candidate] = gain
            else:
                uses.append(PotionUse(who, spell, None, gain))
            used_times.add(stamp)
        uses.extend(PotionUse(who, spell, cast, matched.get(timestamp)) for timestamp, cast in cast_by_time.items())
        verified = sorted(used_times)
        for stamp, event in sorted(legacy[key].items()):
            index = bisect_left(verified, stamp - MATCH_MS)
            if index == len(verified) or verified[index] > stamp + MATCH_MS:
                insort(verified, stamp)
                uses.append(PotionUse(who, spell, None, None, event))
    return sorted(uses, key=lambda use: (use.event['timestamp'], use.who, use.spell))
