"""Collect public-source leads into the repository's editorial issue queue."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from html import unescape
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
import subprocess
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from urllib.request import Request, urlopen
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[1]
PEOPLE = json.loads((ROOT / 'src/data/people.json').read_text())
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


def normalized(url):
    parsed = urlsplit(unescape(url.strip()))
    if parsed.scheme not in ('http', 'https') or not parsed.hostname:
        return ''
    host = parsed.hostname.removeprefix('www.')
    host = {'twitter.com': 'x.com', 'mobile.twitter.com': 'x.com', 'threads.net': 'threads.com'}.get(host, host)
    query = [(k, v) for k, v in parse_qsl(parsed.query) if not k.startswith('utm_') and k not in ('fbclid', 'ref_src')]
    route = parsed.path.rstrip('/')
    if host == 'x.com' and (m := re.search(r'/status/(\d+)', route)):
        return 'https://x.com/i/status/' + m[1]
    if host == 'reddit.com' and (m := re.search(r'/comments/([a-z0-9]+)', route)):
        return 'https://reddit.com/comments/' + m[1]
    return urlunsplit(('https', host, route, urlencode(sorted(query)), ''))


class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.urls = []

    def handle_starttag(self, tag, attrs):
        href = dict(attrs).get('href') or ''
        if tag == 'a' and (urlsplit(href).hostname or '').removeprefix('www.') in SOCIAL:
            self.urls.append(href)


def feed(name, url):
    rows = []
    for item in ElementTree.fromstring(read(url)).findall('./channel/item')[:50]:
        title, url = item.findtext('title', ''), item.findtext('link', '')
        body = ' '.join((item.findtext('description', ''), item.findtext('{http://purl.org/rss/1.0/modules/content/}encoded', '')))
        found = [p['name'] for p in PEOPLE if p['english'].casefold() in unescape(title + ' ' + body).casefold()]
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


def known_issues():
    endpoint = 'repos/' + REPO + '/issues?state=all&labels=candidate&per_page=100'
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
    published = json.loads((ROOT / 'src/data/quotes.json').read_text())
    reviewed = {normalized(q[field]) for q in published for field in ('url', 'sharedUrl')}
    known = {} if args.dry_run else known_issues()
    created = updated = 0
    for key, item in candidates.items():
        if key in reviewed:
            continue
        existing = known.get(key)
        if existing:
            if existing['state'] == 'closed':
                continue
            missing = [s for s in sorted(item['sources']) if s not in existing['body']]
            if missing:
                body = existing['body'] + '\n\n추가 발견 경로\n' + '\n'.join('- ' + s for s in missing)
                gh('--method', 'PATCH', 'repos/' + REPO + '/issues/' + str(existing['number']), data={'body': body})
                updated += 1
        elif created < 12:
            body = (f'<!-- candidate: {key} -->\n### 게시물 URL\n\n{item["url"]}\n\n### 인물\n\n'
                    + ', '.join(sorted(item['speakers'])) + '\n\n### 발견 경로\n\n'
                    + '\n'.join('- ' + s for s in sorted(item['sources'])))
            title = '[후보] ' + ' '.join(item['title'].split())[:160]
            if not args.dry_run:
                gh('--method', 'POST', 'repos/' + REPO + '/issues', data={'title': title, 'body': body, 'labels': ['candidate']})
            created += 1
    print(f'후보 {len(candidates)}건 · 신규 {created}건 · 경로 추가 {updated}건 · 수집원 오류 {len(failures)}건')


if __name__ == '__main__':
    main()
