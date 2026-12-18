"""Read Warcraft Logs report actors, fights and event pages into analysis indexes."""

from bisect import bisect_right
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime
from itertools import chain

from tbc_data import CLASSES, PREP_AURAS, PREP_DURATIONS, SPELLS, TINNITUS_IDS
from forever_data import PREP as FOREVER_PREP
from game_profiles import resolve_profile

SNAPSHOT_PREP_AURAS = PREP_AURAS | set().union(*FOREVER_PREP.values())


def ability_id(event):
    return event.get("abilityGameID") or (event.get("ability") or {}).get("guid") or 0


def actor_id(event, side):
    actor = event.get(side)
    return event.get(f"{side}ID") or (actor.get("id") if isinstance(actor, dict) else actor) or 0


def event_type(event):
    return str(event.get("type", "")).casefold()


def is_feigned_death(event):
    return event.get("feign") is True and event_type(event) == "death"


def amount(event):
    return event.get("amount") or 0


def gear_slots(snapshot):
    return {item.get("slot", index): item for index, item in enumerate(snapshot.get("gear") or [])
            if isinstance(item, dict) and item.get("id")}


def aura_ids(snapshot):
    spells = set()
    for aura in snapshot.get("auras") or []:
        if isinstance(aura, dict):
            aura = aura.get("ability", aura.get("abilityGameID", aura.get("spellID")))
        if isinstance(aura, dict):
            aura = aura.get("guid") or aura.get("gameID") or aura.get("id")
        if isinstance(aura, int) and aura:
            spells.add(aura)
    return spells


def merged_duration(intervals, start, end):
    elapsed = 0
    through = start
    for left, right in sorted(intervals):
        left, right = max(left, through), min(right, end)
        if right > left:
            elapsed += right - left
            through = right
    return elapsed


@dataclass(frozen=True)
class Fight:
    id: int
    name: str
    encounter: int
    start: float
    end: float
    kill: bool | None
    players: tuple
    specs: tuple
    enemies: tuple
    zone_id: int
    zone_name: str

    @property
    def duration(self):
        return max(0, self.end - self.start)

    @property
    def caption(self):
        result = ("kill" if self.kill else "wipe") if self.encounter else "trash"
        return f"{self.name} ({result} in {self.duration / 1000:.0f}s)"


