import base64
import hashlib
import hmac
import io
import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

from sns_core.clients.weverse import WeverseAPI, VideoUnavailable, download_url, download_video


class WeverseTest(unittest.TestCase):
    @patch('sns_core.clients.weverse.time.time', return_value=1234.0)
    @patch('sns_core.clients.weverse.requests.get')
    def test_fetch_post_signs_anonymous_request_and_preserves_order(self, get, _clock):
        html = Mock(text='<script src="https://cdn-v2pstatic.weverse.io/weverse3/app.js"></script>')
        bundle = Mock(text='bt=o(()=>Qe(()=>"test-key"')
        post = {'postId': '1-123', 'orderedAttachments': [{'type': 'photo'}, {'type': 'video'}]}
        response = Mock(); response.json.return_value = post
        get.side_effect = [html, bundle, response]
        self.assertEqual(post, WeverseAPI().fetch_post('1-123'))
        url = get.call_args.args[0]
        parsed = urlsplit(url); query = parse_qs(parsed.query)
        self.assertEqual('/wev-web/wevweb/post/v1.0/post-1-123', parsed.path)
        self.assertEqual(['postV1'], query['fieldSet'])
        self.assertEqual(['recommendProductSlot,attachment.pollTranslate()'], query['fields'])
        raw = parsed.query.split('&wmd=')[0]
        path = '/post/v1.0/post-1-123?' + raw
        expected = base64.b64encode(hmac.new(b'test-key', (path[:255] + '1234000').encode(), hashlib.sha1).digest()).decode()
        self.assertEqual([expected], query['wmd'])
        self.assertNotIn('Authorization', get.call_args.kwargs.get('headers', {}))

    def test_invalid_post_id_rejected(self):
        for value in ('../1', '1-2/abc', '１２-3', ''):
            with self.subTest(value=value), self.assertRaises(ValueError):
                WeverseAPI().fetch_post(value)

    @patch('sns_core.clients.weverse.requests.get')
    def test_download_rejects_untrusted_and_redirect(self, get):
        for url in ('http://weverse-rmcnmv.akamaized.net/a', 'https://weverse-rmcnmv.akamaized.net.evil/a', 'https://user@weverse-rmcnmv.akamaized.net/a'):
            with self.subTest(url=url), self.assertRaises(VideoUnavailable):
                download_url(url, io.BytesIO(), 100)
        get.assert_not_called()
        response = Mock(status_code=302); get.return_value.__enter__.return_value = response
        with self.assertRaises(VideoUnavailable):
            download_url('https://weverse-rmcnmv.akamaized.net/a', io.BytesIO(), 100)
        self.assertFalse(get.call_args.kwargs['allow_redirects'])

    @patch('sns_core.clients.weverse.requests.get')
    def test_download_enforces_limit_and_mp4(self, get):
        response = Mock(status_code=200, headers={}); get.return_value.__enter__.return_value = response
        response.iter_content.return_value = [b'0000ftyp', b'1234']
        self.assertFalse(download_url('https://weverse-rmcnmv.akamaized.net/a', io.BytesIO(), 10))
        response.iter_content.return_value = [b'not video']
        with self.assertRaises(VideoUnavailable):
            download_url('https://weverse-rmcnmv.akamaized.net/a', io.BytesIO(), 100)

    @patch('sns_core.clients.weverse.download_url')
    def test_download_video_tries_candidates_in_order_and_resets_file(self, download):
        api = Mock(); api.video_urls.return_value = ['first', 'second']
        file = io.BytesIO(b'old')
        def write(url, output, limit):
            self.assertEqual(b'', output.getvalue())
            output.write(url.encode())
            return url == 'second'
        download.side_effect = write
        self.assertTrue(download_video(api, {}, file, 100))
        self.assertEqual(['first', 'second'], [c.args[0] for c in download.call_args_list])
        self.assertEqual(b'second', file.getvalue())

    @patch('sns_core.clients.weverse.requests.get')
    def test_video_urls_sorted_by_bandwidth(self, get):
        inkey = Mock(status_code=200); inkey.json.return_value = {'inKey': 'key', 'serviceId': 'service'}
        playback = Mock(status_code=200); playback.json.return_value = {'MPD': [{'Period': [{'AdaptationSet': [{'@mimeType': 'video/mp4', 'Representation': [{'@bandwidth': '10', 'BaseURL': ['low']}, {'@bandwidth': '20', 'BaseURL': ['high']}]}]}]}]}
        get.side_effect = [inkey, playback]
        api = WeverseAPI(); api._key = b'test-key'
        self.assertEqual(['high', 'low'], api.video_urls({'videoId': '1-2', 'uploadInfo': {'videoId': 'ABC'}}))


if __name__ == '__main__':
    unittest.main()
