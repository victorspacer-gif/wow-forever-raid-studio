"""Combine Warcraft Logs reports while preserving the source of each fight."""
from bisect import bisect_right
from collections import Counter, defaultdict
from dataclasses import dataclass
from hashlib import sha256
from itertools import accumulate, combinations
from string import ascii_uppercase

from game_profiles import FOREVER, TBC, resolve_profile
from report_data import ability_id, actor_id, event_type, is_feigned_death


MAX_MERGE_REPORTS = 20
COMBAT_EDGE_SKEW_MS = 100
EDGE_EVENT_TYPES = frozenset({'death', 'damage', 'miss', 'heal', 'absorbed', 'extraattacks',
                              'interrupt', 'cast', 'resourcechange'})


def encounter(fight):
    return fight.get('encounterID') or fight.get('originalEncounterID') or 0


def zone_id(fight):
    return (fight.get('gameZone') or {}).get('id')


@dataclass(frozen=True)
class RaidMatch:
    id: int
    names: tuple
    pulls: tuple
    fights: tuple
    encounters: tuple

    @property
    def common_encounters(self):
        return tuple(sorted(set.intersection(*(set(ids) for ids in self.encounters)))) if len(self.encounters) > 1 else ()

    @property
    def label(self):
        pulls = str(self.pulls[0]) if len(self.pulls) == 1 else f'A {self.pulls[0]} / B {self.pulls[1]}'
        return f"{' / '.join(self.names)}  ·  Zone {self.id}  ·  Boss pulls: {pulls}"


def _validate_pair(left, right, *, same_team=False):
    pair = left, right
    meta = tuple(raw['metadata'] for raw in pair)
    if meta[0]['code'] == meta[1]['code']:
        raise ValueError('Choose two different report IDs.')
    profiles = [resolve_profile(raw.get('host'), m.get('masterData', {}).get('gameVersion'))
                for raw,m in zip(pair,meta)]
    if same_team:
        if profiles[0] != profiles[1] or profiles[0] not in (FOREVER, TBC):
            raise ValueError('Same-team mode needs two reports from the same game: WoW Forever or TBC Classic.')
    elif profiles != [FOREVER, FOREVER]:
        raise ValueError('Combining reports currently requires two WoW Forever reports.')
    return meta, 7 if profiles[0] == FOREVER else 3


def _by_zone(meta):
    grouped = defaultdict(list)
    for fight in meta['fights']:
        if type(zid := zone_id(fight)) is int and zid > 0 and fight['endTime'] > fight['startTime']:
            grouped[zid].append(fight)
    return grouped


def _zone_choices(groups, *, require_bosses=False):
    matches = []
    for zid in set.intersection(*(set(group) for group in groups)):
        fights = tuple(group[zid] for group in groups)
        pulls = tuple(sum(bool(encounter(f)) for f in seq) for seq in fights)
        if require_bosses and not all(pulls):
            continue
        names = tuple(sorted({name for seq in fights for f in seq
                              if isinstance(name := f['gameZone'].get('name'), str) and name},
                             key=lambda name: (name.casefold(), name))) or (f'Zone {zid}',)
        matches.append(RaidMatch(zid, names, pulls, tuple(map(len, fights)),
                       tuple(tuple(sorted({encounter(f) for f in seq if encounter(f)})) for seq in fights)))
    return sorted(matches, key=lambda z: (-min(z.pulls), -sum(z.pulls), z.id))


def report_zones(raw):
    return _zone_choices([_by_zone(raw['metadata'])])


def shared_raids(left, right, *, same_team=False):
    """Match on numeric game-zone ID, not raid name or report-wide zone."""
    meta, _ = _validate_pair(left, right, same_team=same_team)
    return _zone_choices([_by_zone(m) for m in meta], require_bosses=not same_team)


def shared_raid_zones(reports):
    for other in reports[1:]:
        _validate_pair(reports[0], other, same_team=True)
    return _zone_choices([_by_zone(raw['metadata']) for raw in reports])


