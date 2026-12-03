"""Prepare an exact source checkout on an explicitly selected execution host.
Does not provision hosts, install packages, launch emulators or issue credentials.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time

SHA1 = re.compile(r'[0-9a-f]{40}')
SHA256 = re.compile(r'[0-9a-f]{64}')
REPO = re.compile(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+')


def file_digest(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        while chunk := f.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


def prepare(workspace, repository, commit, tree, bundle=None, bundle_sha256=None, ttl=120):
    if not REPO.fullmatch(repository) or any(x in ('.', '..') for x in repository.split('/')):
        raise ValueError('invalid repository')
    if not SHA1.fullmatch(commit) or not SHA1.fullmatch(tree):
        raise ValueError('invalid source pin')
    if not 1 <= ttl <= 600:
        raise ValueError('invalid preparation deadline')
    root = Path(workspace).resolve(strict=True)
    if not root.is_dir() or root.stat().st_mode & 0o077:
        raise PermissionError('private workspace required')
    dest = root / 'checkout'
    if os.path.lexists(dest):
        raise FileExistsError('checkout already exists')
    deadline = time.monotonic() + ttl
    origin = 'https://github.com/' + repository + '.git'
    if bundle is not None:
        source = Path(bundle).resolve(strict=True)
        if not source.is_file() or not SHA256.fullmatch(bundle_sha256 or ''):
            raise ValueError('bundle digest required')
        if file_digest(source) != bundle_sha256:
            raise ValueError('bundle digest mismatch')
        origin = str(source)
    elif bundle_sha256 is not None:
        raise ValueError('unexpected bundle digest')
    stage = Path(tempfile.mkdtemp(prefix='.checkout-', dir=root))
    checkout = stage / 'repository'
    env = dict(os.environ, GIT_TERMINAL_PROMPT='0')
    def git(*args):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError('checkout deadline')
        p = subprocess.run(['git', *args], env=env, stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, timeout=remaining, check=False)
        if p.returncode:
            raise RuntimeError('git command failed: ' + args[0])
        return p.stdout.decode('utf-8', errors='strict').strip()
    try:
        git('clone', '--no-checkout', '--no-tags', '--no-local', '--', origin, str(checkout))
        git('-C', str(checkout), 'checkout', '--detach', commit)
        def query(*args):
            return git('-C', str(checkout), *args)
        if query('rev-parse', 'HEAD') != commit or query('rev-parse', 'HEAD^{tree}') != tree:
            raise ValueError('source pin mismatch')
        if query('status', '--porcelain=v1', '--untracked-files=all'):
            raise ValueError('checkout dirty')
        query('fsck', '--full', '--strict')
        count = sum(bool(x) for x in query('ls-files', '-z').split('\0'))
        if count < 1:
            raise ValueError('no tracked files')
        # Do not retain a local bundle path as a remote; use declared source identity.
        query('remote', 'set-url', 'origin', 'https://github.com/' + repository + '.git')
        if os.path.lexists(dest):
            raise FileExistsError('checkout already exists')
        checkout.rename(dest)  # private single-writer workspace
        return {'commit': commit, 'tree': tree, 'tracked_files': count,
                'checkout': 'verified', 'mode': 'bundle' if bundle else 'remote'}
    finally:
        shutil.rmtree(stage)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--workspace', required=True)
    parser.add_argument('--repository', required=True)
    parser.add_argument('--commit', required=True)
    parser.add_argument('--tree', required=True)
    parser.add_argument('--bundle')
    parser.add_argument('--bundle-sha256')
    parser.add_argument('--ttl', type=int, default=120)
    args = parser.parse_args()
    try:
        print(json.dumps(prepare(**vars(args)), sort_keys=True))
        return 0
    except Exception as e:
        print(json.dumps({'checkout': 'failed', 'error_type': type(e).__name__}))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
