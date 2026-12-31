"""Input rules by kind of field. The web app mirrors them in `src/lib/validation.ts`.

Only request schemas use these. Response schemas stay lenient, so records saved
before a rule existed can still be read (and fixed).
"""

import ipaddress
import re
import unicodedata
from typing import Annotated
from urllib.parse import urlsplit

from pydantic import AfterValidator, Field, StringConstraints
from zxcvbn import zxcvbn

# Invisible characters that reorder or hide text (spoofing). Zero-width joiners are
# left out: several writing systems need them.
_HIDDEN = re.compile("[\u200b\u200e\u200f\u202a-\u202e\u2060\u2066-\u2069\ufeff]")
# Pictographs, flags, dingbats, variation selector and keycap.
_EMOJI = re.compile("[\u2300-\u23ff\u2600-\u27bf\u2b00-\u2bff\ufe0f\u20e3\U0001f000-\U0001faff]")
_SCRIPT = re.compile(
    r"<\s*/?\s*(script|iframe|object|embed|frame|frameset|applet|meta|base|form)\b"
    r"|<[a-z][^<>]*[\s/]on[a-z]+\s*="
    r"|\b(javascript|vbscript):(?=\S)",
    re.IGNORECASE,
)
_PHONE = re.compile(r"\+?[0-9() .\-]+( ?(x|ext\.?) ?[0-9]{1,6})?", re.IGNORECASE)
_DOMAIN = re.compile(r"(?:[^\W_](?:[^\W_]|-){0,62}\.)+(?:[^\W\d_]{2,63}|xn--[a-z0-9-]+)")
# Includes the typographic apostrophe phones type, and the zero-width joiners.
_NAME_PUNCTUATION = set(" .,'\u2019-()/\u200c\u200d")
_MIN_PASSWORD_SCORE = 3  # zxcvbn: 0 (instantly guessed) to 4
_WEAK_PASSWORD = "This password is too easy to guess. Try a few unrelated words"
_METADATA_HOSTS = {"metadata.google.internal", "metadata.tencentyun.com"}


def _no_control(value: str, *, multiline: bool) -> str:
    allowed = "\n\r\t" if multiline else ""
    if _HIDDEN.search(value) or any(
        unicodedata.category(char) in ("Cc", "Cs") and char not in allowed for char in value
    ):
        raise ValueError("Remove the hidden or control characters")
    return value


def single_line(value: str) -> str:
    return _no_control(value, multiline=False)


def label(value: str) -> str:
    """Titles, company names, subjects, tags: one line, no markup, no emoji."""
    single_line(value)
    if "<" in value or ">" in value:
        raise ValueError("The characters < and > are not allowed")
    if _EMOJI.search(value):
        raise ValueError("Emoji are not allowed here")
    return value


def person_name(value: str) -> str:
    if not all(
        char in _NAME_PUNCTUATION
        or unicodedata.category(char)[0] in "LMN"
        or char in "\u200c\u200d"
        for char in value
    ):
        raise ValueError("Use letters, numbers, spaces and . , ' - ( ) / only")
    return value


def free_text(value: str) -> str:
    """Notes and message bodies: any language and emoji, but nothing executable."""
    _no_control(value, multiline=True)
    if _SCRIPT.search(value):
        raise ValueError("Scripts and embedded HTML are not allowed")
    return value


def phone(value: str) -> str:
    if value and (not _PHONE.fullmatch(value) or sum(c.isdigit() for c in value) < 3):
        raise ValueError("Enter a phone number using digits, spaces, + ( ) - .")
    return value


def domain(value: str) -> str:
    value = value.lower()
    if value and not _DOMAIN.fullmatch(value):
        raise ValueError("Enter a domain such as example.com")
    return value


def website(value: str) -> str:
    """An http(s) link. A bare domain gets `https://`, anything else is refused."""
    if not value:
        return value
    if "://" not in value:
        value = f"https://{value}"
    parts = urlsplit(value)
    try:
        _ = parts.port  # "https://javascript:alert(1)" has a port that is not a number
    except ValueError as exc:
        raise ValueError("Enter a web address such as https://example.com") from exc
    if (
        parts.scheme.lower() not in ("http", "https")
        or "." not in (parts.hostname or "")
        or parts.username is not None
        or any(c.isspace() or c in '<>"' for c in value)
    ):
        raise ValueError("Enter a web address such as https://example.com")
    return value


def webhook_target[T](url: T) -> T:
    """Private addresses stay allowed (n8n usually runs next to the API); cloud
    metadata services and credentials in the URL do not."""
    if url is None:
        return url
    parts = urlsplit(str(url))
    host = (parts.hostname or "").rstrip(".")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        blocked = host in _METADATA_HOSTS
    else:
        address = getattr(address, "ipv4_mapped", None) or address
        blocked = address.is_link_local or address.is_multicast or address.is_unspecified
    if blocked or parts.username is not None:
        raise ValueError("This address can't be used as a webhook target")
    return url


def new_password(value: str) -> str:
    single_line(value)
    if not any(c.isalpha() for c in value) or not any(c.isdigit() for c in value):
        raise ValueError("Use at least one letter and one number")
    return strong_password(value)


def strong_password(value: str, *about: str) -> str:
    """Refuse common passwords, patterns, and ones built from `about` (name, email)."""
    words = [word for item in about for word in (item, *re.split(r"[\s@._-]+", item)) if word]
    if zxcvbn(value[:72], user_inputs=words)["score"] < _MIN_PASSWORD_SCORE:
        raise ValueError(_WEAK_PASSWORD)
    return value


def _text(check, max_length: int, min_length: int = 0):
    return Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=min_length, max_length=max_length),
        AfterValidator(check),
    ]


FullName = _text(person_name, 200, 1)
PersonName = _text(person_name, 100, 1)
OptionalPersonName = _text(person_name, 100)
Title = _text(label, 200, 1)
CompanyName = _text(label, 200, 1)
StageName = _text(label, 100, 1)
JobTitle = _text(label, 150)
Industry = _text(label, 100)
ShortLabel = _text(label, 50)
_Tag = _text(label, 40, 1)
Tags = Annotated[list[_Tag], Field(max_length=20)]
SafeLine = _text(single_line, 200, 1)  # machine-written subjects: emoji are fine
Phone = _text(phone, 50)
Domain = _text(domain, 255)
Website = _text(website, 255)
Currency = Annotated[
    str, StringConstraints(strip_whitespace=True, to_upper=True, pattern="^[A-Za-z]{3}$")
]
Notes = _text(free_text, 10_000)
Body = _text(free_text, 20_000)
RequiredBody = _text(free_text, 20_000, 1)
Search = _text(single_line, 200)
NewPassword = Annotated[str, Field(min_length=8, max_length=128), AfterValidator(new_password)]