def _fight_event_id(event, by_id, fights, starts, prefix_ends):
    stamp = event['timestamp']
    original = event.get('fight') or event.get('fightID')
    pre_pull = 1500 if event_type(event) == 'combatantinfo' else 0
    if original in by_id:
        fight = by_id[original]
        return original if fight['startTime'] - pre_pull <= stamp <= fight['endTime'] else None
    i = bisect_right(starts, stamp) - 1
    upcoming = i + 1
    while i >= 0 and stamp <= prefix_ends[i]:
        if stamp <= fights[i]['endTime']:
            return fights[i]['id']
        i -= 1
    if pre_pull and upcoming < len(fights) and starts[upcoming] - stamp <= pre_pull:
        return fights[upcoming]['id']
    return None


def _filtered_events(raw, selected):
    ids = {f['id'] for f in selected}
    all_fights = sorted(raw['metadata']['fights'], key=lambda f: (f['startTime'], f['id']))
    by_id = {f['id']: f for f in all_fights}
    starts = [f['startTime'] for f in all_fights]
    prefix_ends = list(accumulate((f['endTime'] for f in all_fights), max))
    for name, pages in raw.get('streams', {}).items():
        for page in pages:
            for event in page['data']:
                original = _fight_event_id(event, by_id, all_fights, starts, prefix_ends)
                if original in ids:
                    yield name, event, original


def _scope_breaks(meta, selected):
    ids = {f['id'] for f in selected}
    breaks, end = [], None
    for fight in sorted(meta['fights'], key=lambda f: (f['startTime'], f['id'])):
        if fight['id'] in ids:
            end = max(fight['endTime'], end if end is not None else fight['endTime'])
        elif end is not None:
            breaks.append(end)
            end = None
    return breaks


def scope_report(raw, raid_id):
    choice = next((z for z in report_zones(raw) if type(raid_id) is int and z.id == raid_id), None)
    if not choice:
        raise ValueError('Select a numeric fight-zone ID found in this report.')
    meta = raw['metadata']
    selected = _by_zone(meta)[raid_id]
    streams = defaultdict(list)
    for name, event, original in _filtered_events(raw, selected):
        streams[name].append(dict(event, fight=original))
    label = ' / '.join(choice.names)
    return dict(raw, metadata=dict(meta, zone=dict(id=raid_id, name=label), fights=selected,
                                   endTime=meta['startTime'] + max(f['endTime'] for f in selected)),
                streams={name: [dict(data=items)] for name, items in streams.items()},
                summary={'playerDetails': _role_details(raw)}, zone_scope=raid_id,
                aura_breaks=_scope_breaks(meta, selected))


def _names(raw):
    return {p['id']: p['name'].casefold() for p in raw['metadata']['masterData'].get('actors') or []
            if p and p.get('name')}


def _identity(names, fight):
    return {names[x] for x in fight.get('friendlyPlayers') or [] if x in names}


def _overlap(left, right, teams):
    # Same boss, overlapping WALL CLOCK pull, and a substantially shared roster
    # indicate the same pull logged twice. Parallel independent teams are valid.
    first, second = teams
    times = [raw['metadata']['startTime'] for raw in (left, right)]
    players = [{f['id']: _identity(names, f) for f in fs if encounter(f)}
               for names, fs in zip((_names(left), _names(right)), teams)]
    for a in first:
        if not encounter(a):
            continue
        for b in second:
            if encounter(a) != encounter(b):
                continue
            a0, a1 = (a[k] + times[0] for k in ('startTime','endTime'))
            b0, b1 = (b[k] + times[1] for k in ('startTime','endTime'))
            if min(a1,b1) - max(a0,b0) < 0.8 * min(a1-a0,b1-b0):
                continue
            pa,pb = players[0][a['id']],players[1][b['id']]
            shared = len(pa & pb)
            same_roster = shared >= 2 and 2*shared >= min(len(pa),len(pb))
            unclear_exact_match = (not (pa and pb) or min(len(pa),len(pb)) == 1 and shared) and abs(a0-b0) <= 2000 and abs(a1-b1) <= 2000
            if same_roster or unclear_exact_match:
                raise ValueError(f'Possible duplicate pull overlap: {a["name"]} (A fight {a["id"]}, B fight {b["id"]}). '
                                 'Use one log for the same raid or choose a different shared zone.')


def _details(raw):
    obj = (raw.get('summary') or {}).get('playerDetails') or {}
    obj = obj.get('data', obj)
    return obj.get('playerDetails',obj)


def _role_details(raw):
    """Keep role/spec hints, not report-wide gear snapshots or activity totals."""
    return {group: [{'id': row['id'], 'specs': row.get('specs')} for row in rows if row and row.get('id')]
            for group, rows in _details(raw).items()
            if group in ('healers', 'tanks', 'dps') and isinstance(rows, list)}


