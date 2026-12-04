import unittest
from unittest.mock import patch
from scripts import collect


class CollectorTests(unittest.TestCase):
    def test_profiles_are_not_shared_posts(self):
        parser = collect.Links()
        parser.feed('<a href="https://x.com/host">host</a>'
                    '<a href="https://threads.net/@artist/post/abc">post</a>'
                    '<a href="https://x.com/host/status/12345">interview</a>')
        self.assertEqual(parser.urls, [
            'https://threads.net/@artist/post/abc', 'https://x.com/host/status/12345'])

    def test_episode_mentions_do_not_make_someone_the_guest(self):
        payload = b'<rss><channel><item><title>Interview with DHH</title><link>https://example.org/talk</link><description>AI and Elon Musk</description></item></channel></rss>'
        with patch.object(collect, 'read', return_value=payload):
            self.assertEqual(collect.feed('Lex Fridman', 'https://example.org/'), [])

    def test_dry_run_compares_existing_queue_without_writes(self):
        url = 'https://example.org/interview'
        known = {collect.normalized(url): {'state': 'closed', 'number': 1, 'body': url}}
        row = [(url, 'interview', ['얀 르쿤'], ['https://x.com/host/status/12345'])]
        with (patch.object(collect, 'known_issues', return_value=known),
              patch.object(collect, 'FEEDS', {'feed': 'https://example.org'}),
              patch.object(collect, 'PEOPLE', []),
              patch.object(collect, 'feed', return_value=row),
              patch.object(collect, 'gh') as gh,
              patch('sys.argv', ['collect', '--dry-run'])):
            collect.main()
            gh.assert_not_called()
