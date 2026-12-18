"""Download or replay a WoW Forever or TBC report and export CLA and RPB Excel workbooks."""

import argparse
import json
import logging
import os
import tempfile
from pathlib import Path

from dotenv import load_dotenv

from cla_builder import ZONE_ALIASES, build_cla
from report_data import Report
from merge_workbook import add_merge_sheets
from rpb_builder import build_rpb
from tbc_data import GEM_QUALITY, ROLES
from wcl_client import WCLClient, WCLError, ReportRef, read_cache, write_cache
from wcl_v1 import LegacyWCLClient, legacy_death_cache_warning


ROOT = Path(__file__).resolve().parent


def load_config(path):
    def read(source):
        config = json.loads(source.read_text(encoding="utf-8-sig"))
        if not isinstance(config, dict):
            raise ValueError(f"{source} must contain a JSON object.")
        return config

    defaults = read(ROOT / "audit_config.json")
    overrides = read(path) if path else {}
    if unknown := overrides.keys() - defaults.keys():
        raise ValueError(f"Unknown audit settings: {', '.join(sorted(unknown))}.")
    config = defaults | overrides
    for name, type_ in ((name, type(value)) for name, value in defaults.items() if value is not None):
        if type(config[name]) is not type_:
            raise ValueError(f"{name} must be a JSON {type_.__name__}.")
    for name in ("include_players", "exclude_players", "mother_exempt_players", "validation_zones"):
        if not all(isinstance(value, str) and value.strip() for value in config[name]):
            raise ValueError(f"{name} must contain nonempty strings.")
    for name in ("gear_fight_id", "shadow_fight_id"):
        if config[name] is not None and (type(config[name]) is not int or config[name] <= 0):
            raise ValueError(f"{name} must be null or a positive fight ID.")
    config["minimum_gem_quality"] = config["minimum_gem_quality"].casefold()
    if config["minimum_gem_quality"] not in GEM_QUALITY:
        raise ValueError(f"minimum_gem_quality must be one of {', '.join(GEM_QUALITY)}.")
    if any(not isinstance(role, str) or role not in ROLES for role in config["role_overrides"].values()):
        raise ValueError("Role overrides must use Caster, Healer, Physical or Tank.")
    if any(not key.isdecimal() or not isinstance(name, str) for key, name in config["extra_excluded_items"].items()):
        raise ValueError("extra_excluded_items maps numeric item IDs to names.")
    try:
        config["validation_zones"] = list(dict.fromkeys(ZONE_ALIASES[entry.casefold()] for entry in config["validation_zones"]))
    except KeyError as exc:
        raise ValueError(f"Unknown validation zone: {exc.args[0]}.") from exc
    if config["shadow_resistance_target"] < 0 or not config["timeline_zone"].strip():
        raise ValueError("Set a nonnegative shadow resistance target and a nonempty timeline zone.")
    return config


def obtain(ref, options):
    path = options.cache_dir / f"{ref.code}.json"
    if path.is_file() and not options.refresh:
        logging.info("Using %s", path)
        data = read_cache(path, ref)
        if warning := legacy_death_cache_warning(data, '--refresh'):
            logging.warning('%s: %s', ref.code, warning)
        return data
    if options.offline:
        raise WCLError(f"No cached report at {path}. Fetch the report once before using --offline.")
    logging.info("Downloading %s from Warcraft Logs", ref.code)
    connector = (LegacyWCLClient(os.getenv("WCL_API_KEY")) if options.legacy_api else
                 WCLClient(os.getenv("WCL_CLIENT_ID"), os.getenv("WCL_CLIENT_SECRET")))
    with connector as client:
        data = client.fetch(ref)
    write_cache(path, data)
    return data


def export(report, comparison, config, destination, *, zone_id=None):
    if zone_id is not None and (type(zone_id) is not int or zone_id <= 0):
        raise ValueError('Select a positive numeric fight-zone ID.')
    destination.mkdir(parents=True, exist_ok=True)
    suffix = f'{report.code}_Z{zone_id}' if zone_id is not None else report.code
    rpb_path = destination / f"RPB_{suffix}.xlsx"
    cla_path = destination / f"CLA_{suffix}.xlsx"
    with tempfile.TemporaryDirectory(prefix=".tbc-xlsx-", dir=destination) as temporary:
        staging = Path(temporary)
        for filename, workbook in ((rpb_path.name, build_rpb(report)),
                                   (cla_path.name, build_cla(report, config, comparison))):
            try:
                if report.raw.get("merge"):
                    add_merge_sheets(workbook, report.raw["merge"])
                workbook.save(staging / filename)
            finally:
                workbook.close()
        for target in (rpb_path, cla_path):
            (staging / target.name).replace(target)
    return rpb_path, cla_path


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", help="Warcraft Logs report URL or its 16-character ID")
    parser.add_argument("--compare", metavar="REPORT", help="Second report for the fightsBT comparison")
    parser.add_argument("--output-dir", type=Path, default=Path("."), help="Workbook directory (default: current directory)")
    parser.add_argument("--cache-dir", type=Path, default=Path("cache"), help="Response cache directory (default: ./cache)")
    parser.add_argument("--config", type=Path, help="JSON settings that override audit_config.json")
    parser.add_argument("--legacy-api", action="store_true", help="Fetch using a Warcraft Logs v1 key (WCL_API_KEY)")
    cache_mode = parser.add_mutually_exclusive_group()
    cache_mode.add_argument("--refresh", action="store_true", help="Refetch and replace the report cache")
    cache_mode.add_argument("--offline", action="store_true", help="Read the report cache without network access")
    parser.add_argument("-v", "--verbose", action="store_true", help="Show request progress and event counts")
    options = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO if options.verbose else logging.WARNING, format="%(message)s")
    load_dotenv(Path.cwd() / ".env")
    if ROOT != Path.cwd():
        load_dotenv(ROOT / ".env")
    if not options.legacy_api and os.getenv("WCL_API_KEY") and not (
            os.getenv("WCL_CLIENT_ID") and os.getenv("WCL_CLIENT_SECRET")):
        options.legacy_api = True
    try:
        ref = ReportRef.parse(options.report)
        comparison_ref = ReportRef.parse(options.compare) if options.compare else None
        config = load_config(options.config)
        report = Report(obtain(ref, options), config)
        comparison = (report if comparison_ref and comparison_ref.code == ref.code else
                      Report(obtain(comparison_ref, options), config) if comparison_ref else None)
        paths = export(report, comparison, config, options.output_dir)
    except (WCLError, ValueError, OSError) as exc:
        parser.exit(1, f"Error: {exc}\n")
    for path in paths:
        print(path.resolve())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