def _character_keys(meta, selected, *, require_realm=False):
    def normalized(value):
        return str(value or '').strip().casefold()

    actors = meta['masterData'].get('actors') or []
    keys = {a['id']: tuple(normalized(a.get(field)) for field in ('name', 'server', 'subType'))
            for a in actors if a and a.get('id') and a.get('name') and a.get('subType')
            and normalized(a.get('type')) == 'player'}
    counts = Counter(keys.values())
    roster = {actor for f in selected for actor in f.get('friendlyPlayers') or []}
    # Do not merge ambiguous aliases or actors not recorded on the friendly roster.
    return {who: key for who, key in keys.items()
            if who in roster and counts[key] == 1 and (key[1] or not require_realm)}


def _require_disjoint(meta, selected):
    # Cross-check real fight windows, not the report range (which can include idle time).
    windows = [sorted((m['startTime'] + f['startTime'], m['startTime'] + f['endTime']) for f in rows)
               for m, rows in zip(meta, selected)]
    i = j = 0
    while i < len(windows[0]) and j < len(windows[1]):
        a0, a1 = windows[0][i]
        b0, b1 = windows[1][j]
        if max(a0, b0) < min(a1, b1):
            raise ValueError('The two logs have overlapping fight times. Use non-overlapping logs to avoid counting the same fights twice.')
        if a1 <= b0:
            i += 1
        else:
            j += 1


def _same_player(left, right):
    a, ar = left
    b, br = right
    return a == b and (not ar or not br or ar == br)


def _matching_edge_event(first, second):
    for signature in first.keys() & second.keys():
        for a, a_players in first[signature]:
            for b, b_players in second[signature]:
                if abs(a - b) <= COMBAT_EDGE_SKEW_MS and all(
                        _same_player(left, right) for left, right in zip(a_players, b_players) if left and right):
                    return True
    return False


def _guard_overlapping_events(reports, selections):
    """Don't add two event streams if their retained fights may cover the same combat."""
    starts = [raw['metadata']['startTime'] for raw in reports]
    windows = sorted((start + fight['startTime'], start + fight['endTime'], i, fight['id'])
                     for i, (start, fights) in enumerate(zip(starts, selections)) for fight in fights)
    intervals = defaultdict(list)
    for pos, (_, end, i, fid) in enumerate(windows):
        for other_pos in range(pos + 1, len(windows)):
            other_start, other_end, j, other_fid = windows[other_pos]
            if other_start > end + COMBAT_EDGE_SKEW_MS:
                break
            if i == j:
                continue
            first, second = sorted(((i, fid), (j, other_fid)))
            pair = first, second
            until = min(end, other_end)
            for key in pair:
                intervals[key].append((other_start, until, pair))
    if not intervals:
        return

    roster = {}
    observed = defaultdict(set)
    edge_events = defaultdict(lambda: defaultdict(list))
    for i, (raw, fights) in enumerate(zip(reports, selections)):
        watched = [fight for fight in fights if (i, fight['id']) in intervals]
        if not watched:
            continue
        actors = {a['id']: a for a in raw['metadata']['masterData'].get('actors') or [] if a and a.get('id')}

        def identity(who):
            actor = actors.get(who, {})
            actor = actors.get(actor['petOwner'], {}) if actor.get('petOwner') else actor
            if str(actor.get('type')).casefold() == 'player' and actor.get('name'):
                return actor['name'].strip().casefold(), str(actor.get('server') or '').strip().casefold()
            return None

        for fight in watched:
            roster[i, fight['id']] = {identity(who) for who in fight.get('friendlyPlayers') or ()}
        for _, event, fid in _filtered_events(raw, watched):
            key = i, fid
            kind = event_type(event)
            if kind in {'combatantinfo', 'begincast'} or is_feigned_death(event):
                continue
            stamp = starts[i] + event['timestamp']
            players = tuple(identity(actor_id(event, side)) if event.get(side + 'IsFriendly') is not False else None
                            for side in ('source', 'target'))
            for left, right, pair in intervals[key]:
                if left <= stamp <= right:
                    observed[pair, key].update(p for p in players if p)
                if (kind in EDGE_EVENT_TYPES
                        and min(abs(stamp - left), abs(stamp - right)) <= COMBAT_EDGE_SKEW_MS):
                    names = tuple(p[0] if p else None for p in players)
                    if kind == 'death':
                        signature = (kind, names[1]) if names[1] else None
                        witnesses = (None, players[1])  # The killer can differ; the victim must match.
                    else:
                        signature = (kind, ability_id(event), names, event.get('amount'),
                                     event.get('resourceChange'), event.get('extraAttacks')) if any(names) else None
                        witnesses = players
                    if signature:
                        edge_events[pair, key][signature].append((stamp, witnesses))

    for first, second in sorted({pair for pair, _ in observed.keys() | edge_events.keys()}):
        pair = first, second
        exact = (pair, first) in observed and (pair, second) in observed
        left_base, right_base = roster[first], roster[second]
        left = left_base | observed.get((pair, first), set())
        right = right_base | observed.get((pair, second), set())
        disjoint = (left_base and right_base and None not in left and None not in right
                    and not any(_same_player(a, b) for a in left for b in right))
        # Positive event evidence can contradict a missing player in the pull roster.
        if (not exact or disjoint) and not _matching_edge_event(
                edge_events.get((pair, first), {}), edge_events.get((pair, second), {})):
            continue  # A near boundary by itself isn't evidence of duplicate combat.
        (i, a), (j, b) = first, second
        ac, bc = (reports[index]['metadata']['code'] for index in (i, j))
        raise ValueError(f'Unresolved combat overlap: {ac} fight {a} and {bc} fight {b} contain events '
                         'at overlapping times. To avoid double-counting, use one recording for that combat '
                         'or choose non-overlapping logs.')


