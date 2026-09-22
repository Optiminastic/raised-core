import pytest

from app.integrations.storage.constants import FALLBACK_FILE_NAME
from app.integrations.storage.content_disposition import content_disposition


def test_inline_ascii_name() -> None:
    assert content_disposition("screenshot.png", inline=True) == (
        "inline; filename=\"screenshot.png\"; filename*=UTF-8''screenshot.png"
    )


def test_attachment_name_with_spaces_is_percent_encoded_in_the_extended_value() -> None:
    assert content_disposition("Q3 report (final).zip", inline=False) == (
        'attachment; filename="Q3 report (final).zip"; '
        "filename*=UTF-8''Q3%20report%20%28final%29.zip"
    )


def test_unicode_name_gets_an_ascii_fallback_and_utf8_extended_value() -> None:
    assert content_disposition("résumé.pdf", inline=True) == (
        "inline; filename=\"resume.pdf\"; filename*=UTF-8''r%C3%A9sum%C3%A9.pdf"
    )


def test_non_latin_name_falls_back_to_a_generic_ascii_name() -> None:
    header = content_disposition("日本語.txt", inline=False)

    assert header.startswith(f'attachment; filename="{FALLBACK_FILE_NAME}.txt"; ')
    assert header.endswith("filename*=UTF-8''%E6%97%A5%E6%9C%AC%E8%AA%9E.txt")


@pytest.mark.parametrize(
    "hostile_name", ['a"; filename="evil.html', "x\r\nSet-Cookie: a=b.txt", "back\\slash.txt"]
)
def test_hostile_names_cannot_break_out_of_the_header(hostile_name: str) -> None:
    header = content_disposition(hostile_name, inline=False)

    assert "\r" not in header
    assert "\n" not in header
    assert header.count('"') == 2
    assert "\\" not in header
    assert header.startswith("attachment; filename=")
