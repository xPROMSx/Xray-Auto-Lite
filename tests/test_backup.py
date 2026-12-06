"""Backup archive integrity and state preservation."""
import hashlib
import io
import json
from pathlib import Path
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch
from contextlib import redirect_stdout

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'assets/lite'))
import backup
import install


class Backup(unittest.TestCase):
    def state(self):
        return {
            'identity': 'xray-auto-lite', 'source_sha': 'a' * 40, 'profile': 'reality+xhttp',
            'block_ru': False, 'enhanced_security': True, 'custom': {'preserved': [1, 2]},
            'clients': [
                {'name': 'Alice', 'uuid': '11111111-1111-4111-8111-111111111111',
                 'enabled': True, 'subscription_token': 'a' * 48},
                {'name': 'Offline', 'uuid': '22222222-2222-4222-8222-222222222222',
                 'enabled': False, 'subscription_token': 'b' * 48}],
            'reality': {'domain': 'r.example.test', 'private_key': 'private', 'public_key': 'public',
                        'short_id': '0123456789abcdef', 'certificate': 'xray-auto-lite-r',
                        'cover': {'template': 'A1', 'indices': [0, 0, 0, 0]}},
            'xhttp': {'domain': 'x.example.test', 'path': '/endpoint_abc-123/',
                      'certificate': 'xray-auto-lite-x',
                      'cover': {'template': 'B2', 'indices': [1, 2, 3, 4]}},
        }

    def write_archive(self, path, state=None, *, duplicate=False, link=False, member_name=None,
                      digest=None, identity='xray-auto-lite'):
        raw = json.dumps(self.state() if state is None else state).encode()
        metadata = {'identity': identity, 'format_version': 1,
                    'created': '2026-01-01T00:00:00+00:00',
                    'state_sha256': digest or hashlib.sha256(raw).hexdigest(),
                    'os_id': 'ubuntu', 'os_version': '24.04', 'arch': 'amd64'}
        with tarfile.open(path, 'w:gz') as archive:
            for name, value in (('meta.json', json.dumps(metadata).encode()), ('state.json', raw)):
                info = tarfile.TarInfo(member_name if name == 'state.json' and member_name else name)
                info.size = len(value)
                if name == 'state.json' and link:
                    info.type = tarfile.SYMTYPE
                    info.linkname = 'meta.json'
                    archive.addfile(info)
                    continue
                archive.addfile(info, io.BytesIO(value))
                if duplicate and name == 'state.json':
                    archive.addfile(info, io.BytesIO(value))

    def test_backup_round_trip_is_private_and_preserves_complete_state(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            state_path = root / 'state.json'
            raw = json.dumps(self.state(), indent=2).encode() + b'\n'
            state_path.write_bytes(raw)
            destination = backup.create_backup(state_path, root / 'backups')
            restored, roles, metadata = backup.read_backup(destination)
            self.assertEqual(restored, self.state())
            self.assertEqual(roles, ['reality', 'xhttp'])
            self.assertEqual(state_path.read_bytes(), raw)
            self.assertEqual(metadata['state_sha256'], hashlib.sha256(raw).hexdigest())
            self.assertEqual((root / 'backups').stat().st_mode & 0o777, 0o700)
            self.assertEqual(destination.stat().st_mode & 0o777, 0o600)
            self.assertEqual(sorted(path.name for path in (root / 'backups').iterdir()), [destination.name])
            with self.assertRaises(FileExistsError):
                backup.create_backup(state_path, root / 'backups')

    def test_archive_rejects_bad_identity_digest_members_and_host(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'backup.tar.gz'
            cases = (
                ({'identity': 'other'}, 'identity or format_version'),
                ({'digest': '0' * 64}, 'SHA256'),
                ({'duplicate': True}, 'exactly meta.json and state.json'),
                ({'link': True}, 'unsupported member'),
                ({'member_name': '../state.json'}, 'exactly meta.json and state.json'),
                ({'member_name': '/state.json'}, 'exactly meta.json and state.json'),
            )
            for kwargs, message in cases:
                with self.subTest(message=message):
                    self.write_archive(path, **kwargs)
                    with self.assertRaisesRegex(ValueError, message):
                        backup.read_backup(path)
            self.write_archive(path)
            with self.assertRaisesRegex(ValueError, 'does not match this host'):
                backup.read_backup(path, 'debian', '13', 'amd64')
            path.write_bytes(path.read_bytes()[:-24])
            with self.assertRaisesRegex(ValueError, 'unreadable'):
                backup.read_backup(path)
            self.write_archive(path)
            path.write_bytes(b'not a gzip archive')
            with self.assertRaisesRegex(ValueError, 'unreadable'):
                backup.read_backup(path)
            with self.assertRaises(ValueError):
                backup.read_backup(path.with_suffix('.missing'))

    def test_state_validation_covers_client_path_and_transport_contracts(self):
        for mutate, message in (
            (lambda state: state['xhttp'].__setitem__('path', '/../bad'), 'XHTTP path'),
            (lambda state: state['clients'][1].__setitem__('subscription_token', 'a' * 48), 'unique'),
            (lambda state: state.__setitem__('profile', 'xhttp'), 'profile'),
            (lambda state: state.__setitem__('enhanced_security', 'yes'), 'enhanced_security'),
        ):
            state = self.state()
            mutate(state)
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                backup.validate_state(state)
        state = self.state()
        state['clients'] = []
        del state['block_ru']
        self.assertEqual(backup.validate_state(state), ['reality', 'xhttp'])

    def test_failed_archive_write_does_not_publish_candidate(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            state = root / 'state.json'
            state.write_text(json.dumps(self.state()))
            directory = root / 'backups'
            with patch.object(backup.tarfile, 'open', side_effect=OSError('write failed')):
                with self.assertRaisesRegex(OSError, 'write failed'):
                    backup.create_backup(state, directory)
            self.assertEqual(list(directory.iterdir()), [])

    def test_restore_cancel_and_legacy_security_prompt_do_not_replace_saved_choice(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'backup.tar.gz'
            state = self.state()
            del state['enhanced_security']
            del state['block_ru']
            self.write_archive(path, state)
            with patch.object(backup, 'os_info', return_value=('ubuntu', '24.04')), \
                 patch.object(backup, 'architecture', return_value='amd64'), \
                 patch('builtins.input', return_value='n'), patch.object(install, 'install') as apply, \
                 redirect_stdout(io.StringIO()):
                backup.restore(path, 'en', 'b' * 40)
            apply.assert_not_called()
            with patch.object(backup, 'os_info', return_value=('ubuntu', '24.04')), \
                 patch.object(backup, 'architecture', return_value='amd64'), \
                 patch('builtins.input', side_effect=['y', 'n']), patch.object(install, 'install') as apply, \
                 redirect_stdout(io.StringIO()):
                backup.restore(path, 'en', 'b' * 40)
            self.assertIs(apply.call_args.kwargs['security'], False)
            self.assertNotIn('enhanced_security', apply.call_args.kwargs['state'])
            self.assertIs(apply.call_args.kwargs['block_ru'], True)
            self.assertEqual(apply.call_args.args[1], 'b' * 40)

            self.write_archive(path)
            with patch.object(backup, 'os_info', return_value=('ubuntu', '24.04')), \
                 patch.object(backup, 'architecture', return_value='amd64'), \
                 patch('builtins.input', side_effect=['y']), patch.object(install, 'install') as apply, \
                 redirect_stdout(io.StringIO()):
                backup.restore(path, 'en', 'b' * 40)
            self.assertIs(apply.call_args.kwargs['security'], True)
            self.assertIs(apply.call_args.kwargs['block_ru'], False)


if __name__ == '__main__':
    unittest.main()
