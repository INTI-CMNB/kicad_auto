#!/usr/bin/python3
import argparse
import base64
from datetime import datetime, timezone
import os
import requests


ORG = 'INTI-CMNB'
PKGS = {'kicad_auto', 'kicad5_auto', 'kicad6_auto', 'kicad7_auto', 'kicad8_auto', 'kicad9_auto_full', 'kicad10_auto'}

parser = argparse.ArgumentParser(description='Clean up old untagged and dev_* GHCR versions.')
parser.add_argument('token', nargs='?', default=os.environ.get('GITHUB_TOKEN'), help='GitHub PAT (or set GITHUB_TOKEN)')
parser.add_argument('-n', '--dry-run', action='store_true', help='Show what would be kept/deleted without calling DELETE')
args = parser.parse_args()
if not args.token:
    parser.error('A GitHub token is required (pass as argument or set GITHUB_TOKEN)')

TOKEN = args.token
DRY_RUN = args.dry_run

HEADER = {'Accept': 'application/vnd.github+json',
          'Authorization': 'Bearer '+TOKEN,
          'X-GitHub-Api-Version': '2022-11-28'}
MANIFEST_ACCEPT = ', '.join([
    'application/vnd.oci.image.index.v1+json',
    'application/vnd.docker.distribution.manifest.list.v2+json',
    'application/vnd.oci.image.manifest.v1+json',
    'application/vnd.docker.distribution.manifest.v2+json',
])


def erase(pkg, version_id):
    if DRY_RUN:
        print(f'  [DRY-RUN] Would delete {pkg} version {version_id}')
        return
    url = f'https://api.github.com/orgs/{ORG}/packages/container/{pkg}/versions/{version_id}'
    r = requests.delete(url, timeout=20, allow_redirects=True, headers=HEADER)
    if r.status_code != 204:
        print(f'Error deleting {version_id} in {pkg}: {r.status_code} ****')


def get_ghcr_token(pkg):
    repo = f'{ORG.lower()}/{pkg.lower()}'
    url = f'https://ghcr.io/token?scope=repository:{repo}:pull'
    creds = base64.b64encode(f'token:{TOKEN}'.encode()).decode()
    r = requests.get(url, timeout=20, headers={'Authorization': f'Basic {creds}'})
    if r.status_code != 200:
        # Fallback to anonymous pull token for public packages
        r = requests.get(url, timeout=20)
    r.raise_for_status()
    return r.json()['token']


def collect_child_digests(pkg, digest, ghcr_headers, protected, ref_tags=None):
    if digest in protected:
        return
    protected.add(digest)
    repo = f'{ORG.lower()}/{pkg.lower()}'
    url = f'https://ghcr.io/v2/{repo}/manifests/{digest}'
    r = requests.get(url, timeout=20, headers=ghcr_headers)
    if r.status_code == 404:
        print(f'Warning: manifest {digest} in {pkg} (tags: {ref_tags}) returned 404 on GHCR')
        return
    r.raise_for_status()
    data = r.json()
    for child in data.get('manifests', []):
        collect_child_digests(pkg, child['digest'], ghcr_headers, protected, ref_tags)


def get_days_ago(v, now):
    parsed_date = datetime.fromisoformat(v['updated_at'].replace('Z', '+00:00'))
    return (now - parsed_date).days


def is_deletable_dev(v, days_ago):
    tags = v['metadata']['container']['tags']
    return days_ago >= 15 and len(tags) == 1 and tags[0].startswith('dev_') and len(tags[0]) > 6


deleted = 0
for pkg in PKGS:
    url = f'https://api.github.com/orgs/{ORG}/packages/container/{pkg}/versions'
    page = 1
    received = 100
    vers = []
    while received == 100:
        r = requests.get(
            url,
            timeout=20,
            allow_redirects=True,
            headers=HEADER,
            params={'per_page': 100, 'page': page},
        )
        assert r.status_code == 200, f'Error listing {pkg}: {r.status_code} {r.text}'
        page += 1
        res = r.json()
        vers.extend(res)
        received = len(res)

    now = datetime.now(timezone.utc)

    # Protect all child manifests referenced by any tagged version we are keeping
    protected_digests = set()
    try:
        ghcr_token = get_ghcr_token(pkg)
        ghcr_headers = {
            'Authorization': f'Bearer {ghcr_token}',
            'Accept': MANIFEST_ACCEPT,
        }
        for v in vers:
            tags = v['metadata']['container']['tags']
            days_ago = get_days_ago(v, now)
            if len(tags) > 0 and not is_deletable_dev(v, days_ago):
                collect_child_digests(pkg, v['name'], ghcr_headers, protected_digests, tags)
    except Exception as e:
        print(f'Skipping untagged cleanup for {pkg} due to GHCR lookup error: {e}')
        continue

    for v in vers:
        days_ago = get_days_ago(v, now)
        # Leave anything with 15 or less days
        if days_ago < 15:
            continue
        # Analyze the tags
        tags = v["metadata"]["container"]["tags"]
        if len(tags) == 0:
            if v["name"] in protected_digests:
                if DRY_RUN:
                    print(f"Keeping {v['html_url']} ({v['name']}, {days_ago}d) - referenced by a kept tag")
                continue
            print(f"Deleting {v['html_url']} UNTAGGED {days_ago} days ago")
            erase(pkg, v["id"])
            deleted += 1
        elif is_deletable_dev(v, days_ago):
            # Is dev_* and isn"t tagged as the last dev
            print(f"Deleting {v['html_url']} {tags[0]} {days_ago} days ago")
            erase(pkg, v["id"])
            deleted += 1
label = 'Would delete' if DRY_RUN else 'Deleted'
print(f'{label} {deleted} versions')
