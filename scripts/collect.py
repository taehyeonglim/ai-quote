"""Collect public-source leads into the repository's editorial issue queue."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from html import unescape
from html.parser import HTMLParser
import json
import os
import re
import subprocess
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from urllib.request import Request, urlopen
from xml.etree import ElementTree

if __package__:
    from .people import PEOPLE, aliases, name_in
else:  # python3 scripts/collect.py in the scheduled GitHub workflow
    from people import PEOPLE, aliases, name_in
REPO = os.getenv('GITHUB_REPOSITORY', 'taehyeonglim/ai-quote')
FEEDS = {
    'Lex Fridman': 'https://lexfridman.com/feed/podcast/',
    'BBC Technology': 'https://feeds.bbci.co.uk/news/technology/rss.xml',
    'The Guardian': 'https://www.theguardian.com/technology/artificialintelligenceai/rss',
}
SOCIAL = {'x.com', 'twitter.com', 'threads.net', 'threads.com', 'reddit.com', 'redd.it'}


AI_TERMS = re.compile(r'\b(ai|agi|artificial intelligence|machine learning|deep learning|neural|llms?|robotics|xai|grok|openai|chatgpt|deepmind|alphafold|alphago|world models?|superintelligence|intelligence age)\b', re.I)


def read(url):
    request = Request(url, headers={'User-Agent': 'AIQuoteArchive/1.0 (+https://github.com/' + REPO + ')'})
    with urlopen(request, timeout=25) as response:
        return response.read()


def social_post_key(url):
    """Return a profile-independent identity for a concrete X or Threads post."""
    try:
        parsed = urlsplit(url.strip())
        host = (parsed.hostname or '').lower().removeprefix('www.')
        if parsed.scheme not in ('http', 'https') or parsed.username or parsed.password or parsed.port or '\\' in url:
            return None
    except (ValueError, AttributeError):
        return None
    if host in ('x.com', 'twitter.com', 'mobile.twitter.com', 'mobile.x.com'):
        match = re.fullmatch(r'/(?:[A-Za-z0-9_]+/status|i/web/status)/(\d+)(?:/(?:photo|video)/\d+)?/?', parsed.path)
        if match:
            return 'x', match[1]
    if host in ('threads.com', 'threads.net'):
        match = re.fullmatch(r'/(?:@[A-Za-z0-9._]+/post|t)/([A-Za-z0-9_-]+)/?', parsed.path)
        if match:
            return 'threads', match[1]
    return None


def candidate_url(body):
    match = re.search(r'^### 게시물 URL\s*\n\s*(https?://[^\s<>]+)', body or '', re.M)
    return match[1] if match else ''


def normalized(url):
    parsed = urlsplit(unescape(url.strip()))
    if parsed.scheme not in ('http', 'https') or not parsed.hostname:
        return ''
    host = parsed.hostname.removeprefix('www.')
    host = {'twitter.com': 'x.com', 'mobile.twitter.com': 'x.com', 'threads.net': 'threads.com'}.get(host, host)
    query = [(k, v) for k, v in parse_qsl(parsed.query) if not k.startswith('utm_') and k not in ('fbclid', 'ref_src')]
    route = parsed.path.rstrip('/')
    social = social_post_key(url)
    if social:
        prefix = 'https://x.com/i/status/' if social[0] == 'x' else 'https://threads.com/t/'
        return prefix + social[1]
    if host == 'reddit.com' and (m := re.search(r'/comments/([a-z0-9]+)', route)):
        return 'https://reddit.com/comments/' + m[1]
    return urlunsplit(('https', host, route, urlencode(sorted(query)), ''))


class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.urls = []

    def handle_starttag(self, tag, attrs):
        href = dict(attrs).get('href') or ''
        if tag == 'a' and is_social_post(href):
            self.urls.append(href)


def is_social_post(url):
    parsed = urlsplit(url)
    host = (parsed.hostname or '').removeprefix('www.')
    if host not in SOCIAL:
        return False
    if host == 'redd.it':
        return bool(re.fullmatch(r'/[a-zA-Z0-9]+/?', parsed.path))
    if host == 'reddit.com':
        return '/comments/' in parsed.path
    if host.startswith('threads.'):
        return '/post/' in parsed.path or parsed.path.startswith('/t/')
    return bool(re.search(r'/status/\d+(?:/|$)', parsed.path))


def feed(name, url):
    rows = []
    for item in ElementTree.fromstring(read(url)).findall('./channel/item')[:50]:
        title, url = item.findtext('title', ''), item.findtext('link', '')
        body = ' '.join((item.findtext('description', ''), item.findtext('{http://purl.org/rss/1.0/modules/content/}encoded', '')))
        # Guest names appear in the episode title. Its extensive show notes often
        # mention other researchers who did not participate in the interview.
        attribution = title if name == 'Lex Fridman' else unescape(title + ' ' + body)
        found = [p['name'] for p in PEOPLE if name_in(attribution, aliases(p))]
        if found and normalized(url) and AI_TERMS.search(title + " " + body):
            links = Links()
            links.feed(body)
            rows.append((url, title, found, [name, *dict.fromkeys(links.urls)]))
    return rows


def hacker_news(person):
    since = int((datetime.now(timezone.utc) - timedelta(days=7)).timestamp())
    params = urlencode({'query': person['english'], 'tags': 'story', 'numericFilters': 'created_at_i>' + str(since), 'hitsPerPage': 20})
    hits = json.loads(read('https://hn.algolia.com/api/v1/search_by_date?' + params))['hits']
    result = []
    for row in hits:
        thread = 'https://news.ycombinator.com/item?id=' + row['objectID']
        url = row.get('url') or thread
        if normalized(url) and AI_TERMS.search(' '.join([row['title'], row.get('story_text') or '', url])):
            result.append((url, row['title'], [person['name']], [thread]))
    return result


def gh(*args, data=None):
    cmd = ['gh', 'api', *args]
    if data is not None:
        cmd += ['--input', '-']
    return subprocess.check_output(cmd, input=json.dumps(data) if data is not None else None, text=True)


def known_issues(repo=REPO):
    endpoint = 'repos/' + repo + '/issues?state=all&labels=candidate&per_page=100'
    pages = json.loads(gh('--paginate', '--slurp', endpoint))
    known = {}
    for page in pages:
        for issue in page:
            body = issue.get('body') or ''
            match = re.search(r'<!-- candidate: (\S+) -->|### 게시물 URL\s+(https?://\S+)', body)
            if match:
                key = normalized(match[1] or match[2])
                known.setdefault(key, issue)
    return known


def upsert_candidate(item, known, *, dry_run=False, reopen=True, repo=REPO):
    """Reuse the same issue for both the cloud feeds and the local discovery agent."""
    key = normalized(item['url'])
    existing = known.get(key)
    if existing:
        missing = [s for s in sorted(set(item['sources'])) if s not in (existing.get('body') or '')]
        if not missing:
            return 'existing', existing
        body = existing['body'] + '\n\n추가 발견 경로\n' + '\n'.join('- ' + s for s in missing)
        data = {'body': body}
        if reopen:
            data['state'] = 'open'
        if not dry_run:
            endpoint = 'repos/' + repo + '/issues/' + str(existing['number'])
            gh('--method', 'PATCH', endpoint, data=data)
        issue = {**existing, **data}
        known[key] = issue
        return 'updated', issue
    body = (f'<!-- candidate: {key} -->\n### 게시물 URL\n\n{item["url"]}\n\n### 인물\n\n'
            + ', '.join(sorted(item['speakers'])))
    if item.get('authorConfirmed') and item.get('account'):
        body += '\n\n### 공유 계정\n\n' + item['platform'] + ' · `' + item['account'] + '`'
    if item.get('postedAt'):
        body += '\n\n### 소셜 게시일\n\n' + item['postedAt'][:10]
    body += '\n\n### 발견 경로\n\n' + '\n'.join('- ' + s for s in sorted(set(item['sources'])))
    data = {'title': '[후보] ' + ' '.join(item['title'].split())[:160], 'body': body, 'labels': ['candidate']}
    issue = {**data, 'state': 'open', 'number': None}
    if not dry_run:
        issue = json.loads(gh('--method', 'POST', 'repos/' + repo + '/issues', data=data))
    known[key] = issue
    return 'created', issue


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--dry-run', action='store_true')
    args = parser.parse_args()
    jobs = [(name, feed, (name, url)) for name, url in FEEDS.items()]
    jobs += [('HN / ' + p['english'], hacker_news, (p,)) for p in PEOPLE]
    candidates, failures = {}, []
    with ThreadPoolExecutor(max_workers=5) as pool:
        pending = [(name, pool.submit(fn, *params)) for name, fn, params in jobs]
        for name, future in pending:
            try:
                rows = future.result()
                print(f'{name}: {len(rows)}')
                for url, title, speakers, sources in rows:
                    key = normalized(url)
                    item = candidates.setdefault(key, dict(url=url, title=title, speakers=set(), sources=set()))
                    item['speakers'].update(speakers)
                    item['sources'].update(sources)
            except Exception as error:
                print(f'::warning::{name}: {error}')
                failures.append(name)
    if len(failures) == len(jobs):
        raise SystemExit('All sources failed')
    # One interview can contain multiple distinct statements. The editor
    # deduplicates utterances; the collector deduplicates discovery issues.
    known = known_issues()
    created = updated = 0
    for key, item in candidates.items():
        if key not in known and created >= 12:
            continue
        action, _ = upsert_candidate(item, known, dry_run=args.dry_run)
        created += int(action == 'created')
        updated += int(action == 'updated')
    print(f'후보 {len(candidates)}건 · 신규 {created}건 · 경로 추가 {updated}건 · 수집원 오류 {len(failures)}건')


if __name__ == '__main__':
    main()
