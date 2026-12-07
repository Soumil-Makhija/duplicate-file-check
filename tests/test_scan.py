from __future__ import annotations

import hashlib
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest import mock

import duplicate_file_check.core as core

from duplicate_file_check.core import scan


class ScanTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()

    def write(self, name, content):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return path

    def test_finds_equal_content_regardless_of_file_name(self):
        first = self.write('photos/original.bin', b'\x00same contents\xff')
        second = self.write('elsewhere/copy.txt', b'\x00same contents\xff')
        self.write('unique.bin', b'different')
        report = scan([self.root])
        self.assertTrue(report['complete'], report['errors'])
        self.assertEqual(report['schema_version'], 1)
        self.assertEqual(report['errors'], [])
        self.assertEqual(report['groups'], [{
            'size_bytes': 15,
            'sha256': hashlib.sha256(b'\x00same contents\xff').hexdigest(),
            'paths': sorted([str(first), str(second)]),
            'redundant_bytes': 15,
        }])
        self.assertEqual(report['summary']['duplicate_files'], 2)
        self.assertEqual(report['summary']['redundant_bytes'], 15)
        self.assertEqual(first.read_bytes(), b'\x00same contents\xff')
        self.assertEqual(second.read_bytes(), b'\x00same contents\xff')

    def test_duplicate_contents_span_multiple_hash_chunks(self):
        content = b'0123456789abcdef' * (2 * 1024 * 1024 // 16 + 1) + b'tail'
        first = self.write('large-a', content)
        second = self.write('large-b', content)
        report = scan([self.root])
        self.assertTrue(report['complete'], report['errors'])
        self.assertEqual(report['groups'], [{
            'size_bytes': len(content),
            'sha256': hashlib.sha256(content).hexdigest(),
            'paths': [str(first), str(second)],
            'redundant_bytes': len(content),
        }])
        self.assertEqual(report['summary']['bytes_hashed'], 2 * len(content))

    def test_equal_size_different_bytes_are_not_duplicates(self):
        self.write('one', b'abcd')
        self.write('two', b'dcba')
        report = scan([self.root])
        self.assertEqual(report['groups'], [])
        self.assertEqual(report['summary']['files_hashed'], 2)
        self.assertEqual(report['summary']['bytes_hashed'], 8)

    def test_files_modified_since_creation_are_stable_scan_candidates(self):
        first = self.write('a', b'initial')
        second = self.write('b', b'initial')
        # Separate Windows birth time from last-write/metadata-change time.
        time.sleep(0.02)
        first.write_bytes(b'updated')
        second.write_bytes(b'updated')
        report = scan([self.root])
        self.assertTrue(report['complete'], report['errors'])
        self.assertEqual(report['groups'][0]['sha256'], hashlib.sha256(b'updated').hexdigest())
        self.assertEqual(report['summary']['redundant_bytes'], 7)

    def test_size_prefilter_avoids_hashing_unmatched_sizes(self):
        self.write('one', b'a')
        self.write('two', b'bb')
        report = scan([self.root])
        self.assertEqual(report['summary']['files_scanned'], 2)
        self.assertEqual(report['summary']['files_hashed'], 0)
        self.assertEqual(report['summary']['bytes_hashed'], 0)
        self.assertEqual(report['groups'], [])

    def test_redundant_bytes_count_extra_copies(self):
        for name in ['c', 'b', 'a']:
            self.write(name, b'12345')
        report = scan([self.root])
        self.assertEqual(report['summary']['duplicate_groups'], 1)
        self.assertEqual(report['summary']['duplicate_files'], 3)
        self.assertEqual(report['summary']['redundant_bytes'], 10)
        self.assertEqual(report['groups'][0]['redundant_bytes'], 10)

    def test_results_are_deterministic_for_reversed_inputs(self):
        paths = [self.write(name, content) for name, content in [
            ('z', b'longer'), ('m', b'xx'), ('a', b'longer'), ('b', b'xx'),
        ]]
        forward = scan(paths)
        backward = scan(reversed(paths))
        self.assertEqual(forward, backward)
        self.assertEqual(len(forward['groups']), 2)
        for group in forward['groups']:
            self.assertEqual(group['paths'], sorted(group['paths']))

    def test_repeated_and_overlapping_inputs_count_each_path_once(self):
        a = self.write('nested/a', b'data')
        b = self.write('nested/b', b'data')
        report = scan([self.root, self.root / 'nested', a, a, b])
        self.assertEqual(report['summary']['files_scanned'], 2)
        self.assertEqual(report['summary']['files_hashed'], 2)
        self.assertEqual(report['groups'][0]['paths'], [str(a), str(b)])
        self.assertEqual(report['summary']['redundant_bytes'], 4)

    def test_hard_links_do_not_inflate_copies_or_redundant_bytes(self):
        original = self.write('original', b'data')
        alias = self.root / 'alias'
        try:
            os.link(original, alias)
        except OSError as error:
            self.skipTest(f'Hard links unavailable: {error}')
        self.write('real-copy', b'data')
        report = scan([self.root])
        self.assertEqual(report['summary']['skipped_hardlinks'], 1)
        self.assertEqual(report['summary']['duplicate_files'], 2)
        self.assertEqual(report['summary']['redundant_bytes'], 4)
        self.assertEqual(len(report['groups'][0]['paths']), 2)

    def test_file_and_directory_symlinks_are_not_followed(self):
        target = self.write('target/original', b'data')
        try:
            (self.root / 'file-link').symlink_to(target)
            (self.root / 'dir-link').symlink_to(self.root / 'target', target_is_directory=True)
            (self.root / 'broken-link').symlink_to(self.root / 'absent')
        except OSError as error:
            self.skipTest(f'Symlinks unavailable: {error}')
        report = scan([self.root])
        self.assertTrue(report['complete'])
        self.assertEqual(report['summary']['skipped_symlinks'], 3)
        self.assertEqual(report['summary']['files_scanned'], 1)
        self.assertEqual(report['groups'], [])

    def test_supplied_path_with_symlink_ancestor_is_not_followed(self):
        self.write('actual/file', b'data')
        link = self.root / 'shortcut'
        try:
            link.symlink_to(self.root / 'actual', target_is_directory=True)
        except OSError as error:
            self.skipTest(f'Symlinks unavailable: {error}')
        report = scan([link / 'file'])
        self.assertEqual(report['summary']['files_scanned'], 0)
        self.assertEqual(report['summary']['skipped_symlinks'], 1)
        self.assertEqual(report['groups'], [])

    def test_default_ignores_empty_files_and_zero_min_size_includes_them(self):
        self.write('empty-a', b'')
        self.write('empty-b', b'')
        default = scan([self.root])
        self.assertEqual(default['groups'], [])
        self.assertEqual(default['summary']['skipped_small'], 2)
        included = scan([self.root], min_size=0)
        self.assertEqual(included['summary']['duplicate_groups'], 1)
        self.assertEqual(included['summary']['duplicate_files'], 2)
        self.assertEqual(included['summary']['redundant_bytes'], 0)

    def test_exclusions_prune_directories_and_match_basenames(self):
        self.write('keep/a', b'data')
        self.write('keep/b', b'data')
        self.write('cache/deep/a', b'data')
        self.write('keep/ignored.tmp', b'data')
        report = scan([self.root], excludes=('cache', '*.tmp'))
        self.assertEqual(report['summary']['files_scanned'], 2)
        self.assertEqual(report['summary']['skipped_excluded'], 2)
        self.assertEqual(report['summary']['duplicate_files'], 2)
        self.assertTrue(all(Path(p).parent == self.root / 'keep'
                            for p in report['groups'][0]['paths']))

    def test_relative_path_exclusion_and_standalone_file_exclusion(self):
        a = self.write('nested/a.bin', b'data')
        self.write('nested/b.bin', b'data')
        report = scan([self.root], excludes=('nested/a.bin',))
        self.assertEqual(report['groups'], [])
        self.assertEqual(report['summary']['files_scanned'], 1)
        direct = scan([a], excludes=('*.bin',))
        self.assertEqual(direct['summary']['files_scanned'], 0)
        self.assertEqual(direct['summary']['skipped_excluded'], 1)

    def test_missing_input_marks_partial_report_but_keeps_valid_findings(self):
        self.write('a', b'data')
        self.write('b', b'data')
        missing = self.root / 'absent'
        report = scan([self.root, missing])
        self.assertFalse(report['complete'])
        self.assertEqual(len(report['errors']), 1)
        self.assertEqual(report['errors'][0]['path'], str(missing))
        self.assertTrue(report['errors'][0]['message'])
        self.assertEqual(report['summary']['duplicate_groups'], 1)

    def test_candidate_replaced_after_discovery_is_reported_as_incomplete(self):
        first = self.write('a', b'data')
        self.write('b', b'data')
        original_open = os.open
        replaced = False

        def replace_before_open(path, flags, *args, **kwargs):
            nonlocal replaced
            if Path(path) == first and not replaced:
                replaced = True
                replacement = self.root / 'replacement'
                replacement.write_bytes(b'evil')
                replacement.replace(first)
            return original_open(path, flags, *args, **kwargs)

        with mock.patch.object(core.os, 'open', side_effect=replace_before_open):
            report = scan([self.root])
        self.assertTrue(replaced)
        self.assertFalse(report['complete'])
        self.assertEqual(report['groups'], [])
        self.assertEqual(report['errors'][0]['path'], str(first))
        self.assertIn('changed', report['errors'][0]['message'])

    def test_candidate_mutated_while_hashing_is_not_reported_as_duplicate(self):
        first = self.write('a', b'data')
        self.write('b', b'data')
        original_sha256 = hashlib.sha256
        mutated = False

        class MutatingDigest:
            def __init__(self):
                self.digest = original_sha256()

            def update(self, chunk):
                nonlocal mutated
                self.digest.update(chunk)
                if not mutated:
                    mutated = True
                    first.write_bytes(b'CHANGED')

            def hexdigest(self):
                return self.digest.hexdigest()

        with mock.patch.object(core.hashlib, 'sha256', side_effect=MutatingDigest):
            report = scan([self.root])
        self.assertTrue(mutated)
        self.assertFalse(report['complete'])
        self.assertEqual(report['groups'], [])
        self.assertEqual(report['errors'][0]['path'], str(first))
        self.assertIn('hashing', report['errors'][0]['message'])

    def test_read_failure_preserves_other_duplicate_findings(self):
        denied = self.write('a', b'data')
        second = self.write('b', b'data')
        third = self.write('c', b'data')
        original_open = os.open

        def deny_one(path, flags, *args, **kwargs):
            if Path(path) == denied:
                raise PermissionError('read denied for test')
            return original_open(path, flags, *args, **kwargs)

        with mock.patch.object(core.os, 'open', side_effect=deny_one):
            report = scan([self.root])
        self.assertFalse(report['complete'])
        self.assertEqual(report['errors'], [{'path': str(denied), 'message': 'read denied for test'}])
        self.assertEqual(report['groups'][0]['paths'], [str(second), str(third)])
        self.assertEqual(report['summary']['files_hashed'], 2)
        self.assertEqual(report['summary']['redundant_bytes'], 4)

    @unittest.skipUnless(hasattr(os, 'mkfifo'), 'Requires named pipes')
    def test_special_files_are_skipped_in_directory_but_explicit_input_errors(self):
        fifo = self.root / 'pipe'
        os.mkfifo(fifo)
        directory_report = scan([self.root])
        self.assertTrue(directory_report['complete'])
        self.assertEqual(directory_report['summary']['skipped_special'], 1)
        explicit_report = scan([fifo])
        self.assertFalse(explicit_report['complete'])
        self.assertEqual(len(explicit_report['errors']), 1)


if __name__ == '__main__':
    unittest.main()
