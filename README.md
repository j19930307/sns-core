# sns-core

Shared models, platform metadata, Discord Components v2 card helpers, and infrastructure utilities for `YouTube-Bot` (`sns-notification-bot`) and `SNS-Bot`.

## Requirements

- Python 3.10+
- `ffmpeg` (only required when using `.m3u8` HLS video download helpers)

## Install

```bash
pip install -e .
```

For type checking during development:

```bash
pip install -e .[dev]
```

## Modules & Exports

### 1. Platform Metadata & Discord Components v2 (`sns_core.clients.discord_cards`)
- **Platform Registry**: `PlatformCardConfig`, `PLATFORM_CONFIGS`, `BSTAGE_CUSTOM_DOMAINS`, `get_platform_config(platform)`, `resolve_platform_by_domain(domain)`
  - Single source of truth for platform display names, `sns_*` Bot Application Emoji names, official icon URLs, card accent colors, and domain mappings (`twitter`, `instagram`, `threads`, `weverse`, `cosmo`, `berriz`, `bstage`, `mnet_plus`).
  - Supports runtime environment overrides:
    - `DISCORD_CARD_COLOR_<PLATFORM>`: hex (`#RRGGBB` / `0xRRGGBB`) or integer color override.
    - `DISCORD_CARD_EMOJI_<PLATFORM>`: custom Bot Application Emoji name override.
- **Formatting & Safety**: `ComponentType`, `author_title`, `build_footer_line`, `literal`, `safe_url`, `sanitize_link`, `parse_timestamp`, `count_components`
  - Footer omits the platform text when an emoji logo is resolved (`-# <:sns_xxx:id> · <t:...:s>`) and falls back to the platform name otherwise.
- **Bot Application Emojis**: `resolve_application_emoji`, `resolve_platform_emoji`
  - Dynamically resolves emojis on the active `BOT_TOKEN` application by name (no hardcoded app/emoji IDs), auto-uploading from `icon_url` when missing.
- **REST Card Delivery**: `send_card_post`, `send_social_post`, `post_components`
  - Packs up to 10 media items per Media Gallery and merges cards into a single message within Discord limits (40 components, 10 uploaded files, 8 MiB).
  - When a post must split across multiple messages, continuation messages automatically attach `message_reference` replying to the first card.

### 2. Weverse Client (`sns_core.clients.weverse`)
- `WeverseAPI`, `download_video`, `download_url`, `artist_document_id`, `MAX_BYTES`, `VideoUnavailable`

### 3. Video & Media Utilities (`sns_core.utils.media`)
- `download_http_video`, `download_m3u8_video`, `download_media_video` (size-bounded with automatic temporary directory cleanup)
- `download_m3u8_to_mp4`, `download_video_to_local`, `download_videos_to_local`, `cleanup_local_files`

### 4. Models, Firestore & Legacy Embeds
- `SocialPost`, `PostAuthor`, `SocialPlatform`, `FirestoreSubscriptionStore`
- `decode_base64_json`, `get_domain_from_url`, `shorten_url`, `to_alternative_instagram_url`
- Legacy Embed helpers (`build_embeds`, `build_text_embed`, `post_message`, `resolve_source`) remain available for backward compatibility.

## Tests & Typing

```bash
python -m unittest discover -s tests -v
mypy
```

This package ships with a `py.typed` marker so downstream projects can consume its type hints.
