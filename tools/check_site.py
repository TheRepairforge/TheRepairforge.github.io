#!/usr/bin/env python3
"""Checks on the built site (_site/). Exit 1 on any problem: the deploy stops there.

    python tools/check_site.py            # offline checks
    python tools/check_site.py --online   # + GitHub README anchors, YouTube videos, release tags
    python tools/check_site.py --fetched  # after fetch_firmware.py + fetch_vendor.py (deploy)

Offline: identical nav and footer on every page; no em-dash or en-dash in our copy (the strings
quoted for translation review are product data and are skipped); every internal link and anchor
resolves; every page has a title, a description, a canonical matching its path and an og:image;
sitemap.xml lists exactly the indexable pages; every local image exists; hreflang sets are
reciprocal and match <html lang>; a page in another language links every platform page.
Online: every github.com/<owner>/<repo>[/blob/main/<file>]#anchor points at a heading that exists
on the default branch; every YouTube video is still public (oEmbed); every platform entry's
release tag is a public, non-prerelease Release of its line (D40 point 4).
Fetched: /vendor/ and /firmware/ are copied in at deploy time, after the first check, so they are
skipped until --fetched; then every script, every flasher manifest and every part it lists exists.
"""
import argparse, glob, io, json, os, re, sys, urllib.error, urllib.parse, urllib.request
import yaml

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SITE = os.path.join(HERE, '_site')
problems = []


def pages():
    out = {}
    for f in glob.glob(os.path.join(SITE, '**', '*.html'), recursive=True):
        rel = os.path.relpath(f, SITE).replace(os.sep, '/')
        url = '/' + (rel[:-len('index.html')] if rel.endswith('index.html') else rel)
        out[url] = io.open(f, encoding='utf-8').read()
    return out


def visible_text(html):
    html = re.sub(r'<div class="tr-table".*?</div>\s*(?=</details>)', ' ', html, flags=re.S)  # product data
    html = re.sub(r'<(script|style)\b.*?</\1>', ' ', html, flags=re.S)
    return re.sub(r'<[^>]+>', ' ', html)


FETCHED = ('/vendor/', '/firmware/')   # copied into _site/ at deploy time (fetch_vendor/fetch_firmware)


def check_fetched(P):
    n = 0
    for u, s in P.items():
        for path in re.findall(r'\bsrc="(/vendor/[^"#?]*)"', s):
            if not os.path.exists(os.path.join(SITE, path.lstrip('/'))):
                problems.append(f'{u}: missing {path}')
        for path in re.findall(r'\bmanifest="(/firmware/[^"]+)"', s):
            f = os.path.join(SITE, path.lstrip('/'))
            if not os.path.exists(f):
                problems.append(f'{u}: missing flasher manifest {path}'); continue
            n += 1
            for b in json.load(io.open(f, encoding='utf-8'))['builds']:
                for part in b['parts']:
                    if not os.path.exists(os.path.join(os.path.dirname(f), part['path'])):
                        problems.append(f'{path}: missing part {part["path"]}')
    print(f'fetched: {n} flasher manifests checked')


def check_languages(P, base, slugs):
    """hreflang: a set names its own page under its own language and an x-default, and every page it
    names is indexable and carries the same set. A non-English page links every /<slug>/."""
    def alts(s):
        return dict(re.findall(r'<link rel="alternate" hreflang="([^"]+)" href="([^"]+)">', s))
    for u, s in P.items():
        m = re.search(r'<html lang="([^"]+)">', s)
        lang, a = m.group(1) if m else '', alts(s)
        if not lang:
            problems.append(f'{u}: no <html lang>')
        if a:
            if a.get(lang) != base + u: problems.append(f'{u}: hreflang set does not name the page itself as {lang}')
            if 'x-default' not in a: problems.append(f'{u}: hreflang set has no x-default')
            for code, href in a.items():
                t = P.get(href[len(base):]) if href.startswith(base) else None
                if t is None: problems.append(f'{u}: hreflang {code} points at no page ({href})')
                elif 'content="noindex"' in t or alts(t) != a: problems.append(f'{u}: hreflang {code} is not reciprocal ({href})')
        if lang not in ('', 'en'):
            if not a: problems.append(f'{u}: lang {lang} without an hreflang set')
            body = re.search(r'<main>.*?</main>', s, re.S).group(0)
            for slug in slugs:
                if f'href="/{slug}/"' not in body: problems.append(f'{u}: does not link the platform page /{slug}/')


