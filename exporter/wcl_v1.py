"""Import a report from the legacy Warcraft Logs API with an explicitly selected v1 key."""

import logging
from collections import Counter, defaultdict

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from report_data import ability_id, actor_id, is_feigned_death
from tbc_data import CLASSES
from wcl_client import CACHE_VERSION, EVENT_STREAMS, FETCH_ALIASES, HOSTS, TBC_HOSTS, ReportMissing, WCLError


EVENT_FIELDS = {
    "timestamp", "type", "fight", "sourceIsFriendly", "targetIsFriendly", "targetInstance",
    "amount", "hitType", "missType", "stack", "stacks", "absorbed", "absorb", "blocked",
    "overheal", "extraAttacks", "unmitigatedAmount", "extraAbilityGameID", "interruptAbilityGameID",
    "reflected", "isCritical", "isCrushingBlow", "resourceChange", "gear", "auras", "specID", "extraAbility", "tick",
}
MANA_EVENT_FIELDS = {"resourceActor", "classResources", "resourceChangeType", "waste"}


def legacy_death_cache_warning(raw, refresh_option):
    if raw.get('source_api') == 'Warcraft Logs v1' and raw.get('feign_deaths_filtered') is not True:
        return f'This older v1 cache may count Feign Death as a death. Use {refresh_option} before relying on death totals.'
    return None


class LegacyWCLClient:
    def __init__(self, api_key):
        if not api_key:
            raise WCLError("Set WCL_API_KEY to use the Warcraft Logs v1 API.")
        self.api_key = api_key
        self.session = requests.Session()
        retry = Retry(total=3, allowed_methods={"GET"}, status_forcelist=(429, 500, 502, 503, 504),
                      backoff_factor=1, retry_after_max=45, raise_on_status=False)
        self.session.mount("https://", HTTPAdapter(max_retries=retry))

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.session.close()

    def get(self, host, endpoint, code, **params):
        if host not in HOSTS:
            raise WCLError("Unsupported Warcraft Logs host.")
        try:
            response = self.session.get(f"https://{host}/v1/report/{endpoint}/{code}",
                                        params={"api_key": self.api_key, **params},
                                        timeout=(15, 120), allow_redirects=False)
        except requests.RequestException as exc:
            raise WCLError(f"Network error contacting the Warcraft Logs v1 {endpoint} endpoint.") from exc
        if response.status_code == 404:
            raise ReportMissing(f"Report {code} is unavailable on {host}.")
        if not 200 <= response.status_code < 300:
            raise WCLError(f"Warcraft Logs v1 {endpoint} failed (HTTP {response.status_code}).")
        try:
            payload = response.json()
        except ValueError as exc:
            raise WCLError(f"Invalid JSON returned for Warcraft Logs v1 {endpoint}.") from exc
        if not isinstance(payload, dict):
            raise WCLError(f"Unexpected response from Warcraft Logs v1 {endpoint}.")
        return payload

    def fetch(self, ref):
        hosts = (ref.host,) if ref.host else TBC_HOSTS
        for host in hosts:
            try:
                index = self.get(FETCH_ALIASES.get(host, host), "fights", ref.code)
                break
            except ReportMissing:
                continue
        else:
            raise ReportMissing(f"Report {ref.code} is unavailable on {', '.join(hosts)}.")
        api_host, provenance = FETCH_ALIASES.get(host, host), ref.host or host
        end = max(index["end"] - index["start"], max((f["end_time"] for f in index["fights"]), default=0))
        report = self.get(api_host, "tables/summary", ref.code, start=0, end=end)
        summary = {"playerDetails": report.get("playerDetails") or {}}
        for alias, table in (("damageActivity", "damage-done"), ("healingActivity", "healing")):
            summary[alias] = self.get(api_host, f"tables/{table}", ref.code, start=0, end=end)
        metadata, friendly = normalize_index(index, summary, ref.code)
        if metadata["masterData"]["gameVersion"] is None:
            metadata["masterData"]["gameVersion"] = report.get("gameVersion")
        abilities = {}
        streams = {name: [] for name in EVENT_STREAMS}
        start = 0
        while True:
            # This full-report stream contains the cast snapshots and summary
            # gains as well as the other data needed for the workbook.
            page = self.get(api_host, "events", ref.code, start=start, end=end, limit=10000)
            events = page.get("events")
            if not isinstance(events, list):
                raise WCLError("Warcraft Logs v1 returned an invalid report event page.")
            for event in events:
                add_event(event, friendly, abilities, streams)
            cursor = page.get("nextPageTimestamp")
            logging.info("Read %s Warcraft Logs v1 events from %s ms", len(events), start)
            if cursor is None:
                break
            if not isinstance(cursor, (int, float)) or not start < cursor <= end:
                raise WCLError("Warcraft Logs v1 report pagination returned an invalid cursor.")
            start = cursor
        metadata["masterData"]["abilities"] = list(abilities.values())
        return {"version": CACHE_VERSION, "host": provenance, "source_api": "Warcraft Logs v1",
                "feign_deaths_filtered": True,
                "metadata": metadata, "summary": summary,
                "streams": {name: [{"data": rows, "nextPageTimestamp": None}] for name, rows in streams.items()}}


