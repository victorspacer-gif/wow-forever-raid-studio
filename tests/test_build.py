"""Tests for the executable builder; no compiler, network, or desktop needed."""
import contextlib
from importlib.util import find_spec
import io
import os
from pathlib import Path
import runpy
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from zipfile import ZipFile


class BuildOptionsTests(unittest.TestCase):
    def test_help_documents_automation_flags(self):
        script = Path(__file__).resolve().parents[1] / 'build_app.py'
        result = subprocess.run([sys.executable, str(script), '--help'],
                                check=True, capture_output=True, text=True)
        for option in ('--clean', '--install-deps', '--upgrade-pip', '--no-open', '--zip'):
            self.assertIn(option, result.stdout)

    def test_menu_offers_four_presets(self):
        import build_app
        expected = {
            '1': (False, False, True),
            '2': (True, False, True),
            '3': (True, True, True),
            '4': (False, False, False),
        }
        for choice, settings in expected.items():
            with self.subTest(choice=choice), patch('builtins.input', side_effect=['x', choice]):
                with contextlib.redirect_stdout(io.StringIO()) as out:
                    options = build_app.show_menu()
                self.assertEqual((options.clean, options.install_deps, options.open_dist), settings)
                self.assertIn('Please enter 1, 2, 3, or 4', out.getvalue())

    def test_cli_flags_can_be_combined(self):
        import build_app
        options = build_app.parse_args([
            '--clean', '--install-deps', '--upgrade-pip', '--no-open', '--zip',
            '--dist-dir', 'my dist', '--work-dir', 'my work',
        ])
        self.assertTrue(options.clean and options.install_deps and options.upgrade_pip)
        self.assertTrue(options.zip_dist)
        self.assertFalse(options.open_dist)
        self.assertEqual(options.dist_dir, Path('my dist'))
        self.assertEqual(options.work_dir, Path('my work'))


class DependencyTests(unittest.TestCase):
    @unittest.skipUnless(find_spec('packaging'), 'requires packaging, installed with PyInstaller')
    def test_missing_modules_and_incompatible_versions_trigger_install(self):
        import build_app
        with patch.object(build_app, 'find_spec', side_effect=lambda name: None if name == 'openpyxl' else object()), \
             patch.object(build_app, 'version', side_effect=lambda name: '0.1' if name == 'requests' else '3.1'):
            missing = build_app.unmet_dependencies()
        self.assertTrue(any('openpyxl' in item for item in missing))
        self.assertTrue(any('requests' in item for item in missing))

    def test_present_dependencies_do_not_invoke_pip(self):
        import build_app
        with patch.object(build_app, 'unmet_dependencies', return_value=[]), \
             patch.object(build_app, 'run_command') as run, contextlib.redirect_stdout(io.StringIO()):
            build_app.manage_dependencies(build_app.BuildOptions())
        run.assert_not_called()

    def test_missing_pip_is_bootstrapped_before_upgrade_and_reinstall(self):
        import build_app
        with patch.object(build_app, 'unmet_dependencies', side_effect=[['PyInstaller'], []]), \
             patch.object(build_app, 'find_spec', return_value=None), \
             patch.object(build_app, 'run_command') as run, contextlib.redirect_stdout(io.StringIO()):
            build_app.manage_dependencies(build_app.BuildOptions(install_deps=True, upgrade_pip=True))
        commands = [call.args[0][2:] for call in run.call_args_list]
        self.assertEqual(commands[0], ['ensurepip', '--upgrade'])
        self.assertEqual(commands[1], ['pip', 'install', '--upgrade', 'pip'])
        self.assertEqual(commands[2], ['pip', 'install', '--force-reinstall', '-r', str(build_app.REQUIREMENTS)])

    def test_windows_launcher_prefers_activated_virtualenv(self):
        import build_app
        source = (build_app.ROOT / 'build.bat').read_text(encoding='ascii')
        self.assertIn('if not defined VIRTUAL_ENV goto probe_launcher', source)
        self.assertLess(source.index(r'"%VIRTUAL_ENV%\Scripts\python.exe" -c'), source.index('py -3 -c'))
        self.assertIn(r'"%VIRTUAL_ENV%\Scripts\python.exe" "%~dp0build_app.py" %*', source)

    def test_windows_launcher_has_python_fallback_and_forwards_arguments(self):
        import build_app
        batch = build_app.ROOT / 'build.bat'
        self.assertTrue(batch.is_file())
        source = batch.read_text(encoding='ascii')
        self.assertIn('py -3 "%~dp0build_app.py" %*', source)
        self.assertIn('python "%~dp0build_app.py" %*', source)


