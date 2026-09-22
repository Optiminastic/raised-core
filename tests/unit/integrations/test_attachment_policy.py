from uuid import UUID

import pytest

from app.core.constants import MAX_ATTACHMENT_BYTES
from app.integrations.storage.attachment_policy import (
    ALLOWED_ATTACHMENT_TYPES,
    BLOCKED_CONTENT_TYPES,
    BLOCKED_EXTENSIONS,
    AttachmentRejection,
    attachment_storage_key,
    is_inline_type,
    sanitize_file_name,
    validate_attachment,
)
from app.integrations.storage.constants import FALLBACK_FILE_NAME, FILE_NAME_MAX_LENGTH

SMALL_FILE_BYTES = 1024

ALLOWED_UPLOADS = [
    ("screenshot.png", "image/png", "image/png"),
    ("photo.jpg", "image/jpeg", "image/jpeg"),
    ("photo.jpeg", "image/jpeg", "image/jpeg"),
    ("animation.gif", "image/gif", "image/gif"),
    ("image.webp", "image/webp", "image/webp"),
    ("recording.mp4", "video/mp4", "video/mp4"),
    ("recording.webm", "video/webm", "video/webm"),
    ("recording.mov", "video/quicktime", "video/quicktime"),
    ("invoice.pdf", "application/pdf", "application/pdf"),
    ("notes.txt", "text/plain", "text/plain"),
    ("server.log", "text/plain", "text/plain"),
    ("server.log", "application/octet-stream", "text/plain"),
    ("export.csv", "text/csv", "text/csv"),
    ("export.csv", "application/vnd.ms-excel", "text/csv"),
    ("payload.json", "application/json", "application/json"),
    ("bundle.zip", "application/zip", "application/zip"),
    ("bundle.zip", "application/x-zip-compressed", "application/zip"),
]


def test_allowlist_matches_the_spec() -> None:
    assert set(ALLOWED_ATTACHMENT_TYPES) == {
        "png",
        "jpg",
        "jpeg",
        "gif",
        "webp",
        "mp4",
        "webm",
        "mov",
        "pdf",
        "txt",
        "log",
        "csv",
        "json",
        "zip",
    }


@pytest.mark.parametrize(("file_name", "content_type", "stored_type"), ALLOWED_UPLOADS)
def test_allows_every_listed_type(file_name: str, content_type: str, stored_type: str) -> None:
    check = validate_attachment(file_name, content_type, SMALL_FILE_BYTES)

    assert check.allowed is True
    assert check.reason is None
    assert check.file_name == file_name
    assert check.content_type == stored_type


def test_normalizes_content_type_case_and_parameters() -> None:
    check = validate_attachment("notes.TXT", " Text/Plain; charset=UTF-8 ", SMALL_FILE_BYTES)

    assert check.allowed is True
    assert check.content_type == "text/plain"


@pytest.mark.parametrize(
    ("file_name", "content_type"),
    [
        ("drawing.svg", "image/svg+xml"),
        ("drawing.svgz", "image/svg+xml"),
        ("page.html", "text/html"),
        ("page.htm", "text/html"),
        ("page.xhtml", "application/xhtml+xml"),
        ("drawing.png", "image/svg+xml"),
        ("page.txt", "text/html"),
        ("page.json", "application/xhtml+xml"),
    ],
)
def test_always_rejects_svg_and_html(file_name: str, content_type: str) -> None:
    check = validate_attachment(file_name, content_type, SMALL_FILE_BYTES)

    assert check.allowed is False
    assert check.reason is AttachmentRejection.TYPE_NOT_ALLOWED
    assert check.content_type is None


def test_blocked_types_can_never_be_allowlisted() -> None:
    assert BLOCKED_EXTENSIONS.isdisjoint(ALLOWED_ATTACHMENT_TYPES)
    for allowed in ALLOWED_ATTACHMENT_TYPES.values():
        assert BLOCKED_CONTENT_TYPES.isdisjoint(allowed.accepted_content_types)


@pytest.mark.parametrize(
    ("file_name", "content_type"),
    [
        ("setup.exe", "application/x-msdownload"),
        ("script.js", "text/javascript"),
        ("archive.tar.gz", "application/gzip"),
        ("Makefile", "text/plain"),
        ("photo.png", "image/jpeg"),
        ("photo.png", "application/octet-stream"),
        ("notes.txt", None),
        ("notes.txt", ""),
        ("invoice.pdf", "application/x-pdf-but-not-really"),
        ("", "image/png"),
    ],
)
def test_rejects_unlisted_or_mismatched_types(file_name: str, content_type: str | None) -> None:
    check = validate_attachment(file_name, content_type, SMALL_FILE_BYTES)

    assert check.allowed is False
    assert check.reason is AttachmentRejection.TYPE_NOT_ALLOWED


def test_log_files_without_a_content_type_are_allowed_as_plain_text() -> None:
    check = validate_attachment("server.log", None, SMALL_FILE_BYTES)

    assert check.allowed is True
    assert check.content_type == "text/plain"


@pytest.mark.parametrize(
    ("size_bytes", "reason"),
    [
        (1, None),
        (MAX_ATTACHMENT_BYTES - 1, None),
        (MAX_ATTACHMENT_BYTES, None),
        (MAX_ATTACHMENT_BYTES + 1, AttachmentRejection.TOO_LARGE),
        (0, AttachmentRejection.EMPTY),
        (-1, AttachmentRejection.EMPTY),
    ],
)
def test_size_limit_boundaries(size_bytes: int, reason: AttachmentRejection | None) -> None:
    check = validate_attachment("screenshot.png", "image/png", size_bytes)

    assert check.reason is reason
    assert check.allowed is (reason is None)


