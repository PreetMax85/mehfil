"""Mehfil ingestion package (URL utils, media processor, downloader, watch inbox, exporters, Telegram)."""

from mehfil.ingestion.downloader import (
    DownloadedAsset,
    PermanentDownloadError,
    RateLimitError,
    download_url,
)
from mehfil.ingestion.export_importers import (
    ExportEntry,
    ExportParseResult,
    fix_meta_mojibake,
    import_export_entries,
    parse_export_payload,
    parse_instagram_json,
    parse_reddit_csv,
)
from mehfil.ingestion.media_processor import (
    UnsupportedMediaTypeError,
    compute_file_sha256,
    compute_image_phash_bits,
    compute_sha256,
    detect_media_category,
    probe_media_bytes,
    safe_extension,
    validate_media_mime_and_ext,
)
from mehfil.ingestion.telegram_bot import TelegramBotAdapter
from mehfil.ingestion.url_utils import canonicalize_url, extract_domain, extract_first_url
from mehfil.ingestion.watch_inbox import (
    get_watch_inbox_status,
    is_syncthing_temp_or_hidden,
    scan_watch_inbox,
)

__all__ = [
    "DownloadedAsset",
    "ExportEntry",
    "ExportParseResult",
    "PermanentDownloadError",
    "RateLimitError",
    "TelegramBotAdapter",
    "UnsupportedMediaTypeError",
    "canonicalize_url",
    "compute_file_sha256",
    "compute_image_phash_bits",
    "compute_sha256",
    "detect_media_category",
    "download_url",
    "extract_domain",
    "extract_first_url",
    "fix_meta_mojibake",
    "get_watch_inbox_status",
    "import_export_entries",
    "is_syncthing_temp_or_hidden",
    "parse_export_payload",
    "parse_instagram_json",
    "parse_reddit_csv",
    "probe_media_bytes",
    "safe_extension",
    "scan_watch_inbox",
    "validate_media_mime_and_ext",
]
