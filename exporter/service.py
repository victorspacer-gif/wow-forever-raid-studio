"""Workbench operations; no change to environment or persistent credential storage."""
from dataclasses import dataclass, field
from pathlib import Path

from main import export, load_config
from report_data import Report
from report_merge import MAX_MERGE_REPORTS, merge_raid_nights, merge_reports, report_zones, scope_report, shared_raid_zones, shared_raids
from wcl_client import FETCH_ALIASES, ReportRef, WCLError, read_cache, write_cache
from wcl_v1 import LegacyWCLClient, legacy_death_cache_warning, normalize_index


@dataclass(frozen=True)
class Request:
    first: ReportRef
    second: ReportRef | None
    key: str = field(repr=False)
    offline: bool
    refresh: bool
    cache: Path
    output: Path
    additional: tuple[ReportRef, ...] = ()

    @property
    def sources(self):
        return (self.first,self.second,*self.additional) if self.second else (self.first,)


def make_request(first,second,key,offline,refresh,cache,output, *, additional_reports=()):
    def ref(text):
        x=ReportRef.parse(text.strip())
        return ReportRef(x.code,x.host or 'forever.warcraftlogs.com', strict_host=x.host is not None)
    a,b=ref(first),ref(second) if second.strip() else None
    if not isinstance(additional_reports, (tuple, list)) or any(
            not isinstance(text, str) or not text.strip() for text in additional_reports):
        raise ValueError('Enter a report URL or ID for every added report.')
    if additional_reports and not b:
        raise ValueError('Enter both Report A and Report B before adding more reports.')
    if len(additional_reports) + 2 > MAX_MERGE_REPORTS:
        raise ValueError(f'Add up to {MAX_MERGE_REPORTS} reports per export.')
    extras = tuple(map(ref, additional_reports))
    codes = [source.code for source in (a, b, *extras) if source]
    if len(set(codes)) != len(codes):
        raise ValueError('Choose different report IDs for each input.')
    if offline and refresh:
        raise ValueError('Offline and force refresh cannot both be selected.')
    return Request(a,b,key.strip(),offline,refresh,Path(cache).expanduser(),Path(output).expanduser(),extras)


def _cache(req,ref):
    return req.cache / (ref.code+'.json')


def _cached(req,ref):
    path=_cache(req,ref)
    if req.refresh or not path.is_file():
        return None
    return read_cache(path,ref)


def _require_online(req,ref):
    if req.offline:
        raise WCLError(f'{ref.code} is not cached. Choose the folder containing {ref.code}.json or disable Offline.')
    if not req.key:
        raise WCLError(f'Enter a Warcraft Logs v1 API key to fetch {ref.code}, or use a compatible cache.')


def _peek(req,ref,progress):
    path=_cache(req,ref)
    if path.is_file() and not req.refresh:
        progress(f'{ref.code}: reading cached fight index…')
        raw=read_cache(path,ref)
        return {'metadata':raw['metadata'],'host':raw['host']}
    _require_online(req,ref)
    progress(f'{ref.code}: fetching fight index only…')
    with LegacyWCLClient(req.key) as client:
        index=client.get(FETCH_ALIASES.get(ref.host,ref.host),'fights',ref.code)
    meta,_=normalize_index(index,{'playerDetails':{}},ref.code)
    return {'metadata':meta,'host':ref.host}


def _load(req,ref,progress):
    if data:=_cached(req,ref):
        progress(f'{ref.code}: loaded saved report cache.')
        if warning := legacy_death_cache_warning(data, 'Force refresh'):
            progress(f'{ref.code}: {warning}')
        return data
    _require_online(req,ref)
    progress(f'{ref.code}: downloading report events. Large logs can take several minutes.')
    with LegacyWCLClient(req.key) as client:
        data=client.fetch(ref)
    write_cache(_cache(req,ref),data)
    progress(f'{ref.code}: download complete; cache saved.')
    return data


def _descriptor(raw):
    meta = raw['metadata']
    return dict(title=meta['title'], zone=(meta.get('zone') or {}).get('id'))


def inspect_single(req, progress=lambda _:None):
    if req.second:
        raise ValueError('Choose one report to list its raid zones.')
    raw = _peek(req, req.first, progress)
    return report_zones(raw), (_descriptor(raw),)


def inspect_pair(req,progress=lambda _:None, *, same_team=False):
    if not req.second:
        raise ValueError('Enter two report URLs or IDs.')
    if req.additional and not same_team:
        raise ValueError('Additional reports are available only in same-team modes.')
    reports = tuple(_peek(req,ref,progress) for ref in req.sources)
    matches = shared_raid_zones(reports) if same_team else shared_raids(*reports)
    if not matches:
        detail = 'fights' if same_team else 'boss pulls'
        scope = 'both reports' if len(reports) == 2 else 'all reports'
        raise ValueError(f'No matching numeric fight-zone ID with {detail} in {scope}.')
    return matches, tuple(map(_descriptor, reports))


def generate(req, raid_id=None, progress=lambda _:None, *, common_bosses_only=False, same_team=False):
    if raid_id is not None and (type(raid_id) is not int or raid_id <= 0):
        raise ValueError('Select a positive numeric fight-zone ID.')
    if same_team and not req.second:
        raise ValueError('Same-team mode needs two reports.')
    if common_bosses_only and (same_team or not req.second):
        raise ValueError('Shared bosses only is available in the two-team comparison.')
    if req.additional and not same_team:
        raise ValueError('Additional reports are available only in same-team modes.')
    if req.second and raid_id is None and not same_team:
        raise ValueError('Match the reports and select a raid zone first.')
    if req.additional:
        progress(f'Loading {len(req.sources)} same-team reports…')
        data = merge_raid_nights(tuple(_load(req, source, progress) for source in req.sources), raid_id)
    else:
        data = _load(req, req.first, progress)
    if req.second and not req.additional:
        second=_load(req,req.second,progress)
        scope = "shared boss attempts only" if common_bosses_only else "all fights in the zone"
        if same_team:
            scope = f'zone {raid_id}' if raid_id is not None else 'all zones'
            progress(f'Stitching same-team logs ({scope}); reconciling the roster and fight IDs…')
        else:
            progress(f'Combining raid zone {raid_id} ({scope}); reconciling fight and actor IDs…')
        data=merge_reports(data,second,raid_id,common_bosses_only=common_bosses_only,same_team=same_team)
        del second
    elif not req.second and raid_id is not None:
        progress(f'Keeping only fights in zone {raid_id}…')
        data=scope_report(data, raid_id)
    merge = data.get('merge') or {}
    if overlaps := merge.get('overlaps'):
        progress(f'Omitted {len(overlaps)} duplicate fight recording(s). See Overlap decisions in both workbooks.')
    if warnings := merge.get('overlap_warnings'):
        progress(f'Flagged {len(warnings)} ambiguous overlap(s). See Overlap review in both workbooks.')
    config=load_config(None)
    progress('Building CLA and RPB workbooks…')
    report=Report(data,config)
    paths=export(report,None,config,req.output,zone_id=raid_id if not req.second else None)
    return tuple(path.resolve() for path in paths)
