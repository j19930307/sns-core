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
            file.write(b"x" * (5 * 1024 * 1024))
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