class BundleTests(unittest.TestCase):
    def test_spec_is_windowed_onedir_with_only_public_resources(self):
        import build_app
        calls = {}

        def record(name):
            def invoke(*args, **kwargs):
                calls[name] = (args, kwargs)
                return SimpleNamespace(pure=[], scripts=[], binaries=[], datas=[])
            return invoke

        spec = build_app.ROOT / 'RaidStudio.spec'
        self.assertTrue(spec.is_file())
        runpy.run_path(str(spec), init_globals={
            'SPECPATH': str(spec.parent),
            **{name: record(name) for name in ('Analysis', 'EXE', 'PYZ', 'COLLECT')},
        })
        source, analysis = calls['Analysis']
        self.assertEqual([Path(p).name for p in source[0]], ['app.py'])
        self.assertFalse(calls['EXE'][1]['console'])
        self.assertTrue(calls['EXE'][1]['exclude_binaries'])
        self.assertEqual(calls['COLLECT'][1]['name'], build_app.APP_NAME)
        datas = {(Path(file).name, dest) for file, dest in analysis['datas']}
        self.assertEqual(datas, {
            ('audit_config.json', '.'), ('forever_catalog.json', 'data'), ('forever_enchants.json', 'data'),
            ('legacy_colors.json', 'data'), ('legacy_rules.json', 'data'), ('tbc_catalog.json', 'data'),
            ('WoWSims-LICENSE.txt', 'data'),
        })

    def test_inspection_rejects_invalid_binary(self):
        import build_app
        with TemporaryDirectory() as temp:
            directory = Path(temp)
            exe = directory / build_app.executable_name('linux')
            exe.write_bytes(b'not an ELF executable')
            exe.chmod(0o755)
            with self.assertRaisesRegex(build_app.BuildError, 'ELF'):
                build_app.inspect_bundle(directory, 'linux')

    def test_inspection_rejects_missing_bundled_license(self):
        import build_app
        with TemporaryDirectory() as temp:
            directory = Path(temp)
            exe = directory / build_app.executable_name('linux')
            exe.write_bytes(b'\x7fELF' + b'\x00' * 60)
            exe.chmod(0o755)
            for relative in build_app.BUNDLE_RESOURCES:
                resource = directory / '_internal' / relative
                if resource.name != 'WoWSims-LICENSE.txt':
                    resource.parent.mkdir(parents=True, exist_ok=True)
                    resource.write_bytes(b'content')
            with self.assertRaisesRegex(build_app.BuildError, 'WoWSims-LICENSE.txt'):
                build_app.inspect_bundle(directory, 'linux')