class Report:
    def __init__(self, raw, config):
        self.raw = raw
        self.meta = raw["metadata"]
        master = self.meta.get("masterData") or {}
        self.code = self.meta["code"]
        self.url = ("Local combined report — see Merge sources" if raw.get("merge")
                    else f"https://{raw['host']}/reports/{self.code}")
        self.source_api = raw.get("source_api", "Warcraft Logs v2")
        self.date = datetime.fromtimestamp(self.meta["startTime"] / 1000, UTC).replace(tzinfo=None)
        self.zone = (self.meta.get("zone") or {}).get("name") or "Unknown zone"
        self.game_version = master.get("gameVersion")
        self.profile = resolve_profile(raw.get("host"), self.game_version)
        self.actors = {item["id"]: item for item in master.get("actors") or [] if item and item.get("id")}
        self.abilities = {item["gameID"]: item["name"] for item in master.get("abilities") or []
                          if item and item.get("gameID") and item.get("name")}
        self.fights = sorted((Fight(
            row["id"], row["name"], row.get("encounterID") or row.get("originalEncounterID") or 0,
            row["startTime"], row["endTime"], row.get("kill"), tuple(row.get("friendlyPlayers") or []),
            tuple(row.get("friendlySpecs") or []), tuple(row.get("enemyPlayers") or []),
            (row.get("gameZone") or {}).get("id") or 0, (row.get("gameZone") or {}).get("name") or "",
        ) for row in self.meta.get("fights") or [] if row and row["endTime"] >= row["startTime"]),
            key=lambda fight: (fight.start, fight.id))
        self.fights_by_id = {fight.id: fight for fight in self.fights}
        self.fight_starts = [fight.start for fight in self.fights]
        self.bosses = [fight for fight in self.fights if fight.encounter]
        self.end = max(self.meta["endTime"] - self.meta["startTime"], *(f.end for f in self.fights), 0)
        self.details = self.player_details()
        self.gear_names = {item["id"]: item["name"] for group in ("tanks", "healers", "dps")
                           for player in self.details.get(group) or [] if isinstance(player, dict)
                           for item in (player.get("combatantInfo") or {}).get("gear") or []
                           if isinstance(item, dict) and item.get("id") and item.get("name")}
        self.snapshots = defaultdict(dict)
        for event in self.events("combatants"):
            who = actor_id(event, "source") or actor_id(event, "target")
            fight = self.fight_for(event)
            if fight and who:
                self.snapshots[fight.id].setdefault(who, event)
        self.classes = {}
        participant_ids = {who for fight in self.fights for who in fight.players}
        participant_ids.update(who for snapshots in self.snapshots.values() for who in snapshots)
        if not participant_ids:
            if self.raw.get('zone_scope') is not None or self.raw.get('merge'):
                for kind in self.raw['streams']:
                    for event in self.events(kind):
                        participant_ids.update(self.owner(actor_id(event, side)) for side in ('source', 'target'))
            else:
                participant_ids.update(self.actors)
            participant_ids.difference_update(who for fight in self.fights for who in fight.enemies)
        included = {n.casefold() for n in config["include_players"]}
        excluded = {n.casefold() for n in config["exclude_players"]}
        self.players = []
        for who, actor in self.actors.items():
            aliases = {actor["name"].casefold(), f"{actor['name']}-{actor.get('server') or ''}".casefold()}
            if (str(actor.get("type")).casefold() != "player" or who not in participant_ids
                    or aliases & excluded or (included and not aliases & included)):
                continue
            self.classes[who] = next((name for name in CLASSES if name.casefold() ==
                                      str(actor.get("subType")).replace(" ", "").casefold()), "Unknown")
            self.players.append(who)
        self.players.sort(key=lambda who: (self.classes[who], self.actors[who]["name"].casefold(), who))
        self.player_set = set(self.players)
        duplicated = Counter(self.actors[who]["name"].casefold() for who in self.players)
        self.player_names = {who: (f"{self.actors[who]['name']}-{self.actors[who].get('server') or who}"
                                   if duplicated[self.actors[who]["name"].casefold()] > 1
                                   else self.actors[who]["name"]) for who in self.players}
        self.aura = {"buffs": self.build_aura_index("buffs"),
                     "enemy_debuffs": self.build_aura_index("enemy_debuffs")}
        self.roles = self.classify(config["role_overrides"])

    def events(self, kind):
        for page in self.raw["streams"].get(kind, []):
            if kind in {"deaths", "enemy_deaths"}:
                yield from (event for event in page["data"] if not is_feigned_death(event))
            else:
                yield from page["data"]

    def spell(self, id_, event=None):
        name = ((event or {}).get("ability") or {}).get("name")
        return self.abilities.get(id_) or name or SPELLS.get(id_) or (f"Spell {id_}" if id_ else "Unknown spell")

    def actor(self, who):
        return self.player_names.get(who) or self.actors.get(who, {}).get("name") or (f"Actor {who}" if who else "Environment")

    def owner(self, who):
        return self.actors.get(who, {}).get("petOwner") or who

    def fight_for(self, event):
        known = self.fights_by_id.get(event.get("fight", event.get("fightID")))
        if known:
            return known
        timestamp = event.get("timestamp", -1)
        index = bisect_right(self.fight_starts, timestamp) - 1
        if index >= 0:
            found = self.fights[index]
            if timestamp <= found.end:
                return found
        if event_type(event) == "combatantinfo" and index + 1 < len(self.fights):
            upcoming = self.fights[index + 1]
            if 0 <= upcoming.start - timestamp <= 1500:
                return upcoming
        return None

    def participation(self, who, fight):
        return who in fight.players or who in self.snapshots.get(fight.id, {})

    def windows(self, who):
        windows = [(f.start, f.end) for f in self.fights if self.participation(who, f)]
        return windows or [(f.start, f.end) for f in self.fights] or [(0, self.end)]

    def build_aura_index(self, stream):
        timeline = defaultdict(list)
        endings = defaultdict(set)
        events = self.events(stream)
        if stream == "buffs":
            events = chain(events, (event for event in self.events("debuffs") if ability_id(event) in TINNITUS_IDS))
        for ordinal, event in enumerate(events):
            kind = event_type(event)
            if kind in {"applybuff", "refreshbuff", "removebuff", "applydebuff", "refreshdebuff", "removedebuff"}:
                who, spell = actor_id(event, "target"), ability_id(event)
                if who and spell:
                    timeline[who].append((event["timestamp"], 2, ordinal, kind, spell, actor_id(event, "source")))
                    if stream == "enemy_debuffs" and (fight := self.fight_for(event)):
                        endings[who].add(fight.end)
        for event in self.events("deaths" if stream == "buffs" else "enemy_deaths"):
            if event_type(event) == "death":
                who = actor_id(event, "target")
                if who:
                    endings[who].add(event["timestamp"])
        for who, timestamps in endings.items():
            timeline[who].extend((ts, 3, 0, "death", 0, 0) for ts in timestamps)
        if stream == "buffs":
            for fid, snapshots in self.snapshots.items():
                for who, snapshot in snapshots.items():
                    if "auras" in snapshot and snapshot["auras"] is not None:
                        ts = self.fights_by_id[fid].start
                        timeline[who].append((ts, 0, 0, "snapshot", aura_ids(snapshot), 0))
        result = defaultdict(lambda: defaultdict(list))
        breaks = self.raw.get('aura_breaks', [])
        for who, entries in timeline.items():
            # Each key represents one stack-independent aura from one caster.
            opened = {}
            seen = set()
            source_start = 0
            entries.extend((ts, 4, 0, 'scope_break', 0, 0) for ts in breaks)

            def close(key, when):
                start, expires = opened.pop(key)
                end = min(when, expires)
                if end > start:
                    result[who][key].append((start, end))

            for ts, _, _, kind, spell, source in sorted(entries, key=lambda row: row[:3]):
                if kind == 'scope_break':
                    for key in list(opened):
                        close(key, ts)
                    seen.clear()
                    source_start = ts
                    continue
                if kind == "death":
                    for key in list(opened):
                        close(key, ts)
                    continue
                if kind == "snapshot":
                    for key in list(opened):
                        if key[0] in SNAPSHOT_PREP_AURAS and key[0] not in spell:
                            close(key, ts)
                    for observed in spell - {None, 0}:
                        if not any(s == observed and expires > ts for (s, _), (_, expires) in opened.items()):
                            key = (observed, 0)
                            if key in opened:
                                close(key, ts)
                            opened[key] = (ts, ts + PREP_DURATIONS.get(observed, self.end / 1000) * 1000)
                            seen.add(key)
                    continue
                key = (spell, source)
                anonymous = (spell, 0)
                if kind.startswith("remove"):
                    matches = [k for k in opened if k[0] == spell and (not source or k[1] in {0, source})]
                    for active in matches:
                        close(active, ts)
                    if not matches and key not in seen:
                        fight = self.fight_for({"timestamp": ts})
                        result[who][key].append((max(source_start, fight.start if fight else 0), ts))
                else:
                    if key not in opened and anonymous != key and anonymous in opened:
                        opened[key] = opened.pop(anonymous)
                    start, expires = opened.get(key, (ts, ts))
                    if expires <= ts and key in opened:
                        close(key, ts)
                        start = ts
                    duration = PREP_DURATIONS.get(spell)
                    if stream == "enemy_debuffs" and spell == 11374:
                        duration = 180
                    opened[key] = (start, ts + duration * 1000 if duration else self.end)
                seen.add(key)
            for key in list(opened):
                close(key, self.end)
        return result

    def intervals(self, who, ids, stream="buffs", source=None):
        auras = self.aura[stream]
        values = auras.values() if who is None else (auras.get(who, {}),)
        return [pair for spells in values for (spell, caster), ranges in spells.items()
                if spell in ids and (source is None or caster == source) for pair in ranges]

    def uptime(self, who, ids, stream="buffs", source=None, windows=None):
        windows = list(windows) if windows is not None else (self.windows(who) if who else
                  [(f.start, f.end) for f in self.fights] or [(0, self.end)])
        windows = union_windows(windows)
        denominator = sum(end - start for start, end in windows)
        if not denominator:
            return None
        ranges = self.intervals(who, ids, stream, source)
        return sum(merged_duration(ranges, start, end) for start, end in windows) / denominator

    def auras_at(self, who, timestamp):
        return {spell for (spell, _), ranges in self.aura["buffs"].get(who, {}).items()
                if any(start <= timestamp < end for start, end in ranges)}

    def aura_present(self, who, ids, timestamp, stream="buffs", source=None):
        return any(start <= timestamp < end for start, end in self.intervals(who, ids, stream, source))

    def player_details(self):
        details = (self.raw.get("summary") or {}).get("playerDetails") or {}
        details = details.get("data", details) if isinstance(details, dict) else {}
        groups = details.get("playerDetails", details) if isinstance(details, dict) else {}
        return groups if isinstance(groups, dict) else {}

    def classify(self, overrides):
        assigned = {}
        for group, role in (("tanks", "Tank"), ("healers", "Healer"), ("dps", None)):
            for entry in self.details.get(group) or []:
                if isinstance(entry, dict) and entry.get("id"):
                    spec = entry.get("specs") or []
                    first = spec[0] if isinstance(spec, list) and spec else ""
                    assigned.setdefault(entry["id"], (role, first.get("spec") if isinstance(first, dict) else first))
        specs = defaultdict(Counter)
        for fight in self.fights:
            for who, spec in zip(fight.players, fight.specs):
                if spec:
                    specs[who][spec] += fight.duration
        overrides = {name.casefold(): role for name, role in overrides.items()}
        roles = {}
        for who in self.players:
            name = self.actor(who)
            entry = assigned.get(who, (None, ""))
            spec = specs[who].most_common(1)[0][0] if specs[who] else entry[1]
            spec = str(spec or "").casefold()
            class_ = self.classes[who]
            roles[who] = (overrides.get(name.casefold()) or overrides.get(self.actors[who]["name"].casefold())
                          or entry[0] or infer_role(class_, spec))
        return roles


def infer_role(class_, spec):
    if any(name in spec for name in ("tank", "guardian", "protection", "warden", "justicar")):
        return "Tank"
    if "restoration" in spec or "discipline" in spec or "holy" in spec:
        return "Healer"
    if class_ in {"Hunter", "Rogue", "Warrior"} or any(key in spec for key in ("feral", "enhance", "retribution")):
        return "Physical"
    if class_ == "Paladin":
        return "Physical"
    return "Caster"


def union_windows(windows):
    joined = []
    for start, end in sorted(windows):
        if joined and start <= joined[-1][1]:
            joined[-1] = (joined[-1][0], max(end, joined[-1][1]))
        else:
            joined.append((start, end))
    return joined
