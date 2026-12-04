#!/usr/bin/env python3
"""Exercise the exact remote reuse checker without mounting or reading host fstab."""
import io
import stat
import subprocess
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import mock_open, patch, MagicMock

SOURCE = (Path(__file__).resolve().parents[2] / 'scripts/devkit.sh').read_text()
PROGRAM = SOURCE.split("<<'KERRIGAN_REUSE' || reuse_status=$?\n", 1)[1].split('\nKERRIGAN_REUSE', 1)[0]
EXPECTED = '10.77.0.1:/opt/sima/workspace'
ENTRY = EXPECTED + ' /workspace nfs4 vers=4.1,x-systemd.automount 0 0'
FSTAB = '# kerrigan-sdk:sdk-test\n' + ENTRY + '\n'
MOUNT = '/workspace ' + EXPECTED + ' nfs4\n'


class Reuse(unittest.TestCase):
    def check(self, *, fstab=FSTAB, mount=MOUNT, uid=0, mode=0o644,
              mount_code=0, probe_code=0, stat_error=None, findmnt_error=None,
              probe_timeout=False, unkillable=False, read_error=None, file_type=stat.S_IFREG,
              inactive_automount=False):
        info = SimpleNamespace(st_uid=uid, st_mode=file_type | mode)
        probe = MagicMock()
        probe.wait.side_effect = [subprocess.TimeoutExpired('stat', 8),
                                 subprocess.TimeoutExpired('stat', 1) if unkillable else 0] if probe_timeout else None
        probe.wait.return_value = probe_code
        result = SimpleNamespace(returncode=mount_code, stdout=mount)
        activated = False

        def complete_probe(timeout):
            nonlocal activated
            # stat of the mount point itself does not cross an autofs trap.
            activated = popen.call_args.args[0][-1] == '/workspace/.'
            return probe_code

        def inspect_mount(*args, **kwargs):
            if inactive_automount and not activated:
                return SimpleNamespace(returncode=0, stdout='/workspace systemd-1 autofs\n')
            return result

        if inactive_automount:
            probe.wait.side_effect = complete_probe
        reader = mock_open(read_data=fstab)
        reader.side_effect = read_error
        with patch('os.lstat', return_value=info, side_effect=stat_error), \
             patch('builtins.open', reader), \
             patch('subprocess.Popen', return_value=probe) as popen, \
             patch('subprocess.run', side_effect=findmnt_error or inspect_mount) as findmnt, \
             patch.object(sys, 'argv', ['checker', EXPECTED]), \
             patch('sys.stderr', new_callable=io.StringIO):
            try:
                exec(compile(PROGRAM, 'devkit.sh:KERRIGAN_REUSE', 'exec'), {})
                rc = 0
            except SystemExit as e:
                rc = e.code
        return rc, popen, findmnt, probe

    def test_matching_control_plane_mount(self):
        rc, popen, findmnt, _ = self.check()
        self.assertEqual(rc, 0)
        self.assertEqual(popen.call_args.args[0][-1], '/workspace/.')
        self.assertNotIn('-M', findmnt.call_args.args[0])
        self.assertNotIn('-t', findmnt.call_args.args[0])
        self.assertIn('--nocanonicalize', findmnt.call_args.args[0])

    def test_automount_is_touched_then_nfs_selected(self):
        rc, _, _, probe = self.check(mount='/workspace systemd-1 autofs\n' + MOUNT,
                                     inactive_automount=True)
        self.assertEqual(rc, 0)
        probe.wait.assert_called_once_with(timeout=8)

    def test_nfs3_is_also_accepted(self):
        self.assertEqual(self.check(mount=MOUNT.replace('nfs4', 'nfs'))[0], 0)

    def test_cloudex_without_marker_never_touches_workspace(self):
        rc, popen, findmnt, _ = self.check(fstab=ENTRY)
        self.assertEqual(rc, 10)
        popen.assert_not_called(); findmnt.assert_not_called()

    def test_marker_must_immediately_precede_matching_entry(self):
        for fstab in ['# kerrigan-sdk:test\n\n'+ENTRY,
                      FSTAB.replace(EXPECTED, '10.77.0.9:/other'),
                      FSTAB.replace('/workspace ', '/other '),
                      FSTAB.replace(' nfs4 ', ' ext4 '),
                      '# kerrigan-sdk:\n'+ENTRY]:
            with self.subTest(fstab=fstab):
                rc, popen, _, _ = self.check(fstab=fstab)
                self.assertEqual(rc, 10); popen.assert_not_called()

    def test_root_ownership_and_write_permissions_required(self):
        for uid, mode in [(1000, 0o644), (0, 0o664), (0, 0o646)]:
            with self.subTest(uid=uid, mode=mode):
                rc, popen, _, _ = self.check(uid=uid, mode=mode)
                self.assertEqual(rc, 73); popen.assert_not_called()

    def test_read_or_stat_error_is_not_helper_fallback(self):
        self.assertEqual(self.check(stat_error=PermissionError())[0], 73)
        self.assertEqual(self.check(read_error=PermissionError())[0], 73)
        self.assertEqual(self.check(file_type=stat.S_IFLNK)[0], 73)

    def test_missing_or_mismatched_mounts_keep_helper_path(self):
        for mount in ['', '/workspace systemd-1 autofs\n',
                      MOUNT.replace(EXPECTED, '10.77.0.9:/other'),
                      MOUNT.replace('/workspace ', '/parent '),
                      MOUNT.replace('nfs4', 'ext4'), MOUNT + MOUNT]:
            with self.subTest(mount=mount):
                self.assertEqual(self.check(mount=mount)[0], 10)
        # Unrelated entries from the full mount table do not count as /workspace.
        self.assertEqual(self.check(mount='/ /dev/root ext4\n' + MOUNT)[0], 0)

    def test_inspection_failures_stop_without_helper(self):
        for params in [{'probe_code':1}, {'mount_code':1}, {'mount_code':2}, {'mount':'bad output'},
                       {'findmnt_error':OSError()},
                       {'findmnt_error':subprocess.TimeoutExpired('findmnt', 5)}]:
            with self.subTest(params=params):
                self.assertEqual(self.check(**params)[0], 73)

    def test_hard_nfs_timeout_is_bounded_even_if_kill_cannot_reap(self):
        for unkillable in [False, True]:
            rc, _, findmnt, probe = self.check(probe_timeout=True, unkillable=unkillable)
            self.assertEqual(rc, 73); probe.kill.assert_called_once(); findmnt.assert_not_called()
            self.assertEqual(probe.wait.call_count, 2)


if __name__ == '__main__':
    unittest.main()