class BuildFilesystemTests(unittest.TestCase):
    def test_clean_removes_only_application_artifacts(self):
        import build_app
        with TemporaryDirectory() as temp:
            root = Path(temp)
            work, bundle, archive = (root / name for name in ('work app', 'dist app', 'app.zip'))
            for directory in (work, bundle):
                directory.mkdir()
                (directory / 'stale').touch()
            unrelated = root / 'release.zip'
            for file in (archive, unrelated):
                file.touch()
            build_app.clear_previous_build(work, bundle, archive)
            self.assertEqual(list(root.iterdir()), [unrelated])

    def test_build_rejects_overlapping_work_and_dist(self):
        import build_app
        with TemporaryDirectory() as temp:
            dist = Path(temp)
            bundle = dist / build_app.APP_NAME
            unrelated = bundle / 'unrelated.txt'
            bundle.mkdir()
            unrelated.touch()
            options = build_app.BuildOptions(clean=True, dist_dir=dist, work_dir=bundle)
            with (contextlib.redirect_stdout(io.StringIO()),
                  patch.object(build_app, 'run_command', side_effect=AssertionError('command ran before path validation')),
                  self.assertRaisesRegex(build_app.BuildError, 'overlap')):
                build_app.run_build(options)
            self.assertTrue(unrelated.exists())

    def test_distribution_zip_keeps_the_whole_onedir_layout(self):
        import build_app
        with TemporaryDirectory() as temp:
            root = Path(temp)
            bundle = root / 'App with spaces'
            lib = bundle / '_internal' / 'libpython.so'
            lib.parent.mkdir(parents=True)
            lib.write_bytes(b'library')
            executable = bundle / 'App with spaces'
            executable.write_bytes(b'executable')
            executable.chmod(0o755)
            (root / '.env').write_text('DO_NOT_BUNDLE=1')
            target = root / 'bundle.zip'
            build_app.archive_bundle(bundle, target)
            with ZipFile(target) as zipped:
                self.assertIsNone(zipped.testzip())
                self.assertEqual(set(zipped.namelist()), {
                    'App with spaces/App with spaces', 'App with spaces/_internal/libpython.so',
                })
                if os.name == 'posix':
                    mode = zipped.getinfo('App with spaces/App with spaces').external_attr >> 16
                    self.assertTrue(mode & stat.S_IXUSR)

    @unittest.skipUnless(os.name == 'posix', 'POSIX bundle links')
    def test_distribution_zip_preserves_relative_library_links(self):
        import build_app
        with TemporaryDirectory() as temp:
            root = Path(temp)
            bundle = root / 'App'
            bundle.mkdir()
            (bundle / 'real.so').touch()
            (bundle / 'alias.so').symlink_to('real.so')
            target = root / 'bundle.zip'
            build_app.archive_bundle(bundle, target)
            with ZipFile(target) as zipped:
                entry = zipped.getinfo('App/alias.so')
                self.assertTrue(stat.S_ISLNK(entry.external_attr >> 16))
                self.assertEqual(zipped.read(entry), b'real.so')

    @unittest.skipUnless(os.name == 'posix', 'POSIX bundle links')
    def test_distribution_zip_rejects_escaping_link_before_replacing_existing_zip(self):
        import build_app
        with TemporaryDirectory() as temp:
            root = Path(temp)
            bundle = root / 'App'
            bundle.mkdir()
            (bundle / 'outside.so').symlink_to('../outside.so')
            target = root / 'bundle.zip'
            target.write_bytes(b'previous archive')
            with self.assertRaisesRegex(build_app.BuildError, 'outside the bundle'):
                build_app.archive_bundle(bundle, target)
            self.assertEqual(target.read_bytes(), b'previous archive')
            self.assertEqual(set(root.iterdir()), {bundle, target})


class PlatformTests(unittest.TestCase):
    def test_windows_guard_rejects_exact_process_case_insensitively(self):
        import build_app
        with patch.object(build_app, 'run_command', return_value=SimpleNamespace(stdout=(
            '"wow forever raid studio.EXE","123","Console","1","11,000 K"\n'
        ))) as run:
            with self.assertRaisesRegex(build_app.BuildError, 'currently running'):
                build_app.ensure_not_running('win32')
        self.assertIn('IMAGENAME eq ' + build_app.APP_NAME + '.exe', run.call_args.args[0])

    def test_windows_guard_accepts_a_nonmatching_process(self):
        import build_app
        with patch.object(build_app, 'run_command', return_value=SimpleNamespace(stdout=(
            f'"other {build_app.APP_NAME}.exe","123","Console","1","11,000 K"\n'
        ))):
            build_app.ensure_not_running('win32')

    def test_linux_guard_does_not_run_windows_tasklist(self):
        import build_app
        with patch.object(build_app, 'run_command') as run:
            build_app.ensure_not_running('linux')
        run.assert_not_called()

    def test_headless_linux_folder_open_does_not_start_desktop_command(self):
        import build_app
        with patch.dict(os.environ, {}, clear=True), patch.object(subprocess, 'Popen') as start:
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                build_app.open_output_folder(Path('dist'), 'linux')
        start.assert_not_called()

    def test_windows_folder_opener_failure_does_not_discard_a_valid_build(self):
        import build_app
        with patch.object(os, 'startfile', side_effect=OSError('no shell'), create=True):
            with contextlib.redirect_stderr(io.StringIO()) as err:
                build_app.open_output_folder(Path('dist'), 'win32')
        self.assertIn('Could not open', err.getvalue())


if __name__ == '__main__':
    unittest.main()
