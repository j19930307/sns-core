import base64
import hashlib
import hmac
import re
import time
from urllib.parse import quote, urlencode

import requests

from urllib.parse import urlsplit

HEADERS = {'User-Agent': 'Mozilla/5.0', 'Referer': 'https://weverse.io/'}
BUNDLE = re.compile(r'https://cdn-v2pstatic\.weverse\.io/weverse3/[^\"\s<>]+\.js')
SIGNING = re.compile(r'''bt=o\(\(\)=>Qe\(\(\)=>["']([^"']+)["']''')


class WeverseAPI:
    def __init__(self):
        self._key = None

    def _get(self, url):
        response = requests.get(url, headers=HEADERS, timeout=30)
        response.raise_for_status()
        return response

    def _signing_key(self):
        if self._key is None:
            html = self._get('https://weverse.io/').text
            for url in dict.fromkeys(BUNDLE.findall(html)):
                match = SIGNING.search(self._get(url).text)
                if match:
                    self._key = match.group(1).encode()
                    break
            if self._key is None:
                raise RuntimeError('Cannot locate active Weverse web signing configuration')
        return self._key

    def _signed_url(self, endpoint, params):
        query = urlencode(sorted(params.items()), quote_via=quote, safe='')
        path = f'{endpoint}?{query}'
        stamp = str(int(time.time() * 1000))
        signature = base64.b64encode(hmac.new(self._signing_key(), (path[:255] + stamp).encode(), hashlib.sha1).digest()).decode()
        return 'https://global.apis.naver.com/wev-web/wevweb' + path + '&' + urlencode({'wmd': signature, 'wmsgpad': stamp}, quote_via=quote)

    def video_urls(self, data):
        video_id = data.get('videoId') if isinstance(data, dict) else None
        upload = data.get('uploadInfo') if isinstance(data, dict) else None
        vod_id = upload.get('videoId') if isinstance(upload, dict) else None
        if not isinstance(video_id, str) or not re.fullmatch(r'[0-9]+-[0-9]+', video_id) or not isinstance(vod_id, str) or not re.fullmatch(r'[A-Za-z0-9]+', vod_id):
            raise VideoUnavailable('Video metadata unavailable')
        params = {'appId': 'be4d79eb8fc7bd008ee82c8ec4ff6fd4', 'language': 'zh-tw', 'os': 'WEB', 'platform': 'WEB', 'wpf': 'pc', 'videoId': vod_id}
        try:
            signed = self._signed_url(f'/cvideo/v1.0/cvideo-{video_id}/inKey', params)
            response = requests.get(signed, headers=HEADERS, timeout=30, allow_redirects=False)
            if response.status_code in (404, 410):
                raise VideoUnavailable('Video unavailable')
            if 300 <= response.status_code < 400:
                raise RuntimeError('Weverse video request failed')
            response.raise_for_status()
            info = response.json()
            response = requests.get('https://apis.naver.com/neonplayer/vodplay/v3/playback/' + vod_id,
                                    params={'key': info['inKey'], 'sid': info['serviceId'], 'devt': 'html5_pc', 'prv': 'N', 'lc': 'en', 'cpl': 'en', 'adi': '[{"adSystem":"null"}]', 'adu': '/'},
                                    timeout=30, allow_redirects=False)
            if response.status_code in (404, 410):
                raise VideoUnavailable('Video unavailable')
            if 300 <= response.status_code < 400:
                raise RuntimeError('Weverse video request failed')
            response.raise_for_status()
            data = response.json()
            sets = data['MPD'][0]['Period'][0]['AdaptationSet']
            candidates = []
            for item in sets:
                if item.get('@mimeType') == 'video/mp4':
                    for rep in item.get('Representation', []):
                        urls = rep.get('BaseURL')
                        if isinstance(urls, list) and urls and isinstance(urls[0], str):
                            candidates.append((int(rep.get('@bandwidth', 0)), urls[0]))
            if not candidates:
                raise VideoUnavailable('Video unavailable')
            return [url for _, url in sorted(candidates, reverse=True)]
        except (requests.RequestException, KeyError, TypeError, ValueError, IndexError):
            raise RuntimeError('Weverse video request failed') from None

    def fetch_post(self, post_id):
        """Fetch one anonymous public post, retaining orderedAttachments as returned."""
        if not isinstance(post_id, str) or not re.fullmatch(r'[0-9]+-[0-9]+', post_id):
            raise ValueError('Invalid post ID')
        params = {'appId': 'be4d79eb8fc7bd008ee82c8ec4ff6fd4', 'language': 'zh-tw',
                  'os': 'WEB', 'platform': 'WEB', 'wpf': 'pc', 'fieldSet': 'postV1',
                  'fields': 'recommendProductSlot,attachment.pollTranslate()'}
        try:
            payload = self._get(self._signed_url(f'/post/v1.0/post-{post_id}', params)).json()
            if not isinstance(payload, dict) or payload.get('postId') != post_id:
                raise ValueError('invalid post')
            return payload
        except (requests.RequestException, KeyError, TypeError, ValueError):
            raise RuntimeError('Weverse API request or response failed') from None

    def fetch(self, community):
        return self.fetch_page(community)['data']

    def fetch_page(self, community, after=None):
        if not isinstance(community, str) or not community.isdecimal():
            raise ValueError('Invalid community ID')
        params = {'appId': 'be4d79eb8fc7bd008ee82c8ec4ff6fd4', 'language': 'zh-tw', 'os': 'WEB', 'platform': 'WEB', 'wpf': 'pc'}
        if after is None:
            params['fields'] = 'artistPosts.fieldSet(postsV1).limit(20),artistMembers.filterType(MOMENT).fieldSet(artistMembersV1)'
            endpoint = f'/community/v1.0/community-{community}/ARTIST/tabContent'
        else:
            if not isinstance(after, str) or not after:
                raise ValueError('Invalid page cursor')
            params.update({'fieldSet': 'postsV1', 'limit': '20', 'pagingType': 'CURSOR', 'after': after})
            endpoint = f'/post/v1.0/community-{community}/artistTabPosts'
        try:
            url = self._signed_url(endpoint, params)
            payload = self._get(url).json()
            page = payload['content']['artistPosts'] if after is None else payload
            if not isinstance(page, dict) or not isinstance(page['data'], list):
                raise ValueError('invalid posts')
            return page
        except (requests.RequestException, KeyError, TypeError, ValueError):
            raise RuntimeError('Weverse API request or response failed') from None