def test_max_attachment_size_is_25_megabytes() -> None:
    assert MAX_ATTACHMENT_BYTES == 25 * 1024 * 1024


def test_type_is_checked_before_size() -> None:
    check = validate_attachment("page.html", "text/html", MAX_ATTACHMENT_BYTES + 1)

    assert check.reason is AttachmentRejection.TYPE_NOT_ALLOWED


def test_reason_codes_match_the_api_error_codes() -> None:
    assert AttachmentRejection.TOO_LARGE == "attachment_too_large"
    assert AttachmentRejection.TYPE_NOT_ALLOWED == "attachment_type_not_allowed"
    assert AttachmentRejection.EMPTY == "attachment_empty"


def test_validation_reports_the_sanitized_file_name() -> None:
    check = validate_attachment("C:\\Users\\dev\\My <Report>.pdf", "application/pdf", 10)

    assert check.file_name == "My _Report.pdf"


@pytest.mark.parametrize(
    "content_type",
    [
        "image/png",
        "image/jpeg",
        "image/gif",
        "image/webp",
        "video/mp4",
        "video/webm",
        "video/quicktime",
        "application/pdf",
        "IMAGE/PNG",
        "application/pdf; name=x.pdf",
    ],
)
def test_images_videos_and_pdf_open_inline(content_type: str) -> None:
    assert is_inline_type(content_type) is True


@pytest.mark.parametrize(
    "content_type",
    [
        "text/plain",
        "text/csv",
        "application/json",
        "application/zip",
        "image/svg+xml",
        "text/html",
        "application/xhtml+xml",
        "image/x-icon",
        "application/octet-stream",
        "",
    ],
)
def test_everything_else_downloads(content_type: str) -> None:
    assert is_inline_type(content_type) is False


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("report.pdf", "report.pdf"),
        ("../../etc/passwd", "passwd"),
        ("..\\..\\windows\\system32\\evil.log", "evil.log"),
        ("C:\\Users\\dev\\Desktop\\Q3 report.pdf", "Q3 report.pdf"),
        ("/var/tmp/../screenshot.png", "screenshot.png"),
        ("résumé final.pdf", "résumé final.pdf"),
        ("日本語のファイル.txt", "日本語のファイル.txt"),
        ("file\x00name\x1f.txt", "filename.txt"),
        ("line\nbreak\r\n.txt", "linebreak.txt"),
        ("invoice\u202efdp.zip", "invoicefdp.zip"),
        ('a<b>c:d"e|f?g*h.png', "a_b_c_d_e_f_g_h.png"),
        ("my    spaced     file.txt", "my spaced file.txt"),
        ("weird___under.txt", "weird_under.txt"),
        ("..hidden..txt", "hidden.txt"),
        ("trailing dots... .pdf", "trailing dots.pdf"),
        ("report.pdf. ", "report.pdf"),
        ("fullwidth\uff0fslash.png", "slash.png"),
        (".png", f"{FALLBACK_FILE_NAME}.png"),
        ("<<>>.pdf", f"{FALLBACK_FILE_NAME}.pdf"),
        ("", FALLBACK_FILE_NAME),
        ("   ", FALLBACK_FILE_NAME),
        ("..", FALLBACK_FILE_NAME),
        ("/", FALLBACK_FILE_NAME),
        ("C:\\", FALLBACK_FILE_NAME),
        ("\x00\x01", FALLBACK_FILE_NAME),
    ],
)
def test_sanitize_file_name(raw: str, expected: str) -> None:
    assert sanitize_file_name(raw) == expected


def test_sanitize_keeps_the_extension_when_truncating_long_names() -> None:
    sanitized = sanitize_file_name("a" * 500 + ".pdf")

    assert len(sanitized) == FILE_NAME_MAX_LENGTH
    assert sanitized.endswith("a.pdf")


def test_sanitize_truncates_names_with_an_absurd_extension() -> None:
    sanitized = sanitize_file_name("report." + "x" * 500)

    assert len(sanitized) <= FILE_NAME_MAX_LENGTH
    assert sanitized.startswith("report.")


@pytest.mark.parametrize(
    "raw",
    ["../a b/..c__d.PDF", "a" * 400 + " _.txt", "\u202e<x>.log", "résumé.pdf", "ﬁle.txt", ""],
)
def test_sanitize_is_idempotent(raw: str) -> None:
    once = sanitize_file_name(raw)

    assert sanitize_file_name(once) == once


def test_storage_key_format() -> None:
    ticket_id = UUID("7b0a3f7e-1d53-4f8e-9a52-2d6d3c9b8a11")
    attachment_id = UUID("c4f1e2d3-5b6a-4c7d-8e9f-0a1b2c3d4e5f")

    key = attachment_storage_key(ticket_id, attachment_id, "Q3 report.pdf")

    assert key == f"tickets/{ticket_id}/{attachment_id}/Q3 report.pdf"


def test_storage_key_cannot_escape_its_prefix() -> None:
    ticket_id = UUID("7b0a3f7e-1d53-4f8e-9a52-2d6d3c9b8a11")
    attachment_id = UUID("c4f1e2d3-5b6a-4c7d-8e9f-0a1b2c3d4e5f")

    key = attachment_storage_key(ticket_id, attachment_id, "../../other/secret.txt")

    assert key == f"tickets/{ticket_id}/{attachment_id}/secret.txt"
