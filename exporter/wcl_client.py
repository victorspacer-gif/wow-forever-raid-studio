"""Warcraft Logs GraphQL transport and replayable report cache."""

import json
import logging
import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from time import monotonic
from urllib.parse import urlsplit

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry


TOKEN_URL = "https://www.warcraftlogs.com/oauth/token"
HOSTS = {
    "fresh.warcraftlogs.com", "classic.warcraftlogs.com", "vanilla.warcraftlogs.com",
    "sod.warcraftlogs.com", "www.warcraftlogs.com", "forever.warcraftlogs.com",
}
TBC_HOSTS = ("fresh.warcraftlogs.com", "classic.warcraftlogs.com")
# Provenance host -> host that actually serves the API. The v1 key is rejected
# (HTTP 401) on forever.warcraftlogs.com, which still serves report data through
# the fresh subdomain, so record the real host but fetch from the alias.
FETCH_ALIASES = {"forever.warcraftlogs.com": "fresh.warcraftlogs.com"}
CACHE_VERSION = 2
REPORT_QUERY = """
query ReportIndex($code: String!) {
  reportData { report(code: $code) {
    code title startTime endTime revision zone { id name }
    masterData { gameVersion logVersion lang actors { id gameID name type subType petOwner server }
      abilities { gameID name type } }
    fights { id name encounterID originalEncounterID startTime endTime kill
      gameZone { id name } friendlyPlayers friendlySpecs enemyPlayers
      enemyNPCs { id gameID instanceCount } }
  } }
}
"""
SUMMARY_QUERY = """
query ReportSummary($code: String!, $end: Float!) {
  reportData { report(code: $code) {
    playerDetails(startTime: 0, endTime: $end, includeCombatantInfo: true)
    damageActivity: table(dataType: DamageDone, startTime: 0, endTime: $end)
    healingActivity: table(dataType: Healing, startTime: 0, endTime: $end)
  } }
}
"""
EVENTS_QUERY = """
query ReportEvents($code: String!, $start: Float!, $end: Float!, $type: EventDataType!,
                   $hostility: HostilityType, $filter: String, $includeResources: Boolean!) {
  reportData { report(code: $code) {
    events(startTime: $start, endTime: $end, dataType: $type, hostilityType: $hostility,
           filterExpression: $filter, limit: 10000, useAbilityIDs: true, useActorIDs: true,
           includeResources: $includeResources) {
      data nextPageTimestamp
    }
  } }
}
"""
EVENT_STREAMS = {
    "combatants": ("CombatantInfo", "Friendlies", None),
    "casts": ("Casts", "Friendlies", None),
    "buffs": ("Buffs", "Friendlies", None),
    "debuffs": ("Debuffs", "Friendlies", None),
    "enemy_debuffs": ("Debuffs", "Enemies", None),
    "damage_done": ("DamageDone", "Friendlies", None),
    "damage_taken": ("DamageTaken", "Friendlies", None),
    "healing": ("Healing", "Friendlies", None),
    "interrupts": ("Interrupts", "Friendlies", None),
    "deaths": ("Deaths", "Friendlies", None),
    "enemy_deaths": ("Deaths", "Enemies", None),
    "extras": ("All", None, 'type = "extraattacks" or type = "absorbed"'),
    "resources": ("Resources", "Friendlies", None),
}


class WCLError(Exception):
    pass


class ReportMissing(WCLError):
    pass


@dataclass(frozen=True)
class ReportRef:
    code: str
    host: str | None = None
    strict_host: bool = True

    @classmethod
    def parse(cls, value):
        value = value.strip()
        if re.fullmatch(r"[A-Za-z0-9]{16}", value):
            return cls(value)
        url = urlsplit(value if "://" in value else f"https://{value}")
        host = url.hostname
        parts = url.path.strip("/").split("/")
        if (url.scheme not in {"https", "http"} or not host
                or not (host == "warcraftlogs.com" or host.endswith(".warcraftlogs.com"))
                or len(parts) < 2 or parts[0] != "reports"
                or not re.fullmatch(r"[A-Za-z0-9]{16}", parts[1])):
            raise ValueError("Provide a 16-character Warcraft Logs report ID or a Warcraft Logs report URL.")
        host = next((entry for entry in sorted(HOSTS) if host == entry or host.endswith("." + entry)), None)
        return cls(parts[1], host)


