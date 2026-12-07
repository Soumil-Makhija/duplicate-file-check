# Duplicate File Check

Find duplicate file contents across files or directory trees. Produces a readable
report or versioned JSON, and exits nonzero when duplicates or scan errors need
attention. It does not delete, move, rename, or rewrite your files.

Python 3.11+; no runtime dependencies.

```sh
python3 -m pip install .
duplicate-file-check ~/Downloads ~/backup --exclude .git --exclude '*.tmp'
duplicate-file-check ./assets --format json > report.json
```

Keep a redirected report **outside the scanned trees** so it cannot become an input.
Use `--` before paths whose names begin with a dash. JSON paths are absolute and
may reveal local directory names; inspect reports before sharing them.

Try a self-contained synthetic example after installation:

```sh
python3 examples/demo.py
```

The example creates two 14-byte copies and one unique file in a temporary directory,
prints one duplicate group with 14 redundant bytes, and cleans up its own fixtures.

## Behavior

Files of equal size are candidates; their SHA-256 digests are calculated in chunks
of at most 1 MiB. Files whose sizes are unique are never read. Matching size and
digest form a duplicate group, regardless of names or extensions. Results and
paths are sorted, independent of input order.

- `--min-size BYTES` skips smaller files; default `1` ignores empty files. Use `0`
  to include empty-file groups, which contribute zero redundant bytes.
- Repeat `--exclude GLOB` to omit basenames or POSIX paths relative to each input
  root. Matching directories are pruned. Quote patterns to prevent shell expansion.
  These use Python `fnmatch` rules: case-sensitive, `*` can match `/`, and `**`
  has no special recursive meaning. Patterns are independent of `.gitignore`.
- Repeated and overlapping roots count each encountered path once. Hard links
  count as one physical file, with one representative path, rather than additional
  copies. `skipped_hardlinks` reports the other encountered hard-link paths.
- Symlinks, including broken links and supplied paths with symlink ancestors,
  are skipped. Use a physical path when an OS alias such as macOS `/tmp` or `/var`
  is in the input. Descendant pipes, sockets and devices are skipped; supplying
  one directly is an error. The tool never opens these as file contents.
- File reads compare device/inode, size, modification time and change time before
  and after hashing. Observed changes, unreadable files, missing inputs and failed
  traversal produce an incomplete report with individual errors. Other findings
  remain available. Excluded, small, special and symlink inputs are intentional
  skips, recorded in the summary rather than errors.

| Exit | Meaning |
| --- | --- |
| `0` | Scan completed within the requested scope; no duplicate groups |
| `1` | Scan completed; duplicate groups found |
| `2` | Invalid arguments, output failure, or incomplete scan; check errors first |

An incomplete scan takes precedence over duplicate findings. A successful scan
with skipped entries covers only the included regular files. It is not a claim
that every path on disk was compared.

## JSON and Python API

```python
from duplicate_file_check.core import scan

report = scan(["./assets"], min_size=1, excludes=(".git", "*.tmp"))
print(report["complete"], report["summary"]["redundant_bytes"])
```

The JSON object has `schema_version: 1`, `complete`, `summary`, `groups`, and
`errors`. Each group contains `size_bytes`, `sha256`, sorted absolute `paths`,
and `redundant_bytes`. Errors contain `path` and `message`.

`files_scanned` counts unique physical regular files, including files below the
minimum size. `files_hashed` and `bytes_hashed` count successfully hashed candidates.
`duplicate_files` counts all representative files in duplicate groups;
`redundant_bytes` sums `size_bytes * (copies - 1)`. Skip counters count entries,
so pruning one directory counts as one excluded entry, not its unseen descendants.

Redundant bytes measure equal logical contents, **not recoverable disk space**.
Sparse files, compression, filesystem clones and hard links outside the scan can
change actual storage use. Reports do not choose a copy to keep.

## Architecture and limits

`core.py` uses an iterative traversal, path/inode deduplication, a size prefilter
and streaming SHA-256. `cli.py` formats the resulting report and maps its status
to an exit code. Memory grows with the number of paths and candidates, not their
contents. The largest directory listing is sorted in memory; there is no total
file-count, time or I/O budget in this version.

This is a report over a changing filesystem, not an atomic snapshot or an
adversarial filesystem security boundary. The tool skips symlinks it observes;
concurrent directory replacement can still race with traversal. Freeze writes or
scan a read-only snapshot when consistency matters. Metadata checks detect common
file changes but cannot guarantee that previously scanned files stay unchanged.
On Windows, change-time checks compare metadata from the same API: Python's path
and descriptor APIs can [return different change-time meanings](https://github.com/python/cpython/issues/157671).
Cross-API comparisons still check device/inode, size and modification time.
Matching SHA-256 values are a practical content identity check; no second bytewise
comparison or guarantee against deliberate hash collisions is provided. Directory
mounts are traversed, and no archive contents are unpacked. Reads may update access
times according to your filesystem settings.

## Development

```sh
PYTHONPATH=src python3 -m unittest discover -s tests -v
python3 -m pip install .
duplicate-file-check --version
```

CI installs the package and runs the suite on Linux and Windows. Link/pipe tests
skip only where the operating system does not provide the feature. Tests use
synthetic temporary files; they do not scan personal files.

Optional future work: an explicit hash-byte budget and resumable reports for large
trees. Automatic deletion is outside the current scope.
