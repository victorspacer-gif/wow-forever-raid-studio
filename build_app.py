"""Build a windowed WoW Forever Raid Studio executable for the host OS."""
from __future__ import annotations

import argparse
import csv
from dataclasses import dataclass
from importlib import invalidate_caches
from importlib.metadata import PackageNotFoundError, version
from importlib.util import find_spec
import os
from pathlib import Path
import platform
import shutil
import stat
import subprocess
import sys
from tempfile import NamedTemporaryFile
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


ROOT = Path(__file__).resolve().parent
APP_NAME = 'WoW Forever Raid Studio'
SPEC = ROOT / 'RaidStudio.spec'
BUNDLE_RESOURCES = (Path('audit_config.json'), *(Path('data') / name for name in (
    'forever_catalog.json', 'forever_enchants.json', 'legacy_colors.json',
    'legacy_rules.json', 'tbc_catalog.json', 'WoWSims-LICENSE.txt',
)))
REQUIREMENTS = ROOT / 'requirements-build.txt'
RUNTIME_REQUIREMENTS = ROOT / 'exporter' / 'requirements.txt'
MODULES = {'pyinstaller': 'PyInstaller', 'python-dotenv': 'dotenv'}


class BuildError(RuntimeError):
    """A build failure with an actionable diagnostic."""


@dataclass(frozen=True)
class BuildOptions:
    clean: bool = False
    install_deps: bool = False
    upgrade_pip: bool = False
    open_dist: bool = True
    zip_dist: bool = False
    dist_dir: Path = ROOT / 'dist'
    work_dir: Path = ROOT / 'build'


def parse_args(argv: list[str]) -> BuildOptions:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--clean', action='store_true', help='Discard prior Raid Studio build artifacts.')
    parser.add_argument('--install-deps', action='store_true', help='Reinstall build and runtime dependencies.')
    parser.add_argument('--upgrade-pip', action='store_true', help='Upgrade pip before building.')
    parser.add_argument('--no-open', action='store_true', help='Do not open the output folder.')
    parser.add_argument('--zip', dest='zip_dist', action='store_true', help='ZIP the complete standalone bundle.')
    parser.add_argument('--dist-dir', type=Path, default=ROOT / 'dist', help='Distribution output directory.')
    parser.add_argument('--work-dir', type=Path, default=ROOT / 'build', help='PyInstaller working directory.')
    args = parser.parse_args(argv)
    return BuildOptions(args.clean, args.install_deps, args.upgrade_pip, not args.no_open,
                        args.zip_dist, args.dist_dir, args.work_dir)


def check_python() -> None:
    if sys.version_info < (3, 11):
        raise BuildError('Python 3.11 or later is required.')
    try:
        import tkinter

        tkinter.Tcl()  # Load Tcl without requiring a graphical display on the build host.
    except (ImportError, RuntimeError) as exc:
        raise BuildError('Tcl/Tk is unavailable. Install Tkinter for the selected Python interpreter.') from exc
    except tkinter.TclError as exc:
        raise BuildError(f'Tcl/Tk could not load: {exc}') from exc
    print(f'Using Python {sys.version.split()[0]} at {sys.executable}')


def unmet_dependencies() -> list[str]:
    # packaging is itself a PyInstaller dependency and need not exist on the first run.
    try:
        from packaging.requirements import Requirement
    except ImportError:
        return ['packaging (needed by PyInstaller)']

    missing = []
    for path in (REQUIREMENTS, RUNTIME_REQUIREMENTS):
        for raw in path.read_text(encoding='utf-8').splitlines():
            line = raw.partition('#')[0].strip()
            if not line or line.startswith('-r '):
                continue
            req = Requirement(line)
            if req.marker and not req.marker.evaluate():
                continue
            try:
                installed = version(req.name)
            except PackageNotFoundError:
                installed = None
            if not installed or installed not in req.specifier or find_spec(MODULES.get(req.name, req.name)) is None:
                missing.append(str(req))
    return missing


def run_command(args: list[str], action: str, *, capture_output: bool = False) -> subprocess.CompletedProcess[str]:
    try:
        result = subprocess.run(args, cwd=ROOT, check=True, text=True, errors='replace',
                                capture_output=capture_output)
    except subprocess.CalledProcessError as exc:
        detail = (exc.stderr or exc.stdout or '').strip()
        raise BuildError(f'{action} failed (exit {exc.returncode})' + (f': {detail}' if detail else '.')) from exc
    except OSError as exc:
        raise BuildError(f'{action} failed: {exc}') from exc
    return result