def check_offline(P, base):
    ids = {u: set(re.findall(r'\bid="([^"]+)"', s)) for u, s in P.items()}
    navs = {re.search(r'<nav class="nav".*?</nav>', s, re.S).group(0).replace(' aria-current="page"', '') for s in P.values()}
    foots = {re.search(r'<footer.*?</footer>', s, re.S).group(0) for s in P.values()}
    if len(navs) != 1: problems.append(f'nav differs between pages ({len(navs)} variants)')
    if len(foots) != 1: problems.append(f'footer differs between pages ({len(foots)} variants)')
    indexable = set()
    for u, s in P.items():
        if re.search(r'[—–]', visible_text(s)):
            problems.append(f'{u}: em-dash or en-dash in visible copy')
        if not re.search(r'<title>[^<]+</title>', s): problems.append(f'{u}: no <title>')
        if 'name="robots" content="noindex"' in s:
            continue
        indexable.add(u)
        if not re.search(r'<meta name="description" content="[^"]+">', s): problems.append(f'{u}: no description')
        can = re.search(r'<link rel="canonical" href="([^"]+)">', s)
        if not can or can.group(1) != base + u: problems.append(f'{u}: canonical missing or not {base + u}')
        if 'property="og:image"' not in s: problems.append(f'{u}: no og:image')
        for h in re.findall(r'(?:href|src)="(/[^"#?]*)(?:[?][^"#]*)?(?:#([^"]*))?"', s):
            path, frag = h
            if path.startswith(FETCHED):
                continue   # checked by --fetched, once the deploy has copied them in
            if path.startswith('/assets/') or path.startswith('/translate/files/') or path.endswith(('.xml', '.txt')):
                if not os.path.exists(os.path.join(SITE, path.lstrip('/'))):
                    problems.append(f'{u}: missing file {path}')
                continue
            target = path if path in P else None
            if target is None:
                problems.append(f'{u}: broken link {path}')
            elif frag and frag not in ids[target]:
                problems.append(f'{u}: broken anchor {path}#{frag}')
        for frag in re.findall(r'href="#([^"]+)"', s):
            if frag not in ids[u]: problems.append(f'{u}: broken anchor #{frag}')
    sm = io.open(os.path.join(SITE, 'sitemap.xml'), encoding='utf-8').read()
    listed = {l[len(base):] for l in re.findall(r'<loc>([^<]+)</loc>', sm)}
    if listed != indexable:
        problems.append(f'sitemap mismatch: missing {sorted(indexable - listed)}, extra {sorted(listed - indexable)}')


def gh_slug(heading):
    s = heading.strip().lower()
    s = re.sub(r'[^\w\- ]', '', s)
    return s.replace(' ', '-')


def get(url):
    headers = {'User-Agent': 'check_site', 'Accept': 'application/vnd.github+json'}
    # Authenticated, the API allows 1000 requests/hour for this repository; anonymous, 60/hour
    # shared with every job on the runner's IP, which fails a run now and then with a 403.
    if os.environ.get('GITHUB_TOKEN') and urllib.parse.urlparse(url).hostname == 'api.github.com':
        headers['Authorization'] = 'Bearer ' + os.environ['GITHUB_TOKEN']
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read().decode('utf-8')


def check_online(P, owner):
    links = set()
    for s in P.values():
        links |= set(re.findall(rf'href="https://github\.com/{owner}/([\w.-]+)(?:/blob/main/([^"#]+))?#([^"]+)"', s))
    cache = {}
    for repo, path, frag in sorted(links):
        path = path or 'README.md'
        key = (repo, path)
        if key not in cache:
            try:
                md = get(f'https://raw.githubusercontent.com/{owner}/{repo}/main/{path}')
                cache[key] = {gh_slug(h) for h in re.findall(r'^#{1,6}\s+(.+?)\s*#*\s*$', md, re.M)}
            except urllib.error.HTTPError as e:
                problems.append(f'{repo}/{path}: HTTP {e.code}'); cache[key] = set()
        if frag not in cache[key]:
            problems.append(f'anchor gone: {repo}/{path}#{frag}')
    # A file linked at "latest" must be attached again to every Release (the build guide PDFs).
    files = {u for s in P.values() for u in re.findall(rf'href="(https://github\.com/{owner}/[\w.-]+/releases/(?:latest/)?download/[^"]+)"', s)}
    for u in sorted(files):
        try:
            urllib.request.urlopen(urllib.request.Request(u, headers={'User-Agent': 'check_site'}, method='HEAD'), timeout=30).close()
        except urllib.error.HTTPError as e:
            problems.append(f'release file gone: {u} (HTTP {e.code})')
    vids = set()
    for s in P.values():
        vids |= set(re.findall(r'youtu\.be/([\w-]{11})', s))
    for v in sorted(vids):
        try:
            get('https://www.youtube.com/oembed?format=json&url=' + urllib.parse.quote(f'https://youtu.be/{v}'))
        except urllib.error.HTTPError as e:
            problems.append(f'video {v}: not public (HTTP {e.code})')
    for f in sorted(glob.glob(os.path.join(HERE, 'platforms', '*.yml'))):
        p = yaml.safe_load(io.open(f, encoding='utf-8'))
        repo, tag = p['line']['repo'], p['line']['release']
        try:
            rel = json.loads(get(f'https://api.github.com/repos/{owner}/{repo}/releases/tags/{tag}'))
            if rel.get('draft') or rel.get('prerelease'):
                problems.append(f'{p["slug"]}: {repo} {tag} is a draft or prerelease')
        except urllib.error.HTTPError as e:
            problems.append(f'{p["slug"]}: {repo} {tag} is not a public Release (HTTP {e.code})')
    print(f'online: {len(links)} README anchors, {len(files)} release files, {len(vids)} videos checked')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--online', action='store_true')
    ap.add_argument('--fetched', action='store_true')
    args = ap.parse_args()
    if not os.path.isdir(SITE):
        sys.exit('no _site/: run build.py first')
    site = yaml.safe_load(io.open(os.path.join(HERE, 'site.yml'), encoding='utf-8'))
    P = pages()
    check_offline(P, site['base_url'])
    check_languages(P, site['base_url'], [yaml.safe_load(io.open(f, encoding='utf-8'))['slug']
                                          for f in sorted(glob.glob(os.path.join(HERE, 'platforms', '*.yml')))])
    if args.online:
        check_online(P, site['github_owner'])
    if args.fetched:
        check_fetched(P)
    print(f'{len(P)} pages checked')
    if problems:
        print(f'{len(problems)} problem(s):')
        for p in problems:
            print('  - ' + p)
        sys.exit(1)
    print('all clean')


if __name__ == '__main__':
    main()
