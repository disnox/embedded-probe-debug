"""Local integrity guard. Also accepts a second package for a same-version comparison."""
from hashlib import sha256
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
FILES = ('scripts/capture_csv.py', 'scripts/waveform_capture.py')


def digest(path):
    return sha256(path.read_text(encoding='utf-8').encode('utf-8')).hexdigest()


def verify(root):
    manifest = json.loads((root / 'shared-waveform.json').read_text(encoding='utf-8'))
    if manifest['owner'] != 'embedded-probe-debug' or set(manifest['files']) != set(FILES):
        raise ValueError('invalid shared component manifest')
    for name, expected in manifest['files'].items():
        if digest(root / name) != expected:
            raise ValueError(f'{root.name}: {name} differs from {manifest["version"]}')
    return manifest


class Shared(unittest.TestCase):
    def test_local_manifest(self):
        self.assertTrue(verify(ROOT)['version'])


if __name__ == '__main__':
    if len(sys.argv) != 2:
        raise SystemExit('usage: python tests/test_shared.py PATH_TO_PEER')
    a, b = verify(ROOT), verify(Path(sys.argv[1]))
    if a['version'] == b['version'] and a != b:
        raise SystemExit('different contents under the same shared version')
    print('same version and contents' if a == b else 'different pinned versions, validated independently')