def manage_dependencies(options: BuildOptions) -> None:
    missing = unmet_dependencies()
    if not (missing or options.install_deps or options.upgrade_pip):
        print('Build and runtime dependencies are already installed.')
        return
    if missing:
        print('Missing or incompatible dependencies: ' + ', '.join(missing))
    python = [sys.executable, '-m']
    if find_spec('pip') is None:
        run_command([*python, 'ensurepip', '--upgrade'], 'Bootstrapping pip; use a venv with ensurepip enabled')
    if options.upgrade_pip:
        run_command([*python, 'pip', 'install', '--upgrade', 'pip'], 'Upgrading pip')
    if missing or options.install_deps:
        flags = ['--force-reinstall'] if options.install_deps else []
        run_command([*python, 'pip', 'install', *flags, '-r', str(REQUIREMENTS)],
                    'Installing build dependencies in the selected Python; use a dedicated venv if needed')
        invalidate_caches()
        if missing := unmet_dependencies():
            raise BuildError('Dependencies still unavailable after installation: ' + ', '.join(missing))


def show_menu() -> BuildOptions:
    print('\nSelect a build option:')
    print('  [1] Fast build')
    print('  [2] Clean build')
    print('  [3] Clean build + reinstall dependencies')
    print('  [4] Fast build, do not open the output folder')
    choices = {
        '1': BuildOptions(),
        '2': BuildOptions(clean=True),
        '3': BuildOptions(clean=True, install_deps=True),
        '4': BuildOptions(open_dist=False),
    }
    while True:
        choice = input('Enter choice: ').strip()
        if choice in choices:
            return choices[choice]
        print('Please enter 1, 2, 3, or 4.')


def executable_name(host: str) -> str:
    return APP_NAME + ('.exe' if host == 'win32' else '')


def inspect_bundle(bundle: Path, host: str) -> tuple[Path, str, int]:
    exe = bundle / executable_name(host)
    if not exe.is_file() or exe.is_symlink():
        raise BuildError(f'PyInstaller did not produce the expected executable: {exe}')
    with exe.open('rb') as binary:
        header = binary.read(64)
        if host == 'win32':
            kind = 'PE'
            valid = False
            if len(header) == 64 and header.startswith(b'MZ'):
                binary.seek(int.from_bytes(header[60:64], 'little'))
                valid = binary.read(4) == b'PE\0\0'
        elif host == 'darwin':
            kind = 'Mach-O'
            valid = header[:4].hex() in {'feedface', 'cefaedfe', 'feedfacf', 'cffaedfe',
                                        'cafebabe', 'bebafeca', 'cafebabf', 'bfbafeca'}
        else:
            kind = 'ELF'
            valid = len(header) == 64 and header.startswith(b'\x7fELF')
    if not valid:
        raise BuildError(f'Expected a native {kind} executable at {exe}.')
    for relative in BUNDLE_RESOURCES:
        resource = bundle / '_internal' / relative
        if not resource.is_file() or not resource.stat().st_size:
            raise BuildError(f'Missing or empty bundled resource: {resource}')
    if host != 'win32' and not os.access(exe, os.X_OK):
        raise BuildError(f'Bundled file is not executable: {exe}')
    return exe, kind, exe.stat().st_size


def ensure_not_running(host: str) -> None:
    if host != 'win32':
        return
    name = executable_name(host)
    result = run_command(['tasklist.exe', '/FI', f'IMAGENAME eq {name}', '/FO', 'CSV', '/NH'],
                         'Checking running Windows processes', capture_output=True)
    if any(row and row[0].casefold() == name.casefold() for row in csv.reader(result.stdout.splitlines())):
        raise BuildError(f'{name} is currently running. Close it before building.')