MAX_BYTES = 8 * 1024 * 1024
CDN_HOST = 'weverse-rmcnmv.akamaized.net'


class VideoUnavailable(Exception):
    """Permanently unavailable or unsafe video metadata."""


def download_url(url, file, limit):
    try:
        parsed = urlsplit(url)
        if (parsed.scheme != 'https' or parsed.netloc != CDN_HOST or not parsed.path.startswith('/')
                or any(c.isspace() or ord(c) < 32 or c == '\\' for c in url)):
            raise VideoUnavailable('Untrusted video URL')
    except (TypeError, ValueError):
        raise VideoUnavailable('Untrusted video URL') from None
    try:
        with requests.get(url, stream=True, timeout=(10, 30), allow_redirects=False) as response:
            if 300 <= response.status_code < 400:
                raise VideoUnavailable('Video redirect rejected')
            if response.status_code in (404, 410):
                raise VideoUnavailable('Video unavailable')
            response.raise_for_status()
            length = response.headers.get('Content-Length')
            if length is not None and int(length) > limit:
                return False
            total = 0
            for chunk in response.iter_content(chunk_size=65536):
                total += len(chunk)
                if total > limit:
                    return False
                file.write(chunk)
            if total < 8:
                raise VideoUnavailable('Invalid video')
            file.seek(0)
            if file.read(8)[4:8] != b'ftyp':
                raise VideoUnavailable('Invalid video')
            file.seek(0)
            return True
    except (requests.RequestException, ValueError):
        raise RuntimeError('Weverse video download failed') from None


def download_video(api, data, file, limit=MAX_BYTES):
    for url in api.video_urls(data):
        file.seek(0)
        file.truncate()
        if download_url(url, file, limit):
            return True
    return False


def artist_document_id(name: str) -> str:
    """Normalize an artist name into a safe Firestore document ID."""
    cleaned = ''.join(c for c in name.replace('/', '_') if ord(c) >= 32 and ord(c) != 127)
    cleaned = cleaned.encode('utf-8')[:1500].decode('utf-8', errors='ignore')
    return 'artist' if cleaned in ('', '.', '..') or re.fullmatch(r'__.*__', cleaned) else cleaned
