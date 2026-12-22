import io
import unittest
from datetime import datetime, timezone
from unittest.mock import Mock, patch

from sns_core.clients import discord_cards
from sns_core.clients.weverse import artist_document_id
from sns_core.models import PostAuthor, SocialPost
from sns_core.platform_types import SocialPlatform
from sns_core.utils import media


class DiscordCardsCoreTests(unittest.TestCase):
    def setUp(self) -> None:
        if self._testMethodName in ('test_send_social_post_batches_media', 'test_split_messages_reply_to_first_message'):
            lookup = patch.object(discord_cards, '_channel_upload_limit', return_value=20 * 1024 * 1024)
            lookup.start()
            self.addCleanup(lookup.stop)

    def test_failed_lookup_large_video_is_retriable(self) -> None:
        import requests
        sent = Mock()
        def download(item, file, limit):
            return False if limit < 21 * 1024 * 1024 else True
        with patch.dict('os.environ', {'BOT_TOKEN': 'test'}), \
             patch.object(discord_cards.requests, 'get', side_effect=requests.Timeout('secret signed-url')):
            with self.assertRaisesRegex(RuntimeError, 'upload limit') as error:
                discord_cards.send_card_post('123', platform='cosmo', author_name='artist',
                                             media=[('video', 'https://example.test/v?secret')],
                                             post_message=sent, download=download)
        sent.assert_not_called()
        self.assertNotIn('secret', str(error.exception))

    def test_failed_lookup_still_notices_confirmed_unavailable(self) -> None:
        import requests
        sent = Mock()
        def unavailable(item, file, limit):
            raise discord_cards.VideoUnavailable('unavailable')
        with patch.dict('os.environ', {'BOT_TOKEN': 'test'}), \
             patch.object(discord_cards.requests, 'get', side_effect=requests.Timeout('secret')):
            discord_cards.send_card_post('123', platform='cosmo', author_name='artist',
                                         media=[('video', 'a')], post_message=sent, download=unavailable)
        self.assertIn('Video unavailable', str(sent.call_args.kwargs['components']))

    def test_failed_lookup_with_real_http_downloader_detects_oversize(self) -> None:
        import requests
        response = Mock(status_code=200, headers={'Content-Length': str(21 * 1024 * 1024)})
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        def download(item, file, limit):
            return media.download_http_video(item, file, limit, http_get=Mock(return_value=response))
        sent = Mock()
        with patch.dict('os.environ', {'BOT_TOKEN': 'test'}), \
             patch.object(discord_cards.requests, 'get', side_effect=requests.Timeout('secret')):
            with self.assertRaisesRegex(RuntimeError, 'upload limit'):
                discord_cards.send_card_post('123', platform='cosmo', author_name='artist',
                                             media=[('video', 'https://cdn.example/v.mp4?token=secret')],
                                             post_message=sent, download=download)
        sent.assert_not_called()

    def test_verified_default_oversize_is_a_notice(self) -> None:
        sent = Mock()
        with patch.object(discord_cards, '_channel_upload_limit', return_value=20 * 1024 * 1024):
            discord_cards.send_card_post('123', platform='cosmo', author_name='artist',
                                         media=[('video', 'a')], post_message=sent,
                                         download=lambda item, file, limit: False)
        self.assertIn('Video unavailable', str(sent.call_args.kwargs['components']))

    def test_failed_lookup_small_file_still_delivers(self) -> None:
        sent = Mock()
        def download(item, file, limit):
            file.write(b'video')
            return True
        with patch.object(discord_cards, '_channel_upload_limit', return_value=None) as lookup:
            discord_cards.send_card_post('123', platform='cosmo', author_name='artist',
                                         media=[('video', 'a'), ('video', 'b')],
                                         post_message=sent, download=download)
        lookup.assert_called_once_with('123')
        self.assertEqual(len(sent.call_args.kwargs['files']), 2)

    def test_guild_limit_allows_nine_mib_video(self) -> None:
        sent = Mock()
        limits = []
        def download(item, file, limit):
            limits.append(limit)
            file.write(b'x' * (9 * 1024 * 1024))
            return True
        with patch.dict('os.environ', {'BOT_TOKEN': 'test'}), patch.object(discord_cards.requests, 'get') as get:
            get.side_effect = [Mock(json=Mock(return_value={'guild_id': '456'})),
                               Mock(json=Mock(return_value={'premium_tier': 0}))]
            discord_cards.send_card_post('123', platform='cosmo', author_name='artist',
                                         media=[('video', 'https://example.test/v.mp4')],
                                         post_message=sent, download=download)
        self.assertEqual(limits, [20 * 1024 * 1024])
        self.assertEqual(len(sent.call_args.kwargs.get('files', [])), 1)

    def test_lookup_tiers_and_credentials(self) -> None:
        for tier, expected in [(0, 20), (1, 20), (2, 24.5), (3, 24.5)]:
            with self.subTest(tier=tier), patch.dict('os.environ', {'BOT_TOKEN': 'secret'}), \
                 patch.object(discord_cards.requests, 'get') as get:
                get.side_effect = [Mock(json=Mock(return_value={'guild_id': '456'})),
                                   Mock(json=Mock(return_value={'premium_tier': tier}))]
                result = discord_cards._channel_upload_limit('123')
                self.assertEqual(result, int(expected * 1024 * 1024))
                self.assertEqual([call.args[0] for call in get.call_args_list],
                                 [f'{discord_cards.DISCORD_API_BASE}/channels/123',
                                  f'{discord_cards.DISCORD_API_BASE}/guilds/456'])
                self.assertTrue(all(c.kwargs['headers'] == {'Authorization': 'Bot secret'} for c in get.call_args_list))

    def test_lookup_failures_use_default_without_logging_secret(self) -> None:
        import requests
        for failure in [requests.Timeout('secret signed-url'), requests.HTTPError('secret signed-url'),
                        ValueError('secret signed-url')]:
            with self.subTest(failure=type(failure).__name__), patch.dict('os.environ', {'BOT_TOKEN': 'secret'}), \
                 patch.object(discord_cards.requests, 'get', side_effect=failure), self.assertLogs(level='WARNING') as logs:
                self.assertIsNone(discord_cards._channel_upload_limit('123'))
                self.assertNotIn('secret', str(logs.output))
                self.assertNotIn('signed-url', str(logs.output))

    def test_request_budget_splits_in_source_order(self) -> None:
        sent = []
        def download(item, file, limit):
            self.assertEqual(limit, 24 * 1024 * 1024 + 512 * 1024)
            file.write(item.encode() * (13 * 1024 * 1024))
            return True
        def send(**payload):
            sent.append([f.read(1) for f in payload.get('files', [])])
        with patch.object(discord_cards, '_channel_upload_limit', return_value=24 * 1024 * 1024 + 512 * 1024):
            discord_cards.send_card_post('123', platform='cosmo', author_name='artist',
                                         media=[('video', 'a'), ('video', 'b')],
                                         post_message=send, download=download)
        self.assertEqual(sent, [[b'a'], [b'b']])

    def test_send_failure_propagates_without_retry(self) -> None:
        sent = Mock(side_effect=RuntimeError('413'))
        def download(item, file, limit):
            file.write(b'video')
            return True
        with patch.object(discord_cards, '_channel_upload_limit', return_value=20 * 1024 * 1024):
            with self.assertRaisesRegex(RuntimeError, '413'):
                discord_cards.send_card_post('123', platform='cosmo', author_name='artist',
                                             media=[('video', 'a')], post_message=sent, download=download)
        self.assertEqual(sent.call_count, 1)

    def test_no_lookup_if_video_downloader_is_disabled(self) -> None:
        with patch.object(discord_cards, '_channel_upload_limit') as lookup:
            discord_cards.send_card_post('123', platform='cosmo', author_name='artist',
                                         media=[('video', 'a')], post_message=Mock(), download=None)
        lookup.assert_not_called()

    def test_fallback_catches_bad_guild_responses(self) -> None:
        cases = [({'guild_id': None}, None), ({'guild_id': 'invalid/path'}, None),
                 ({'guild_id': '456'}, {'premium_tier': 9}),
                 ({'guild_id': '456'}, {'premium_tier': True})]
        for channel, guild in cases:
            with self.subTest(channel=channel, guild=guild), \
                 patch.dict('os.environ', {'BOT_TOKEN': 'secret'}), \
                 patch.object(discord_cards.requests, 'get') as get:
                get.side_effect = [Mock(json=Mock(return_value=channel)), Mock(json=Mock(return_value=guild))]
                self.assertIsNone(discord_cards._channel_upload_limit('123'))

    def test_per_file_limit_is_not_the_aggregate_limit(self) -> None:
        sent = []
        def download(item, file, limit):
            file.write(b'x' * (11 * 1024 * 1024))
            return True
        def send(**payload):
            sent.append(len(payload.get('files', [])))
        with patch.object(discord_cards, '_channel_upload_limit', return_value=20 * 1024 * 1024):
            discord_cards.send_card_post('123', platform='cosmo', author_name='artist',
                                         media=[('video', 'a'), ('video', 'b')],
                                         post_message=send, download=download)
        self.assertEqual(sent, [2])

    def test_oversized_file_produces_notice_in_order(self) -> None:
        sent = Mock()
        def download(item, file, limit):
            file.write(b'x' * (20 * 1024 * 1024 + 1))
            return True
        with patch.object(discord_cards, '_channel_upload_limit', return_value=20 * 1024 * 1024):
            discord_cards.send_card_post('123', platform='cosmo', author_name='artist',
                                         media=[('image', 'https://example.test/one.jpg'), ('video', 'a'),
                                                ('image', 'https://example.test/two.jpg')],
                                         post_message=sent, download=download)
        payload = sent.call_args.kwargs
        self.assertNotIn('files', payload)
        components = str(payload['components'])
        self.assertLess(components.index('one.jpg'), components.index('Video unavailable'))
        self.assertLess(components.index('Video unavailable'), components.index('two.jpg'))

    def test_failed_http_responses_and_malformed_json_fall_back(self) -> None:
        import requests
        denied = Mock()
        denied.raise_for_status.side_effect = requests.HTTPError('403 secret')
        malformed = Mock()
        malformed.json.side_effect = ValueError('invalid secret')
        channel = Mock(json=Mock(return_value={'guild_id': '456'}))
        for responses in ([denied], [malformed], [channel, denied], [channel, malformed]):
            with self.subTest(responses=responses), patch.dict('os.environ', {'BOT_TOKEN': 'secret'}), \
                 patch.object(discord_cards.requests, 'get', side_effect=responses), self.assertLogs(level='WARNING') as logs:
                self.assertIsNone(discord_cards._channel_upload_limit('123'))
                self.assertNotIn('secret', str(logs.output))

    def test_real_transport_413_propagates_without_retry(self) -> None:
        import requests
        response = Mock()
        response.raise_for_status.side_effect = requests.HTTPError('413')
        http = Mock(return_value=response)
        def download(item, file, limit):
            file.write(b'video')
            return True
        def send(**kwargs):
            return discord_cards.post_components(http_post=http, **kwargs)
        with patch.dict('os.environ', {'BOT_TOKEN': 'test'}), \
             patch.object(discord_cards, '_channel_upload_limit', return_value=20 * 1024 * 1024):
            with self.assertRaises(requests.HTTPError):
                discord_cards.send_card_post('123', platform='cosmo', author_name='artist',
                                             media=[('video', 'a')], post_message=send, download=download)
        self.assertEqual(http.call_count, 1)

    def test_platform_registry_and_domain_resolution(self) -> None:
        cases = [
            ("x.com", "X", "sns_x"),
            ("twitter.com", "X", "sns_x"),
            ("www.instagram.com", "Instagram", "sns_instagram"),
            ("threads.com", "Threads", "sns_threads"),
            ("weverse.io", "Weverse", "sns_weverse"),
            ("shop.cosmo.fans", "Cosmo Room", "sns_cosmo"),
            ("berriz.in", "Berriz", "sns_berriz"),
            ("link.berriz.in", "Berriz", "sns_berriz"),
            ("artist.mnetplus.world", "Plus Chat", "sns_pluschat"),
            ("h1key.bstage.in", "b.stage", "sns_bstage"),
            ("h1key-official.com", "b.stage", "sns_bstage"),
        ]
        for domain, expected_source, expected_emoji in cases:
            cfg = discord_cards.resolve_platform_by_domain(domain)
            self.assertIsNotNone(cfg, msg=domain)
            assert cfg is not None
            self.assertEqual(cfg.source_name, expected_source, msg=domain)
            self.assertEqual(cfg.resolved_emoji_name, expected_emoji, msg=domain)

    def test_platform_config_env_overrides(self) -> None:
        with patch.dict(
            "os.environ",
            {"DISCORD_CARD_COLOR_BERRIZ": "#123456", "DISCORD_CARD_EMOJI_BERRIZ": "custom_b"},
        ):
            cfg = discord_cards.get_platform_config(SocialPlatform.BERRIZ)
            self.assertEqual(cfg.accent_color, 0x123456)
            self.assertEqual(cfg.resolved_emoji_name, "custom_b")

    def test_author_title_and_footer_line(self) -> None:
        url = "https://berriz.in/en/ive/board/1/post/2/"
        self.assertEqual(discord_cards.author_title("✨유진✨", url), f"**✨[유진]({url})✨**")
        self.assertEqual(discord_cards.author_title("✨🔥", url), f"**✨🔥 [查看貼文]({url})**")
        self.assertEqual(discord_cards.author_title("Yooyeon"), "**Yooyeon**")

        dt = datetime(2026, 4, 1, 12, 0, tzinfo=timezone.utc)
        self.assertEqual(
            discord_cards.build_footer_line(source_name="Berriz", emoji="<:sns_berriz:1>", created_at=dt),
            "-# <:sns_berriz:1> · <t:1775044800:s>",
        )
        self.assertEqual(
            discord_cards.build_footer_line(source_name="Berriz", emoji="", created_at=dt),
            "-# Berriz · <t:1775044800:s>",
        )

    def test_resolve_platform_emoji_auto_uploads(self) -> None:
        app_resp = Mock()
        app_resp.json.return_value = {"id": "111111"}
        empty = Mock()
        empty.json.return_value = {"items": []}
        img = Mock(content=b"\x89PNGfake", headers={"Content-Type": "image/png"})
        created = Mock()
        created.json.return_value = {"id": "222222", "name": "sns_cosmo"}

        with patch.dict("os.environ", {"BOT_TOKEN": "tok"}), \
             patch.object(discord_cards.requests, "get", side_effect=[app_resp, empty, img]), \
             patch.object(discord_cards.requests, "post", return_value=created) as post:
            result = discord_cards.resolve_platform_emoji("cosmo")

        self.assertEqual(result, "<:sns_cosmo:222222>")
        post.assert_called_once()

    def test_send_social_post_batches_media(self) -> None:
        post = SocialPost(
            post_link="https://berriz.in/en/ive/board/1/post/99/",
            author=PostAuthor(name="유진", url="https://cdn.berriz.in/a.jpg"),
            text="hi",
            images=[f"https://cdn.berriz.in/{i}.jpg" for i in range(11)],
            videos=["https://cdn.berriz.in/v.mp4"],
            created_at=datetime(2026, 4, 1, 12, 0, tzinfo=timezone.utc),
        )
        sent = Mock()

        def fake_dl(url, file, limit):
            file.write(b"video")
            return True

        discord_cards.send_social_post(
            "123",
            post,
            platform=SocialPlatform.BERRIZ,
            post_message=sent,
            download=fake_dl,
            emoji="<:sns_berriz:1>",
        )
        sent.assert_called_once()
        cards = sent.call_args.kwargs["components"]
        self.assertEqual(len(cards), 2)
        self.assertEqual(cards[1]["components"][-1]["content"], "-# <:sns_berriz:1> · <t:1775044800:s>")

    def test_split_messages_reply_to_first_message(self) -> None:
        post = SocialPost(
            post_link="https://berriz.in/en/ive/board/1/post/99/",
            author=PostAuthor(name="유진", url=""),
            text="hi",
            images=[],
            videos=[f"https://cdn.berriz.in/v{i}.mp4" for i in range(2)],
            created_at=datetime(2026, 4, 1, 12, 0, tzinfo=timezone.utc),
        )
        first_resp = Mock()
        first_resp.json.return_value = {"id": "123456789012345678"}
        second_resp = Mock()
        second_resp.json.return_value = {"id": "123456789012345679"}
        sent = Mock(side_effect=[first_resp, second_resp])

        def fake_dl(url, file, limit):
            file.write(b"x" * (13 * 1024 * 1024))
            return True

        discord_cards.send_social_post(
            "123",
            post,
            platform=SocialPlatform.BERRIZ,
            post_message=sent,
            download=fake_dl,
        )
        self.assertEqual(sent.call_count, 2)
        self.assertNotIn("message_reference", sent.call_args_list[0].kwargs)
        self.assertEqual(
            sent.call_args_list[1].kwargs["message_reference"],
            {"message_id": "123456789012345678", "fail_if_not_exists": False},
        )

    def test_artist_document_id_and_media_helpers(self) -> None:
        self.assertEqual(artist_document_id("A/B\x00"), "A_B")
        self.assertEqual(artist_document_id("__reserved__"), "artist")
        self.assertEqual(artist_document_id(".."), "artist")

        def fake_m3u8(url: str, out_path: str) -> str:
            with open(out_path, "wb") as f:
                f.write(b"12345")
            return out_path

        buf = io.BytesIO()
        self.assertTrue(media.download_m3u8_video("https://cdn.example/a.m3u8", buf, limit=10, downloader=fake_m3u8))
        self.assertEqual(buf.read(), b"12345")


if __name__ == "__main__":
    unittest.main()
