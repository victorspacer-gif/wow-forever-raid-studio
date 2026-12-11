"""Combine two independent WoW Forever raids without sharing log-local IDs."""
from bisect import bisect_right
from collections import defaultdict
from dataclasses import dataclass

from game_profiles import is_forever, resolve_profile
from report_data import actor_id, event_type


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
        return tuple(sorted(set(self.encounters[0]).intersection(self.encounters[1])))

    @property
    def label(self):
        return f"{' / '.join(self.names)}  ·  Zone {self.id}  ·  Boss pulls: A {self.pulls[0]} / B {self.pulls[1]}"


def shared_raids(left, right):
    """True match is a common numeric game-zone ID, not a matching name/index."""
    pair = left, right
    meta = tuple(raw['metadata'] for raw in pair)
    if meta[0]['code'] == meta[1]['code']:
        raise ValueError('Choose two different report IDs.')
    versions = [m.get('masterData', {}).get('gameVersion') for m in meta]
    if not all(version in (None,7) and is_forever(resolve_profile(raw.get('host'),version))
               for raw,version in zip(pair,versions)):
        raise ValueError('Combining reports currently requires two WoW Forever reports.')
    groups = [defaultdict(list), defaultdict(list)]
    for grouped, m in zip(groups, meta):
        for fight in m['fights']:
            if type(zid := zone_id(fight)) is int and zid > 0 and fight['endTime'] > fight['startTime']:
                grouped[zid].append(fight)
    matches = []
    for zid in groups[0].keys() & groups[1].keys():
        first, second = (group[zid] for group in groups)
        pulls = tuple(sum(bool(encounter(f)) for f in seq) for seq in (first, second))
        if not all(pulls):
            continue
        names = tuple(sorted({f['gameZone'].get('name') for f in (*first,*second)
                              if f['gameZone'].get('name')}, key=str.casefold)) or (f'Zone {zid}',)
        matches.append(RaidMatch(zid, names, pulls, (len(first),len(second)),
                       tuple(tuple(sorted({encounter(f) for f in seq if encounter(f)})) for seq in (first, second))))
    return sorted(matches, key=lambda z: (-min(z.pulls), -sum(z.pulls), z.id))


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


def merge_reports(left, right, raid_id, *, common_bosses_only=False):
    """Return an analysis input, not a fake upstream report/cache or shared timeline."""
    choice = next((m for m in shared_raids(left,right) if m.id == raid_id),None)
    if not choice:
        raise ValueError('Select a numeric fight-zone ID with boss pulls in both reports.')
    pair = left,right
    selections = [[f for f in raw['metadata']['fights'] if zone_id(f)==raid_id and f['endTime']>f['startTime']]
                  for raw in pair]
    _overlap(left,right,selections)
    if common_bosses_only:
        common = set(choice.common_encounters)
        if not common:
            raise ValueError("No boss encounter IDs appear in both reports for this raid. Uncheck Shared bosses only to keep the whole zone.")
        selections = [[f for f in group if encounter(f) in common] for group in selections]
    actors, abilities, fights, streams, details = [], {}, [], defaultdict(list), defaultdict(list)
    sources, provenance = [], []
    cursor, next_actor = 2000, 1
    for raw, selected, team in zip(pair,selections,'AB'):
        m = raw['metadata']
        master = m['masterData']
        selected.sort(key=lambda f:(f['startTime'],f['id']))
        all_fights = {f['id'] for f in m['fights']}
        ids = {f['id']: len(fights)+i for i,f in enumerate(selected,1)}
        originals = [a for a in master.get('actors',[]) if a and a.get('id')]
        people = {a['id']: i for i,a in enumerate(originals,next_actor)}
        next_actor += len(people)
        for a in originals:
            name = a['name'] + f' [{team}]' if a.get('type','').casefold()=='player' else a['name']
            actors.append(dict(a, id=people[a['id']], name=name, petOwner=people.get(a.get('petOwner'))))
        for a in master.get('abilities') or []:
            if a and a.get('gameID') and a.get('name'):
                abilities.setdefault(a['gameID'],a)
        for key, entries in _details(raw).items():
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
                                  encounter=encounter(f), kill=f.get('kill'), zone=f['gameZone'].get('name'),
                                  absolute_start=m['startTime']+f['startTime'], duration=f['endTime']-f['startTime']))
        starts = [f['startTime'] for f in selected]
        for name,pages in raw.get('streams',{}).items():
            out = streams[name]
            for page in pages:
                for e in page['data']:
                    stamp = e['timestamp']
                    old_id = e.get('fight') or e.get('fightID')
                    if old_id not in ids:
                        if old_id in all_fights:
                            continue
                        index = bisect_right(starts,stamp)-1
                        if index>=0 and stamp <= selected[index]['endTime']:
                            old_id = selected[index]['id']
                        elif (event_type(e)=='combatantinfo' and index+1 < len(selected)
                              and 0 <= starts[index+1]-stamp <= 1500):
                            old_id = selected[index+1]['id']
                        else:
                            continue
                    new = dict(e, timestamp=stamp+offset, fight=ids[old_id])
                    new.pop('fightID',None)
                    for side in ('source','target'):
                        new.pop(side,None)
                        new[side+'ID'] = people.get(actor_id(e,side),0)
                    for side in ('absorber','owner','attacker'):
                        if side+'ID' in new:
                            new[side+'ID'] = people.get(new[side+'ID'],0)
                    out.append(new)
        sources.append(dict(team=team, code=m['code'], title=m['title'], zone=(m.get('zone') or {}).get('id'),
                            url=f"https://{raw['host']}/reports/{m['code']}", start=m['startTime']))
        cursor = max(f['endTime']+offset for f in selected) + 4000
    start = min(s['start'] for s in sources)
    code = f"Merged_{left['metadata']['code']}_{right['metadata']['code']}_Z{raid_id}"
    mode = "Shared boss pulls only" if common_bosses_only else "All fights in selected zone"
    if common_bosses_only:
        code += "_SharedBosses"
    name = choice.names[0]
    return dict(version=left.get('version'),host='forever.warcraftlogs.com',source_api='Local two-report merge',
                metadata=dict(code=code,title=f'{name} — Team A + Team B',startTime=start,endTime=start+cursor-4000,
                              zone=dict(id=raid_id,name=name),fights=fights,
                              masterData=dict(gameVersion=7,actors=actors,abilities=list(abilities.values()))),
                summary=dict(playerDetails=dict(details)),
                streams={k:[dict(data=sorted(v,key=lambda e:e['timestamp']),nextPageTimestamp=None)] for k,v in streams.items()},
                merge=dict(sources=sources,fights=provenance,zone_id=raid_id,names=choice.names,scope=mode))