def normalize_index(index, summary, code):
    actors, friendly = [], set()
    roster = defaultdict(list)
    specs = {p["id"]: (p.get("specs") or [""])[0]
             for group in summary["playerDetails"].values() for p in group}
    for group in ("friendlies", "enemies", "friendlyPets", "enemyPets"):
        for actor in index.get(group, []):
            who, class_ = actor["id"], actor.get("type")
            if group in {"friendlies", "friendlyPets"}:
                friendly.add(who)
            player = group == "friendlies" and class_ in CLASSES
            if player:
                for fight in actor.get("fights", []):
                    roster[fight["id"]].append(who)
            actors.append({"id": who, "gameID": actor.get("guid"), "name": actor["name"], "server": actor.get("server"),
                           "subType": class_, "petOwner": actor.get("petOwner"),
                           "type": "Player" if player else "Pet" if group.endswith("Pets") else "NPC"})
    fights, zones = [], Counter()
    for row in index["fights"]:
        id_ = row["id"]
        fights.append({"id": id_, "name": row["name"], "encounterID": row.get("boss", 0),
                       "startTime": row["start_time"], "endTime": row["end_time"], "kill": row.get("kill"),
                       "friendlyPlayers": roster[id_], "friendlySpecs": [specs.get(p, "") for p in roster[id_]],
                       "gameZone": {"id": row.get("zoneID"), "name": row.get("zoneName")}})
        if row.get("boss") and row.get("zoneName"):
            zones[row["zoneName"]] += row["end_time"] - row["start_time"]
    zone = zones.most_common(1)[0][0] if zones else next((f["gameZone"]["name"] for f in fights
                                                         if f["gameZone"]["name"]), None)
    return {"code": code, "title": index["title"], "zone": {"id": index.get("zone"), "name": zone},
            "startTime": index["start"], "endTime": index["end"], "fights": fights,
            "masterData": {"actors": actors, "lang": index.get("lang"), "gameVersion": index.get("gameVersion")}}, friendly


def add_event(event, friendly, abilities, streams):
    kind = event.get("type", "")
    source, target = actor_id(event, "source"), actor_id(event, "target")
    source_friendly = event.get("sourceIsFriendly", source in friendly)
    target_friendly = event.get("targetIsFriendly", target in friendly)
    kinds = []
    if kind == "combatantinfo":
        kinds.append("combatants")
    elif kind in {"cast", "begincast"} and source_friendly:
        kinds.append("casts")
    elif kind in {"applybuff", "removebuff", "refreshbuff"} and target_friendly:
        kinds.append("buffs")
    elif kind.endswith(("debuff", "debuffstack")):
        kinds.append("debuffs" if target_friendly else "enemy_debuffs")
    elif kind in {"damage", "miss"}:
        kinds.extend(key for key, observed in (("damage_done", source_friendly), ("damage_taken", target_friendly))
                     if observed)
    elif kind in {"absorbed", "extraattacks"}:
        kinds.append("extras")
    elif kind == "death":
        if is_feigned_death(event):
            return  # The unfiltered v1 feed includes these; the Deaths view does not.
        kinds.append("deaths" if target_friendly else "enemy_deaths")
    elif kind == "resourcechange" and (target_friendly or source_friendly):
        kinds.append("resources")
    elif source_friendly and kind in {"heal", "interrupt"}:
        kinds.append({"heal": "healing", "interrupt": "interrupts"}[kind])
    if kinds:
        item = {key: value for key, value in event.items() if key in EVENT_FIELDS}
        if kind in {"cast", "resourcechange"}:
            item.update({key: event[key] for key in MANA_EVENT_FIELDS if key in event})
        item.update(sourceID=source, targetID=target, sourceIsFriendly=source_friendly, targetIsFriendly=target_friendly)
        for prefix, ability in (("", event.get("ability")), ("extra", event.get("extraAbility"))):
            if ability and ability.get("guid"):
                spell = ability["guid"]
                item["extraAbilityGameID" if prefix else "abilityGameID"] = spell
                abilities[spell] = {"gameID": spell, "name": ability.get("name")}
        if not item.get("abilityGameID") and (spell := ability_id(event)):
            item["abilityGameID"] = spell
        for key in kinds:
            streams[key].append(item)