def _split_night_duplicates(meta, selected, keys):
    """Each duplicate cluster contains at most one pull per source and only direct matches."""
    groups = defaultdict(list)
    records = {}
    totals = tuple(map(len, selected))
    for index, (report, fights) in enumerate(zip(meta, selected)):
        for fight in fights:
            key = encounter(fight) or fight['name'].strip().casefold()
            start, end = (report['startTime'] + fight[k] for k in ('startTime', 'endTime'))
            identity = index, fight['id']
            roster = {keys[index][who] for who in fight.get('friendlyPlayers') or () if who in keys[index]}
            records[identity] = (fight, start, end, roster)
            groups[key].append(identity)

    edges, confirmed, ambiguous = [], set(), {}
    for identities in groups.values():
        by_start = sorted(identities, key=lambda node: (records[node][1], node))
        for i, first in enumerate(by_start):
            a, a0, a1, pa = records[first]
            for j in range(i + 1, len(by_start)):
                second = by_start[j]
                b, b0, b1, pb = records[second]
                if b0 >= a1:
                    break
                if first[0] == second[0]:
                    continue
                x, y = sorted((first, second))
                short, long = sorted((a1-a0, b1-b0))
                overlap = min(a1,b1) - b0
                if 2 * overlap < short:
                    continue  # Brief collisions may be separate attempts at the same boss.
                shared = len(pa & pb)
                if not shared or 2 * shared < min(len(pa), len(pb)):
                    ambiguous[x,y] = 'Insufficient shared players on these pulls'
                elif not encounter(a) and not (5*overlap >= 4*long or
                       (5*overlap >= 4*short and min(b0-a0, abs(a1-b1)) <= 1000)):
                    ambiguous[x,y] = 'Trash windows do not align closely enough'
                else:
                    confirmed.add((x,y))
                    edges.append((-overlap/long, -overlap, b0-a0+abs(a1-b1), x, y))

    cluster = {}
    for _, _, _, x, y in sorted(edges):
        left, right = cluster.get(x, {x}), cluster.get(y, {y})
        if left is right:
            continue
        if not {i for i,_ in left}.isdisjoint(i for i,_ in right) or not all(
                tuple(sorted((a,b))) in confirmed for a in left for b in right):
            ambiguous[x,y] = 'Another recording matched but the proposed group was not unambiguous'
            continue
        merged = left | right
        for node in merged:
            cluster[node] = merged

    def duration(node):
        return records[node][2] - records[node][1]

    dropped, decisions = set(), []
    for node, members in cluster.items():
        if node != min(members):
            continue
        longest = max(map(duration,members))
        comparable = [node for node in members if duration(node) >= longest - 1000]
        keep = min(comparable, key=lambda node: (-bool(records[node][0].get('kill')),
                                                 -totals[node[0]], -duration(node), node))
        for omit in sorted(members - {keep}):
            dropped.add(omit)
            k, o = records[keep][0], records[omit][0]
            if omit not in comparable:
                reason = 'More fight coverage'
            elif bool(k.get('kill')) != bool(o.get('kill')):
                reason = 'Recorded a kill with comparable coverage'
            elif totals[keep[0]] != totals[omit[0]]:
                reason = 'More fights in the selected zone'
            elif duration(keep) != duration(omit):
                reason = 'More fight coverage'
            else:
                reason = f'Equivalent coverage; Log {ascii_uppercase[keep[0]]} breaks the tie'
            decisions.append(dict(name=k['name'], kept_source=ascii_uppercase[keep[0]], kept_id=k['id'],
                                  dropped_source=ascii_uppercase[omit[0]], dropped_id=o['id'], reason=reason,
                                  kept_duration=duration(keep), dropped_duration=duration(omit),
                                  start=records[keep][1]))
    decisions.sort(key=lambda row: (row['start'], row['kept_source'], row['kept_id'],
                                    row['dropped_source'], row['dropped_id']))
    retained = [[f for f in rows if (index, f['id']) not in dropped] for index,rows in enumerate(selected)]
    warnings = [dict(name=records[x][0]['name'], first_source=ascii_uppercase[x[0]], first_id=x[1],
                     second_source=ascii_uppercase[y[0]], second_id=y[1], reason=reason,
                     first_omitted=x in dropped, second_omitted=y in dropped)
                for (x,y),reason in sorted(ambiguous.items())]
    return retained, decisions, warnings