class WCLClient:
    def __init__(self, client_id, client_secret):
        if not client_id or not client_secret:
            raise WCLError("Set WCL_CLIENT_ID and WCL_CLIENT_SECRET in the environment or local .env file.")
        self.credentials = (client_id, client_secret)
        self.token = ""
        self.expires_at = 0
        self.session = requests.Session()
        retry = Retry(total=4, allowed_methods={"POST"}, status_forcelist=(429, 500, 502, 503, 504),
                      backoff_factor=1, respect_retry_after_header=True, retry_after_max=90,
                      raise_on_status=False)
        self.session.mount("https://", HTTPAdapter(max_retries=retry))

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.session.close()

    def post(self, url, **kwargs):
        try:
            return self.session.post(url, timeout=(15, 120), allow_redirects=False, **kwargs)
        except requests.RequestException as exc:
            raise WCLError(f"Network error contacting {urlsplit(url).hostname}: {type(exc).__name__}.") from exc

    def access_token(self):
        if monotonic() >= self.expires_at:
            response = self.post(TOKEN_URL, data={"grant_type": "client_credentials"}, auth=self.credentials)
            if not response.ok:
                raise WCLError(f"Warcraft Logs OAuth failed (HTTP {response.status_code}). Check the client credentials.")
            try:
                data = response.json()
                self.token = data["access_token"]
                self.expires_at = monotonic() + max(1, int(data.get("expires_in", 3600)) - 60)
            except (ValueError, KeyError, TypeError) as exc:
                raise WCLError("Warcraft Logs returned an invalid OAuth response.") from exc
        return self.token

    def query(self, host, query, variables):
        endpoint = f"https://{host}/api/v2/client"
        for _ in range(2):
            response = self.post(endpoint, json={"query": query, "variables": variables},
                                 headers={"Authorization": f"Bearer {self.access_token()}"})
            if response.status_code != 401:
                break
            self.expires_at = 0
        if response.status_code == 429:
            raise WCLError("Warcraft Logs rate limit reached. Retry after the API quota resets.")
        if response.status_code == 404:
            raise ReportMissing(f"Report or API endpoint unavailable on {host}.")
        if response.status_code == 403:
            raise WCLError(f"{host} denied access (HTTP 403). Client Credentials can read public and accessible unlisted reports.")
        try:
            payload = response.json()
        except ValueError as exc:
            raise WCLError(f"{host} returned a non-JSON API response (HTTP {response.status_code}).") from exc
        if not isinstance(payload, dict):
            raise WCLError(f"{host} returned an invalid GraphQL response.")
        if payload.get("errors"):
            message = ". ".join(error.get("message", "Unknown GraphQL error") for error in payload["errors"])
            if re.search(r"no report|report (?:does not exist|not found)|could not find (?:the |a )?report", message, re.I):
                raise ReportMissing(message)
            raise WCLError(f"Warcraft Logs GraphQL error on {host}: {message}")
        if not response.ok:
            raise WCLError(f"Warcraft Logs API failed on {host} (HTTP {response.status_code}).")
        report = ((payload.get("data") or {}).get("reportData") or {}).get("report")
        if report is None:
            raise ReportMissing(f"Report {variables['code']} is unavailable on {host}.")
        return report

    def pages(self, host, code, end, kind, hostility, expression):
        start = 0
        while True:
            page = self.query(host, EVENTS_QUERY, {
                "code": code, "start": start, "end": end, "type": kind,
                "hostility": hostility, "filter": expression,
                "includeResources": kind in {"Casts", "Resources"},
            }).get("events")
            if not isinstance(page, dict) or not isinstance(page.get("data"), list):
                raise WCLError(f"Warcraft Logs returned an invalid {kind} event page.")
            yield page
            cursor = page.get("nextPageTimestamp")
            if cursor is None:
                return
            if not isinstance(cursor, (int, float)) or not start < cursor <= end:
                raise WCLError(f"Warcraft Logs returned a non-advancing or out-of-range {kind} cursor.")
            start = cursor

    def fetch(self, ref):
        hosts = (ref.host,) if ref.host else TBC_HOSTS
        for host in hosts:
            try:
                metadata = self.query(FETCH_ALIASES.get(host, host), REPORT_QUERY, {"code": ref.code})
                break
            except ReportMissing:
                continue
        else:
            raise ReportMissing(f"Report {ref.code} is unavailable on {', '.join(hosts)}. Check its URL and visibility.")
        api_host = FETCH_ALIASES.get(host, host)
        end = max(0, metadata["endTime"] - metadata["startTime"],
                  *(fight["endTime"] for fight in metadata.get("fights") or []))
        summary = self.query(api_host, SUMMARY_QUERY, {"code": ref.code, "end": end})
        streams = {}
        for name, options in EVENT_STREAMS.items():
            streams[name] = list(self.pages(api_host, ref.code, end, *options))
            logging.info("%s: %s events", name, sum(len(page["data"]) for page in streams[name]))
        return {"version": CACHE_VERSION, "host": ref.host or host, "metadata": metadata,
                "summary": summary, "streams": streams}


def read_cache(path, ref):
    try:
        with path.open(encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError) as exc:
        raise WCLError(f"Cannot read cache {path}: {exc}. Use --refresh to fetch it again.") from exc
    metadata = data.get("metadata") if isinstance(data, dict) else None
    streams = data.get("streams") if isinstance(data, dict) else None
    if (not isinstance(data, dict) or data.get("version") != CACHE_VERSION
            or not isinstance(metadata, dict) or metadata.get("code") != ref.code
            or not {"title", "startTime", "endTime"} <= metadata.keys()
            or data.get("host") not in HOSTS or not isinstance(streams, dict)
            or not EVENT_STREAMS.keys() <= streams.keys()):
        raise WCLError(f"Cache {path} is incompatible. Use --refresh to fetch it again.")
    for kind in EVENT_STREAMS:
        pages = streams[kind]
        if (not isinstance(pages, list) or not pages
                or any(not isinstance(page, dict) or not isinstance(page.get("data"), list) for page in pages)
                or pages[-1].get("nextPageTimestamp") is not None):
            raise WCLError(f"Cache {path} has incomplete {kind} events. Use --refresh to fetch it again.")
    if ref.strict_host and ref.host and ref.host != data['host']:
        version = (metadata.get('masterData') or {}).get('gameVersion')
        # The Forever transport alias is valid only with positive Forever provenance.
        cached_alias = version == 7 and FETCH_ALIASES.get(ref.host) == data['host']
        if not cached_alias:
            raise WCLError(f'Cache {path} came from a different Warcraft Logs host. Use --refresh or the original URL.')
    # These fields belong to a validated export operation, never an upstream cache.
    for derived in ("zone_scope", "aura_breaks", "merge"):
        data.pop(derived, None)
    return data


def write_cache(path: Path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, encoding="utf-8", delete=False) as handle:
            temp = Path(handle.name)
            json.dump(data, handle, ensure_ascii=False, separators=(",", ":"))
        os.replace(temp, path)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)
