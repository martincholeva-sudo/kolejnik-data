"""Verify public files and byte-identical installed-app branch publication."""
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import sys
import time
from zoneinfo import ZoneInfo
from data_validation import verify_deployed
from pid_publication import git


def verify_mobile(manifest, repo=Path('target')):
    ref = 'refs/remotes/origin/main'
    git(repo, 'fetch', '--depth=1', '--filter=blob:none', '--no-tags', 'origin',
        '+refs/heads/main:'+ref)
    folder = Path('spojeni/data-v2')
    prefix = ref+':spojeni/data-v2/'
    if git(repo, 'show', prefix+'manifest.json') != (folder/'manifest.json').read_bytes():
        raise ValueError('Installed-app data channel does not match publication')
    today = dt.datetime.now(ZoneInfo('Europe/Prague')).date().isoformat()
    name = manifest['days'][today]
    if hashlib.sha256(git(repo, 'show', prefix+name)).digest() != hashlib.sha256((folder/name).read_bytes()).digest():
        raise ValueError('Installed-app daily data differ')


if __name__ == '__main__':
    channel = sys.argv[1]
    if channel != 'data-v2':
        raise ValueError('Expected the PID data-v2 channel')
    manifest = json.loads(Path('spojeni/data-v2/manifest.json').read_text(encoding='utf-8'))
    deadline = time.monotonic()+900
    while True:
        try:
            verify_deployed(manifest)
            break
        except Exception:
            if time.monotonic() >= deadline:
                raise
            time.sleep(20)
    verify_mobile(manifest)
    summary = f"Verified {channel}: public web and installed-app data channel, source check {manifest['checkedAt']}, {len(manifest['days'])} service days.\n"
    print(summary)
    if os.environ.get('GITHUB_STEP_SUMMARY'):
        with open(os.environ['GITHUB_STEP_SUMMARY'], 'a', encoding='utf-8') as f:
            f.write(summary)
    receipt = {'channel': channel, 'revision': manifest['sha256'],
        'sourceCheckedAt': manifest['checkedAt'], 'start': manifest['start'], 'end': manifest['end'],
        'deliveryVerifiedAt': dt.datetime.now(dt.timezone.utc).isoformat(),
        'webAndMobileVerified': True, 'updaterCommit': os.environ.get('GITHUB_SHA'),
        'run': os.environ.get('GITHUB_RUN_ID')}
    if os.environ.get('GITHUB_OUTPUT'):
        with open(os.environ['GITHUB_OUTPUT'], 'a', encoding='utf-8') as f:
            f.write('receipt='+json.dumps(receipt,separators=(',',':'))+'\n')