def _same_team_scope(left, right, raid_id):
    meta, version = _validate_pair(left, right, same_team=True)
    if raid_id is not None:
        selected = [_by_zone(m).get(raid_id, []) for m in meta]
        if not all(selected):
            raise ValueError('Select a numeric fight-zone ID with fights in both logs.')
    else:
        selected = [[f for f in m['fights'] if f['endTime'] > f['startTime']] for m in meta]
        if not all(selected):
            raise ValueError('Same-team mode needs at least one recorded fight in each log.')
        _require_disjoint(meta, selected)
    keys = tuple(_character_keys(m, rows, require_realm=version == 3) for m, rows in zip(meta, selected))
    if set(keys[0].values()).isdisjoint(keys[1].values()):
        raise ValueError('No shared character found on the friendly rosters. Use two logs from the same team or choose the two-team mode.')
    labels = {label for rows in selected for f in rows
              if isinstance(label := (f.get('gameZone') or {}).get('name'), str) and label}
    names = tuple(sorted(labels, key=str.casefold))
    selected, decisions, warnings = (_split_night_duplicates(meta, selected, keys) if raid_id is not None
                                     else (selected, [], []))
    return selected, keys, names, version, decisions, warnings


def merge_reports(left, right, raid_id=None, *, common_bosses_only=False, same_team=False):
    """Return an analysis input, not a fake upstream report/cache or shared timeline."""
    if raid_id is not None and (type(raid_id) is not int or raid_id <= 0):
        raise ValueError('Select a positive numeric fight-zone ID.')
    pair = left,right
    overlaps, warnings = [], []
    if same_team:
        if common_bosses_only:
            raise ValueError('Shared bosses only is available in the two-team comparison, not same-team mode.')
        selections, keys, names, version, overlaps, warnings = _same_team_scope(left, right, raid_id)
    else:
        choice = next((m for m in shared_raids(left,right) if m.id == raid_id),None)
        if not choice:
            raise ValueError('Select a numeric fight-zone ID with boss pulls in both reports.')
        names, keys, version = choice.names, ({}, {}), 7
        selections = [[f for f in raw['metadata']['fights'] if zone_id(f)==raid_id and f['endTime']>f['startTime']]
                      for raw in pair]
        _overlap(left,right,selections)
    if common_bosses_only:
        common = set(choice.common_encounters)
        if not common:
            raise ValueError("No boss encounter IDs appear in both reports for this raid. Uncheck Shared bosses only to keep the whole zone.")
        selections = [[f for f in group if encounter(f) in common] for group in selections]
    return _assemble_merge(pair, selections, keys, names, version, raid_id,
                           same_team=same_team, common_bosses_only=common_bosses_only, overlaps=overlaps, warnings=warnings)


