#!/usr/bin/env python3
"""Verify or import the pinned e-invoice-rules package, without runtime downloads."""
import argparse
import hashlib
import io
import json
from pathlib import Path, PurePosixPath
import subprocess
import sys
import tarfile

ROOT = Path(__file__).resolve().parents[1]
RULES = ROOT / 'rules'
LOCK = RULES / 'source-lock.json'
MANIFEST = 'resources/validation-rules/allinvoice-legacy/2026-08-31/manifest.json'
ARTIFACTS = 'resources/artifacts/allinvoice-legacy/2026-08-31/'
EXPECTED_REPOSITORY = 'https://github.com/debuggerone/e-invoice-rules.git'


def sha(data):
    return hashlib.sha256(data).hexdigest()


def safe_path(name):
    path = PurePosixPath(name)
    if not name or '\\' in name or path.is_absolute() or any(p in ('', '.', '..') for p in name.split('/')):
        raise ValueError(f'Unsafe resource path: {name}')
    return path


def verify(data, manifest_bytes):
    lock = json.loads(LOCK.read_bytes())
    if lock['repository'] != EXPECTED_REPOSITORY or lock['package'] != 'allinvoice-legacy/2026-08-31':
        raise ValueError('Unexpected shared rules source')
    if len(lock['revision']) != 40 or any(c not in '0123456789abcdef' for c in lock['revision']):
        raise ValueError('Invalid shared rules revision')
    if sha(manifest_bytes) != lock['manifestSha256']:
        raise ValueError('Shared manifest hash mismatch')
    manifest = json.loads(manifest_bytes)
    if manifest['version'] != 1:
        raise ValueError('Unsupported rules manifest')
    expected = {}
    for package in manifest['packages']:
        for name, digest in package['files'].items():
            safe_path(name)
            if name in expected and expected[name] != digest:
                raise ValueError(f'Conflicting hashes: {name}')
            expected[name] = digest
        for profile in package['profiles']:
            for name in [profile['schema'], *profile['schematron']]:
                if name not in package['files']:
                    raise ValueError(f'Unpinned profile resource: {name}')
    if not expected or set(data) != set(expected):
        raise ValueError('Rule resource inventory mismatch')
    for name, digest in expected.items():
        if sha(data[name]) != digest:
            raise ValueError(f'Rule resource hash mismatch: {name}')
    return lock, expected


def local_data():
    data = {}
    for directory in ('xrechnung', 'factur-x'):
        for path in (RULES / directory).rglob('*'):
            if path.is_symlink():
                raise ValueError(f'Symlink in rules: {path}')
            if path.is_file():
                data[path.relative_to(RULES).as_posix()] = path.read_bytes()
    return data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true', help='verify the bundled snapshot without network access')
    parser.add_argument('--source', type=Path, help='local e-invoice-rules Git checkout for importing the locked commit')
    args = parser.parse_args()
    if args.check == (args.source is not None):
        parser.error('choose exactly one of --check or --source')
    if args.check:
        lock, expected = verify(local_data(), (RULES / 'manifest.json').read_bytes())
    else:
        lock = json.loads(LOCK.read_bytes())
        # Git archive reads the pinned commit, never uncommitted local changes.
        archive = subprocess.check_output(['git', '-C', str(args.source), 'archive', lock['revision'], MANIFEST, ARTIFACTS.rstrip('/')])
        with tarfile.open(fileobj=io.BytesIO(archive)) as tf:
            members = [member for member in tf.getmembers() if member.isfile()]
            if any(not (m.name == MANIFEST or m.name.startswith(ARTIFACTS)) for m in members):
                raise ValueError('Unexpected shared rules archive entry')
            data = {m.name[len(ARTIFACTS):]: tf.extractfile(m).read() for m in members if m.name.startswith(ARTIFACTS)}
            manifest_bytes = tf.extractfile(tf.getmember(MANIFEST)).read()
        lock, expected = verify(data, manifest_bytes)
        # Never silently replace a locally edited resource or remove extra files.
        current = local_data()
        if current and current != data:
            raise ValueError('Bundled resources differ; review changes before replacing them')
        for name, content in data.items():
            path = RULES.joinpath(*safe_path(name).parts)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
        (RULES / 'manifest.json').write_bytes(manifest_bytes)
    print(json.dumps({'repository': lock['repository'], 'revision': lock['revision'], 'resources': len(expected), 'status': 'verified'}))


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError, tarfile.TarError) as error:
        print(str(error), file=sys.stderr)
        sys.exit(1)
