from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


PROJECT = Path(__file__).resolve().parents[1]


class CLITests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()

    def run_cli(self, *args):
        environment = os.environ.copy()
        environment['PYTHONPATH'] = str(PROJECT / 'src')
        return subprocess.run(
            [sys.executable, '-m', 'duplicate_file_check', *map(str, args)],
            cwd=self.root, env=environment, text=True, capture_output=True, timeout=10,
        )

    def test_json_duplicate_report_and_exit_one(self):
        (self.root / 'a').write_bytes(b'data')
        (self.root / 'b').write_bytes(b'data')
        result = self.run_cli(self.root, '--format', 'json')
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        report = json.loads(result.stdout)
        self.assertTrue(report['complete'])
        self.assertEqual(report['schema_version'], 1)
        self.assertEqual(report['summary']['redundant_bytes'], 4)
        self.assertEqual(result.stderr, '')

    @unittest.skipIf(os.name == 'nt', 'Windows filenames forbid control characters')
    def test_text_report_escapes_control_characters_in_filenames(self):
        unusual = self.root / 'copy\nwith\ttabs'
        unusual.write_bytes(b'data')
        (self.root / 'ordinary').write_bytes(b'data')
        result = self.run_cli(self.root)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn(ascii(str(unusual)), result.stdout)
        self.assertNotIn(str(unusual), result.stdout)
        self.assertNotIn('\t', result.stdout)

    def test_clean_text_report_and_exit_zero(self):
        (self.root / 'a').write_bytes(b'data')
        result = self.run_cli(self.root)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('0', result.stdout)
        self.assertTrue(result.stdout.strip())

    def test_missing_path_is_incomplete_json_and_exit_two(self):
        result = self.run_cli(self.root / 'missing', '--format', 'json')
        self.assertEqual(result.returncode, 2)
        report = json.loads(result.stdout)
        self.assertFalse(report['complete'])
        self.assertEqual(len(report['errors']), 1)

    def test_incomplete_scan_exit_takes_precedence_over_duplicates(self):
        (self.root / 'a').write_bytes(b'data')
        (self.root / 'b').write_bytes(b'data')
        result = self.run_cli(self.root, self.root / 'missing', '--format', 'json')
        self.assertEqual(result.returncode, 2)
        report = json.loads(result.stdout)
        self.assertEqual(report['summary']['duplicate_groups'], 1)
        self.assertFalse(report['complete'])

    def test_invalid_minimum_size_is_argument_error(self):
        result = self.run_cli(self.root, '--min-size', '-1')
        self.assertEqual(result.returncode, 2)
        self.assertIn('min-size', result.stderr)

    def test_cli_exclusion_and_zero_minimum_size(self):
        (self.root / 'a').write_bytes(b'')
        (self.root / 'b').write_bytes(b'')
        (self.root / 'c.skip').write_bytes(b'')
        result = self.run_cli(self.root, '--min-size', '0', '--exclude', '*.skip', '--format', 'json')
        self.assertEqual(result.returncode, 1, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report['summary']['duplicate_files'], 2)
        self.assertEqual(report['summary']['skipped_excluded'], 1)

    def test_version_needs_no_scan_path(self):
        result = self.run_cli('--version')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('0.1.0', result.stdout)


if __name__ == '__main__':
    unittest.main()