def merge_raid_nights(reports, raid_id=None):
    """Combine original logs in UTC start order, without re-merging synthetic logs."""
    if not 3 <= len(reports) <= MAX_MERGE_REPORTS:
        raise ValueError(f'Choose 3 to {MAX_MERGE_REPORTS} reports for a multi-night merge.')
    if raid_id is not None and (type(raid_id) is not int or raid_id <= 0):
        raise ValueError('Select a positive numeric fight-zone ID.')
    if any(raw.get('merge') for raw in reports):
        raise ValueError('Choose original Warcraft Logs reports, not a previous combined result.')
    reports = sorted(reports, key=lambda raw: (raw['metadata']['startTime'], raw['metadata']['code']))
    meta = [raw['metadata'] for raw in reports]
    if len({m['code'] for m in meta}) != len(meta):
        raise ValueError('Choose different report IDs for each input.')
    _, version = _validate_pair(*reports[:2], same_team=True)
    for raw in reports[2:]:
        _validate_pair(reports[0], raw, same_team=True)
    selections = [[f for f in m['fights'] if f['endTime'] > f['startTime']] for m in meta]
    if not all(selections):
        raise ValueError('Each report needs at least one recorded fight.')
    if raid_id is not None:
        selections = [_by_zone(m).get(raid_id, []) for m in meta]
        if not all(selections):
            raise ValueError('Select a numeric fight-zone ID with fights in all logs.')
    else:
        for i, j in combinations(range(len(reports)), 2):
            try:
                _require_disjoint((meta[i], meta[j]), (selections[i], selections[j]))
            except ValueError as exc:
                raise ValueError(f"Reports {meta[i]['code']} and {meta[j]['code']} overlap. "
                                 'Choose non-overlapping originals for a multi-night merge, '
                                 'or use Split-night for overlapping logs in one zone.') from exc
    keys = [_character_keys(m, rows, require_realm=version == 3) for m, rows in zip(meta, selections)]
    # A later night may share players through an intermediate night's roster.
    rosters = [set(group.values()) for group in keys]
    connected, pending = {0}, set(range(1, len(rosters)))
    while pending:
        known = set().union(*(rosters[i] for i in connected))
        reached = {i for i in pending if rosters[i] & known}
        if not reached:
            raise ValueError('No shared character connects every report to the same team.')
        connected.update(reached)
        pending.difference_update(reached)
    names = sorted({f['gameZone']['name'] for rows in selections for f in rows
                    if (f.get('gameZone') or {}).get('name')}, key=lambda name: (name.casefold(), name))
    overlaps, warnings = [], []
    if raid_id is not None:
        selections, overlaps, warnings = _split_night_duplicates(meta, selections, keys)
    return _assemble_merge(reports, selections, keys, names, version, raid_id, same_team=True,
                           overlaps=overlaps, warnings=warnings)