def open_output_folder(folder: Path, host: str) -> None:
    try:
        if host == 'win32':
            os.startfile(str(folder))  # Available only on Windows.
            return
        if host != 'darwin' and not (os.environ.get('DISPLAY') or os.environ.get('WAYLAND_DISPLAY')):
            print(f'No graphical desktop detected; output folder: {folder}')
            return
        command = 'open' if host == 'darwin' else 'xdg-open'
        subprocess.Popen([command, str(folder)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError as exc:
        print(f'WARNING: Could not open {folder}: {exc}', file=sys.stderr)


def validate_output_paths(work: Path, bundle: Path, archive: Path) -> None:
    if work.is_relative_to(bundle) or bundle.is_relative_to(work) or archive.is_relative_to(work):
        raise BuildError('Build and distribution output paths overlap. Choose separate output paths.')
    for path in (work, bundle, archive):
        if path.is_symlink() or getattr(path, 'is_junction', lambda: False)():
            raise BuildError(f'Will not overwrite a symlink or directory junction: {path}')
        if ROOT.is_relative_to(path) or path.is_relative_to(ROOT / 'exporter'):
            raise BuildError(f'Output path overlaps project source: {path}')


def clear_previous_build(work: Path, bundle: Path, archive: Path) -> None:
    for path in (work, bundle):
        try:
            shutil.rmtree(path)
        except FileNotFoundError:
            pass
    archive.unlink(missing_ok=True)


def archive_bundle(bundle: Path, target: Path) -> None:
    """Archive a complete onedir distribution without flattening library symlinks."""
    with NamedTemporaryFile(prefix='raid-studio-', suffix='.zip.tmp', dir=target.parent, delete=False) as handle:
        temp = Path(handle.name)
    try:
        base = bundle.resolve()
        with ZipFile(temp, 'w', ZIP_DEFLATED) as archive:
            for item in sorted(bundle.rglob('*')):
                name = item.relative_to(bundle.parent).as_posix()
                if item.is_symlink():
                    link = item.readlink()
                    if link.is_absolute() or not (item.parent / link).resolve().is_relative_to(base):
                        raise BuildError(f'Refusing to archive a symlink outside the bundle: {item}')
                    entry = ZipInfo(name)
                    entry.create_system = 3  # Unix mode bits preserve the link on extraction.
                    entry.external_attr = (stat.S_IFLNK | 0o777) << 16
                    archive.writestr(entry, os.fsencode(link))
                elif item.is_file():
                    archive.write(item, name)
        with ZipFile(temp) as archive:
            if broken := archive.testzip():
                raise BuildError(f'ZIP integrity check failed: {broken}')
        temp.replace(target)
    finally:
        temp.unlink(missing_ok=True)


def run_build(options: BuildOptions) -> None:
    dist_dir = options.dist_dir.resolve()
    work_dir = options.work_dir.resolve()
    bundle = dist_dir / APP_NAME
    archive = dist_dir / f'{APP_NAME}-{platform.system().lower()}-{platform.machine().lower()}.zip'
    work = work_dir / SPEC.stem
    validate_output_paths(work, bundle, archive)
    for path in (ROOT / 'app.py', SPEC, REQUIREMENTS, RUNTIME_REQUIREMENTS,
                 *(ROOT / 'exporter' / item for item in BUNDLE_RESOURCES)):
        if not path.is_file():
            raise BuildError(f'Required source file is missing: {path}')

    print('[1/5] Checking Python and Tcl/Tk...', flush=True)
    check_python()
    print('[2/5] Checking for running instances...', flush=True)
    ensure_not_running(sys.platform)
    print('[3/5] Checking build and runtime dependencies...', flush=True)
    manage_dependencies(options)
    if options.clean:
        print('Removing previous Raid Studio artifacts...', flush=True)
        clear_previous_build(work, bundle, archive)
    print('[4/5] Building executable...', flush=True)
    args = [sys.executable, '-m', 'PyInstaller', '--noconfirm',
            '--workpath', str(work_dir), '--distpath', str(dist_dir)]
    if options.clean:
        args.append('--clean')
    run_command([*args, str(SPEC)], 'Building Raid Studio with PyInstaller')
    print('[5/5] Inspecting executable and bundled resources...', flush=True)
    exe, kind, size = inspect_bundle(bundle, sys.platform)
    print(f'Executable: {exe} ({kind}, {size:,} bytes)')
    print('Keep the entire application folder, including _internal, together.')
    if options.zip_dist:
        archive_bundle(bundle, archive)
        print(f'Distributable ZIP: {archive}')
    if options.open_dist:
        open_output_folder(bundle, sys.platform)


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    try:
        if args:
            options = parse_args(args)
        else:
            options = show_menu() if sys.stdin.isatty() else BuildOptions(open_dist=False)
        run_build(options)
    except (BuildError, OSError, subprocess.CalledProcessError) as exc:
        print(f'ERROR: {exc}', file=sys.stderr)
        return 1
    except (KeyboardInterrupt, EOFError):
        print('\nBuild cancelled.', file=sys.stderr)
        return 130
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
