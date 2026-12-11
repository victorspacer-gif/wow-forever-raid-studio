"""Workbench operations; no change to environment or persistent credential storage."""
from dataclasses import dataclass, field
from pathlib import Path

from main import export, load_config
from report_data import Report
from report_merge import merge_reports, shared_raids
from wcl_client import FETCH_ALIASES, ReportRef, WCLError, read_cache, write_cache
from wcl_v1 import LegacyWCLClient, normalize_index


@dataclass(frozen=True)
class Request:
    first: ReportRef
    second: ReportRef | None
    key: str = field(repr=False)
    offline: bool
    refresh: bool
    cache: Path
    output: Path

    @property
    def sources(self):
        return (self.first,self.second) if self.second else (self.first,)


def make_request(first,second,key,offline,refresh,cache,output):
    def ref(text):
        x=ReportRef.parse(text.strip())
        return ReportRef(x.code,x.host or 'forever.warcraftlogs.com')
    a,b=ref(first),ref(second) if second.strip() else None
    if b and a.code==b.code:
        raise ValueError('Choose two different report IDs.')
    if offline and refresh:
        raise ValueError('Offline and force refresh cannot both be selected.')
    return Request(a,b,key.strip(),offline,refresh,Path(cache).expanduser(),Path(output).expanduser())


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
        return data
    _require_online(req,ref)
    progress(f'{ref.code}: downloading report events. Large logs can take several minutes.')
    with LegacyWCLClient(req.key) as client:
        data=client.fetch(ref)
    write_cache(_cache(req,ref),data)
    progress(f'{ref.code}: download complete; cache saved.')
    return data


def inspect_pair(req,progress=lambda _:None):
    if not req.second:
        raise ValueError('Enter the report IDs for both teams.')
    a,b=(_peek(req,r,progress) for r in req.sources)
    matches=shared_raids(a,b)
    if not matches:
        raise ValueError('No matching numeric fight-zone ID with boss pulls in both reports.')
    return matches,tuple(dict(title=raw['metadata']['title'],zone=(raw['metadata'].get('zone') or {}).get('id'))
                         for raw in (a,b))


def generate(req, raid_id=None, progress=lambda _:None, *, common_bosses_only=False):
    if req.second and raid_id is None:
        raise ValueError('Match the reports and select a raid zone first.')
    if not req.second and raid_id is not None:
        raise ValueError('Select two reports to combine a raid.')
    data=_load(req,req.first,progress)
    if req.second:
        second=_load(req,req.second,progress)
        scope = "shared boss attempts only" if common_bosses_only else "all fights in the zone"
        progress(f'Combining raid zone {raid_id} ({scope}); reconciling fight and actor IDs…')
        data=merge_reports(data,second,raid_id,common_bosses_only=common_bosses_only)
        del second
    config=load_config(None)
    progress('Building CLA and RPB workbooks…')
    report=Report(data,config)
    paths=export(report,None,config,req.output)
    return tuple(path.resolve() for path in paths)