def _assemble_merge(pair, selections, keys, names, version, raid_id, *, same_team,
                    common_bosses_only=False, overlaps=(), warnings=()):
    _guard_overlapping_events(pair, selections)
    left, right = pair[:2]
    actors, abilities, fights, streams, details = [], {}, [], defaultdict(list), defaultdict(list)
    sources, provenance, source_ends, aura_breaks = [], [], [], []
    reconciled = {}
    cursor, next_actor = 2000, 1
    for raw, selected, team, character_keys in zip(pair,selections,ascii_uppercase,keys):
        m = raw['metadata']
        sources.append(dict(team=team, code=m['code'], title=m['title'], zone=(m.get('zone') or {}).get('id'),
                            url=f"https://{raw['host']}/reports/{m['code']}", start=m['startTime']))
        if not selected:
            continue  # All fights were duplicates; keep source provenance only.
        master = m['masterData']
        selected.sort(key=lambda f:(f['startTime'],f['id']))

        ids = {f['id']: len(fights)+i for i,f in enumerate(selected,1)}
        originals = [a for a in master.get('actors',[]) if a and a.get('id')]
        people, new_actors = {}, []
        for a in originals:
            local_id = a['id']
            key = character_keys.get(local_id)
            if key is not None and key in reconciled:
                people[local_id] = reconciled[key]
                continue
            people[local_id] = next_actor
            if key is not None:
                reconciled[key] = next_actor
            next_actor += 1
            new_actors.append(a)
        for a in new_actors:
            name = a['name'] + f' [{team}]' if not same_team and a.get('type','').casefold()=='player' else a['name']
            actors.append(dict(a, id=people[a['id']], name=name, petOwner=people.get(a.get('petOwner'))))
        for a in master.get('abilities') or []:
            if a and a.get('gameID') and a.get('name'):
                abilities.setdefault(a['gameID'],a)
        for key, entries in (_role_details(raw) if raid_id is not None else _details(raw)).items():
            if key in ('dps','tanks','healers') and isinstance(entries,list):
                details[key].extend(dict(p,id=people[p['id']]) for p in entries if p and p.get('id') in people)
        offset = cursor - selected[0]['startTime']
        for f in selected:
            spec_by_index = f.get('friendlySpecs') or []
            roster = [(people[p], spec_by_index[i] if i < len(spec_by_index) else '')
                      for i,p in enumerate(f.get('friendlyPlayers') or []) if p in people]
            copied = dict(f, id=ids[f['id']], startTime=f['startTime']+offset, endTime=f['endTime']+offset,
                          friendlyPlayers=[p for p,_ in roster], friendlySpecs=[s for _,s in roster],
                          enemyPlayers=[people[p] for p in f.get('enemyPlayers') or [] if p in people])
            fights.append(copied)
            provenance.append(dict(source=team, original_id=f['id'], id=copied['id'], name=f['name'],
                                  encounter=encounter(f), kill=f.get('kill'), zone=(f.get('gameZone') or {}).get('name'),
                                  absolute_start=m['startTime']+f['startTime'], duration=f['endTime']-f['startTime']))
        for name, e, old_id in _filtered_events(raw, selected):
            new = dict(e, timestamp=e['timestamp']+offset, fight=ids[old_id])
            new.pop('fightID',None)
            for side in ('source','target'):
                new.pop(side,None)
                new[side+'ID'] = people.get(actor_id(e,side),0)
            for side in ('absorber','owner','attacker'):
                if side+'ID' in new:
                    new[side+'ID'] = people.get(new[side+'ID'],0)
            streams[name].append(new)
        aura_breaks.extend(t + offset for t in _scope_breaks(m, selected))
        source_ends.append(max(f['endTime']+offset for f in selected))
        cursor = source_ends[-1] + 4000
    start = min(s['start'] for s in sources)
    suffix = ('SameTeam' if raid_id is None else f'SameTeam_Z{raid_id}') if same_team else f'Z{raid_id}'
    code = f"Merged_{left['metadata']['code']}_{right['metadata']['code']}_{suffix}"
    mode = ('Same team — all logged fights' if raid_id is None else
            f'Split night — zone {raid_id}, duplicate fights counted once') if same_team else (
            'Shared boss pulls only' if common_bosses_only else 'All fights in selected zone')
    if len(pair) > 2:
        codes = '-'.join(source['code'] for source in sources)
        digest = sha256(codes.encode('ascii')).hexdigest()[:16]
        code = f'Merged_{len(pair)}Logs_{digest}_{suffix}'
    if common_bosses_only:
        code += "_SharedBosses"
    name = ('Combined raid days' if raid_id is None else ' / '.join(names) or f'Zone {raid_id}') if same_team else names[0]
    title = (f'{name} — {len(pair)} logs' if len(pair) > 2 else
             f'{name} — Logs A + B' if same_team else f'{name} — Team A + Team B')
    return dict(version=left.get('version'),host=left['host'],source_api='Local report merge',
                metadata=dict(code=code,title=title,
                              startTime=start,endTime=start+cursor-4000,
                              zone=dict(id=raid_id,name=name),fights=fights,
                              masterData=dict(gameVersion=version,actors=actors,abilities=list(abilities.values()))),
                summary=dict(playerDetails=dict(details)),
                streams={k:[dict(data=sorted(v,key=lambda e:e['timestamp']),nextPageTimestamp=None)] for k,v in streams.items()},
                aura_breaks=sorted(set(aura_breaks + (source_ends[:-1] if same_team else []))),
                merge=dict(sources=sources,fights=provenance,zone_id=raid_id,names=names,scope=mode,
                           game_version=version, same_team=same_team, overlaps=overlaps, overlap_warnings=warnings))
