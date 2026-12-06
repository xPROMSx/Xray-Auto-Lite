"""Version automation accepts newer published numeric releases with a verified asset identity."""
import copy
import json
import os
import shutil
import subprocess
import tempfile
import textwrap
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import xray_pin


class XrayPin(unittest.TestCase):
    source = "VERSION = 'v26.9.9'\nARCHIVE = 'Xray-linux-64.zip'\nSHA256 = '" + 'a' * 64 + "'\n"
    release = {
        'tag_name': 'v26.10.1', 'draft': False, 'prerelease': False,
        'assets': [{'name': 'Xray-linux-64.zip', 'state': 'uploaded', 'digest': 'sha256:' + 'b' * 64}],
    }

    def test_newer_release_changes_only_the_two_pins(self):
        pin = xray_pin.candidate(self.source, [self.release])
        self.assertEqual(pin, {'version': 'v26.10.1', 'sha256': 'b' * 64})
        updated = xray_pin.replace_pin(self.source, pin)
        self.assertEqual(updated, self.source.replace('v26.9.9', 'v26.10.1').replace('a' * 64, 'b' * 64))
        self.assertEqual(xray_pin.previous_pin(updated, self.source), xray_pin.read_pin(self.source))

    def test_same_or_older_version_never_requests_ci(self):
        for tag in ('v26.9.9', 'v26.8.29'):
            self.assertIsNone(xray_pin.candidate(self.source, [{**self.release, 'tag_name': tag}]))
        self.assertIsNone(xray_pin.previous_pin(self.source, self.source))

    def test_newest_numeric_release_includes_prereleases(self):
        releases = [
            {**self.release, 'tag_name': 'v26.10.2', 'prerelease': True},
            {**self.release, 'tag_name': 'v26.10.1'},
            {**self.release, 'tag_name': 'v26.9.30'},
            {**self.release, 'tag_name': 'v26.10.10', 'prerelease': True},
            {**self.release, 'tag_name': 'v27.1.1', 'draft': True},
            {**self.release, 'tag_name': 'nightly'},
            {**self.release, 'tag_name': 'v27.1.1-rc1'},
            {**self.release, 'tag_name': 'v27.1.1;echo invalid'},
        ]
        self.assertEqual(xray_pin.candidate(self.source, releases),
                         {'version': 'v26.10.10', 'sha256': 'b' * 64})
        self.assertIsNone(xray_pin.candidate(self.source, releases[4:]))

    def test_missing_invalid_or_duplicate_archive_digest_cannot_change_pin(self):
        for change in ({'digest': None}, {'digest': 'sha256:' + 'f' * 63},
                       {'name': 'Xray-linux-arm64-v8a.zip'}, {'state': 'new'}):
            release = copy.deepcopy(self.release)
            release['assets'][0].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                xray_pin.candidate(self.source, [self.release, {**release, 'tag_name': 'v26.10.2'}])
        with self.assertRaises(ValueError):
            xray_pin.candidate(self.source, [{**self.release, 'assets': self.release['assets'] * 2}])

    def test_workflow_creates_and_resumes_one_candidate_without_retesting(self):
        root = Path(__file__).resolve().parents[1]
        workflow = (root / '.github/workflows/check-xray.yml').read_text()
        command = textwrap.dedent(workflow.split('        run: |\n', 1)[1])
        with tempfile.TemporaryDirectory() as folder:
            temp = Path(folder)
            remote = temp / 'remote.git'
            fixture = temp / 'fixture'
            fixture.mkdir()

            def git(cwd, *args):
                return subprocess.check_output(['git', *args], cwd=cwd, stderr=subprocess.PIPE).decode().strip()

            git(temp, 'init', '-q', '--bare', '--initial-branch=main', str(remote))
            git(fixture, 'init', '-q', '--initial-branch=main')
            git(fixture, 'config', 'user.name', 'test')
            git(fixture, 'config', 'user.email', 'test@example.invalid')
            for name in ('tools/xray_pin.py', 'tests/ci_git_identity.py'):
                path = fixture / name
                path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(root / name, path)
            pin = fixture / xray_pin.PIN
            pin.parent.mkdir(parents=True)
            pin.write_text(self.source)
            git(fixture, 'add', '.')
            git(fixture, 'commit', '-qm', 'fixture')
            base = git(fixture, 'rev-parse', 'HEAD')
            git(fixture, 'push', str(remote), 'main')
            bin_dir = temp / 'bin'
            bin_dir.mkdir()
            gh = bin_dir / 'gh'
            gh.write_text("""#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
args = sys.argv[1:]
fixture = Path(os.environ['FIXTURE'])
pr, run = fixture / 'pr', fixture / 'run'
if args == ['api', '--paginate', 'repos/XTLS/Xray-core/releases?per_page=100']:
    release = json.loads(os.environ['RELEASE'])
    print(json.dumps([{**release, 'tag_name': 'nightly'}, {**release, 'tag_name': 'v27.1.1', 'draft': True}]))
    print(json.dumps([{**release, 'prerelease': True}]))
elif args[0] == 'api' and args[1].endswith('/branches/main'):
    print(os.environ['BASE'])
elif args[:2] == ['pr', 'list']:
    print(json.dumps([{'number': 1, 'state': pr.read_text()}] if pr.exists() else []))
elif args[:2] == ['pr', 'create']:
    if os.environ.get('FAIL_CREATE'):
        sys.exit(1)
    pr.write_text('OPEN')
elif args[:2] == ['run', 'list']:
    print(int(run.exists()))
elif args[:2] == ['workflow', 'run']:
    assert args[-2:] == ['-f', 'base_sha=' + os.environ['BASE']]
    assert args[args.index('--ref') + 1] == 'auto/xray-v26.10.1'
    run.write_text('dispatched')
else:
    sys.exit('Unexpected gh command')
""")
            gh.chmod(0o755)

            def execute(release, fail=False):
                checkout = Path(tempfile.mkdtemp(dir=temp))
                git(checkout, 'clone', '-q', str(remote), '.')
                env = {**os.environ, 'PATH': str(bin_dir) + ':' + os.environ['PATH'],
                       'FIXTURE': str(temp), 'BASE': base, 'RELEASE': json.dumps(release),
                       'GITHUB_REPOSITORY': 'xPROMSx/Xray-Auto-Lite'}
                if fail:
                    env['FAIL_CREATE'] = '1'
                return subprocess.run(['bash', '-c', command], cwd=checkout, env=env,
                                      capture_output=True, text=True, timeout=30)

            branch = 'refs/heads/auto/xray-v26.10.1'
            result = execute({**self.release, 'tag_name': 'v26.9.9'})
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(git(fixture, 'ls-remote', str(remote), branch), '')
            result = execute(self.release, fail=True)
            self.assertNotEqual(result.returncode, 0)
            candidate = git(fixture, 'ls-remote', str(remote), branch).split()[0]
            self.assertFalse((temp / 'run').exists())
            result = execute(self.release)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertTrue((temp / 'run').exists())
            self.assertEqual(git(fixture, 'ls-remote', str(remote), branch).split()[0], candidate)
            result = execute(self.release)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn('CI already requested', result.stdout)
            (temp / 'pr').write_text('CLOSED')
            result = execute(self.release)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn('already reviewed: CLOSED', result.stdout)
            self.assertEqual(git(fixture, 'ls-remote', str(remote), 'refs/heads/main').split()[0], base)

    def test_fresh_expected_pin_is_generated_from_source_not_installed_modules(self):
        root = Path(__file__).resolve().parents[1]
        expected = xray_pin.read_pin((root / xray_pin.PIN).read_text())
        actual = json.loads(subprocess.check_output(
            [sys.executable, str(root / 'tools/xray_pin.py'), 'current'], cwd=root))
        self.assertEqual(actual, expected)
        runner = (root / 'tests/fresh/run.sh').read_text()
        probe = (root / 'tests/fresh/probe.py').read_text()
        self.assertIn('python3 tools/xray_pin.py current > "$work/expected-xray.json"', runner)
        self.assertIn('cp "$work/expected-xray.json" "$root/root/lite/expected-xray.json"', runner)
        self.assertIn("Path('/root/lite/expected-xray.json')", probe)
        self.assertNotIn('from install import VERSION', probe)
