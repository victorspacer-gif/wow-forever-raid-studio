"""Launch the bundled TBC pipeline in an isolated Hermes-profile environment."""

import argparse
import os
from pathlib import Path
import subprocess
import sys
import venv


SCRIPT_DIR = Path(__file__).resolve().parent


def profile_home():
    if configured := os.environ.get("HERMES_HOME"):
        return Path(configured).expanduser().resolve()
    for parent in SCRIPT_DIR.parents:
        if parent.name == "skills":
            return parent.parent
    if os.name == "nt" and os.getenv("LOCALAPPDATA"):
        return Path(os.environ["LOCALAPPDATA"]) / "hermes"
    return Path.home() / ".hermes"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", nargs="?", help="Warcraft Logs report URL or 16-character ID")
    standalone = parser.add_mutually_exclusive_group()
    standalone.add_argument("--setup", action="store_true", help="Create the profile-local environment and install dependencies")
    standalone.add_argument("--check", action="store_true", help="Check Python and credential availability without making API calls")
    parser.add_argument("--compare", metavar="REPORT")
    for flag in ("--output-dir", "--cache-dir", "--config"):
        parser.add_argument(flag, type=Path)
    parser.add_argument("--legacy-api", action="store_true")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--refresh", action="store_true")
    mode.add_argument("--offline", action="store_true")
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args()
    if sys.version_info < (3, 11):
        parser.exit(1, "This skill requires Python 3.11 or newer.\n")

    home = profile_home()
    state = home / "tbc-raid-report"
    environment = state / ".venv"
    interpreter = environment / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if args.setup:
        environment.parent.mkdir(parents=True, exist_ok=True)
        if not interpreter.is_file():
            venv.EnvBuilder(with_pip=True).create(environment)
        result = subprocess.run([str(interpreter), "-m", "pip", "install", "-r", str(SCRIPT_DIR / "requirements.txt")])
        return result.returncode
    if not interpreter.is_file():
        parser.exit(1, "Skill environment is missing. Run this launcher with --setup first.\n")

    check = (
        "import os; import openpyxl, requests, dotenv; "
        "dotenv.load_dotenv('.env'); "
        "print('v2 OAuth configured: ' + ('yes' if os.getenv('WCL_CLIENT_ID') and os.getenv('WCL_CLIENT_SECRET') else 'no')); "
        "print('v1 key configured: ' + ('yes' if os.getenv('WCL_API_KEY') else 'no'))"
    )
    if args.check:
        print(f"Hermes profile: {home}", flush=True)
        return subprocess.run([str(interpreter), "-c", check], cwd=home).returncode
    if not args.report:
        parser.error("a report is required for export")
    output = args.output_dir.resolve() if args.output_dir else state / "outputs"
    cache = args.cache_dir.resolve() if args.cache_dir else state / "cache"
    cli = [str(SCRIPT_DIR / "main.py"), args.report, "--output-dir", str(output), "--cache-dir", str(cache)]
    for flag, value in (("--compare", args.compare), ("--config", args.config.resolve() if args.config else None)):
        if value is not None:
            cli.extend((flag, str(value)))
    for flag, enabled in (("--offline", args.offline), ("--refresh", args.refresh), ("--verbose", args.verbose)):
        if enabled:
            cli.append(flag)

    # Select credentials in the child process and keep credential values out of arguments and output.
    entry = (
        "import os, runpy, sys; from dotenv import load_dotenv; "
        "load_dotenv('.env'); sys.path.insert(0, os.path.dirname(sys.argv[1])); "
        "sys.argv = sys.argv[1:]; "
        "legacy = os.getenv('WCL_API_KEY') and not (os.getenv('WCL_CLIENT_ID') and os.getenv('WCL_CLIENT_SECRET')); "
        "sys.argv.extend(['--legacy-api'] if legacy or os.environ.pop('TBC_REPORT_USE_LEGACY', '') == 'yes' else []); "
        "runpy.run_path(sys.argv[0], run_name='__main__')"
    )
    env = os.environ | {"TBC_REPORT_USE_LEGACY": "yes" if args.legacy_api else "no"}
    return subprocess.run([str(interpreter), "-c", entry, *cli], cwd=home, env=env).returncode


if __name__ == "__main__":
    raise SystemExit(main())
