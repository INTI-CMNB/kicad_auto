#!/usr/bin/python3
import os, requests

ORG = 'INTI-CMNB'
PKGS = ['kicad_auto', 'kicad5_auto', 'kicad6_auto', 'kicad7_auto', 'kicad8_auto', 'kicad9_auto']
GH_HEADERS = {'Accept': 'application/vnd.github+json', 'Authorization': f"Bearer {os.environ['GITHUB_TOKEN']}"}
ACCEPT = 'application/vnd.oci.image.index.v1+json, application/vnd.docker.distribution.manifest.list.v2+json, application/vnd.oci.image.manifest.v1+json, application/vnd.docker.distribution.manifest.v2+json'

def check_manifest(repo, digest, hdrs, seen_m, seen_b, tag_label):
    if digest in seen_m:
        return
    seen_m.add(digest)
    r = requests.get(f'https://ghcr.io/v2/{repo}/manifests/{digest}', headers=hdrs, timeout=20)
    if r.status_code != 200:
        print(f'BROKEN MANIFEST {repo} ({tag_label}): {digest} -> {r.status_code}')
        return
    data = r.json()
    for child in data.get('manifests', []):
        check_manifest(repo, child['digest'], hdrs, seen_m, seen_b, tag_label)
    blobs = ([data['config']['digest']] if 'config' in data else []) + [l['digest'] for l in data.get('layers', [])]
    for b in blobs:
        if b in seen_b:
            continue
        seen_b.add(b)
        rb = requests.head(f'https://ghcr.io/v2/{repo}/blobs/{b}', headers=hdrs, allow_redirects=True, timeout=20)
        if rb.status_code != 200:
            print(f'MISSING BLOB {repo} ({tag_label}): {b} -> {rb.status_code}')

for pkg in PKGS:
    repo = f'{ORG.lower()}/{pkg.lower()}'
    tok = requests.get(f'https://ghcr.io/token?scope=repository:{repo}:pull', timeout=20).json()['token']
    hdrs = {'Authorization': f'Bearer {tok}', 'Accept': ACCEPT}
    seen_m, seen_b = set(), set()
    page = 1
    while True:
        vers = requests.get(f'https://api.github.com/orgs/{ORG}/packages/container/{pkg}/versions',
                            headers=GH_HEADERS, params={'per_page': 100, 'page': page}, timeout=20).json()
        for v in vers:
            tags = v['metadata']['container']['tags']
            if tags:
                check_manifest(repo, v['name'], hdrs, seen_m, seen_b, ','.join(tags))
        if len(vers) < 100:
            break
        page += 1
    print(f'{pkg}: checked {len(seen_m)} manifests, {len(seen_b)} blobs')