"""Parse job location strings into worldwide vs country-restricted eligibility."""

from __future__ import annotations

import re
from dataclasses import dataclass

from src.settings import get_config

# ISO 3166-1 alpha-2 codes keyed by normalized country name / alias.
_COUNTRY_NAME_TO_CODE: dict[str, str] = {
    "afghanistan": "AF",
    "albania": "AL",
    "algeria": "DZ",
    "argentina": "AR",
    "armenia": "AM",
    "australia": "AU",
    "austria": "AT",
    "bangladesh": "BD",
    "belarus": "BY",
    "belgium": "BE",
    "bolivia": "BO",
    "bosnia and herzegovina": "BA",
    "brazil": "BR",
    "bulgaria": "BG",
    "cambodia": "KH",
    "canada": "CA",
    "chile": "CL",
    "china": "CN",
    "colombia": "CO",
    "costa rica": "CR",
    "croatia": "HR",
    "cyprus": "CY",
    "czech republic": "CZ",
    "czechia": "CZ",
    "denmark": "DK",
    "dominican republic": "DO",
    "ecuador": "EC",
    "egypt": "EG",
    "el salvador": "SV",
    "estonia": "EE",
    "ethiopia": "ET",
    "finland": "FI",
    "france": "FR",
    "georgia": "GE",
    "germany": "DE",
    "ghana": "GH",
    "greece": "GR",
    "guatemala": "GT",
    "honduras": "HN",
    "hungary": "HU",
    "india": "IN",
    "indonesia": "ID",
    "ireland": "IE",
    "israel": "IL",
    "italy": "IT",
    "japan": "JP",
    "jordan": "JO",
    "kenya": "KE",
    "latvia": "LV",
    "lithuania": "LT",
    "luxembourg": "LU",
    "malaysia": "MY",
    "mexico": "MX",
    "morocco": "MA",
    "nepal": "NP",
    "netherlands": "NL",
    "new zealand": "NZ",
    "nicaragua": "NI",
    "nigeria": "NG",
    "norway": "NO",
    "pakistan": "PK",
    "panama": "PA",
    "paraguay": "PY",
    "peru": "PE",
    "philippines": "PH",
    "poland": "PL",
    "portugal": "PT",
    "romania": "RO",
    "russia": "RU",
    "saudi arabia": "SA",
    "serbia": "RS",
    "singapore": "SG",
    "slovakia": "SK",
    "slovenia": "SI",
    "south africa": "ZA",
    "south korea": "KR",
    "spain": "ES",
    "sri lanka": "LK",
    "sweden": "SE",
    "switzerland": "CH",
    "taiwan": "TW",
    "thailand": "TH",
    "turkey": "TR",
    "ukraine": "UA",
    "united arab emirates": "AE",
    "united kingdom": "GB",
    "united states": "US",
    "uruguay": "UY",
    "usa": "US",
    "united states of america": "US",
    "us": "US",
    "u.s.": "US",
    "u.s.a.": "US",
    "uk": "GB",
    "u.k.": "GB",
    "uae": "AE",
    "vietnam": "VN",
    "european union": "EU",
    "eu": "EU",
    "hong kong": "HK",
    "singapore": "SG",
    "turkiye": "TR",
    "türkiye": "TR",
}

for _code in set(_COUNTRY_NAME_TO_CODE.values()):
    _COUNTRY_NAME_TO_CODE[_code.lower()] = _code

# Cities that show up bare (no accompanying country name) in postings this
# catalog has actually seen — not an attempt at a general geocoder, just
# enough to resolve the specific "<City> (Remote)" / "Remote, <City>"
# listings this crawler pulls in. Extend as new ones show up.
_CITY_NAME_TO_CODE: dict[str, str] = {
    "milan": "IT",
    "milano": "IT",
    "toronto": "CA",
    "prague": "CZ",
    "krakow": "PL",
    "kraków": "PL",
    "wroclaw": "PL",
    "wrocław": "PL",
    "vilnius": "LT",
    "kaunas": "LT",
    "siauliai": "LT",
    "šiauliai": "LT",
    "ankara": "TR",
    "bangalore": "IN",
    "bengaluru": "IN",
    "delhi": "IN",
    "new delhi": "IN",
    "hyderabad": "IN",
    "lagos": "NG",
    "san francisco": "US",
    "san mateo": "US",
    "bay area": "US",
}

# US states spelled out in full — safe to resolve unconditionally because,
# unlike two-letter postal codes (IL, CA, CO, PA, ...), a full state name
# never collides with an ISO country name or code.
_US_STATE_NAMES: frozenset[str] = frozenset(
    {
        "alabama", "alaska", "arizona", "arkansas", "california", "colorado",
        "connecticut", "delaware", "florida", "georgia", "hawaii", "idaho",
        "illinois", "indiana", "iowa", "kansas", "kentucky", "louisiana",
        "maine", "maryland", "massachusetts", "michigan", "minnesota",
        "mississippi", "missouri", "montana", "nebraska", "nevada",
        "new hampshire", "new jersey", "new mexico", "new york",
        "north carolina", "north dakota", "ohio", "oklahoma", "oregon",
        "pennsylvania", "rhode island", "south carolina", "south dakota",
        "tennessee", "texas", "utah", "vermont", "virginia", "washington",
        "west virginia", "wisconsin", "wyoming",
    }
)

# Continent/region names keyed to the set of country codes they expand to.
# Only covers regions that show up in "Remote (<region>)" / "Remote - <region>"
# postings; deliberately a subset of _COUNTRY_NAME_TO_CODE so every expanded
# code is one we can already match against a candidate's country.
_EUROPE_CODES: frozenset[str] = frozenset(
    {
        "AL", "AM", "AT", "BY", "BE", "BA", "BG", "HR", "CZ", "DK", "EE", "FI", "FR",
        "GE", "DE", "GR", "HU", "IE", "IT", "LV", "LT", "LU", "NL", "NO", "PL", "PT",
        "RO", "RU", "RS", "SK", "SI", "ES", "SE", "CH", "UA", "GB", "EU", "CY",
    }
)
_LATIN_AMERICA_CODES: frozenset[str] = frozenset(
    {"MX", "BR", "AR", "CL", "CO", "PE", "EC", "BO", "PY", "UY", "CR", "GT", "HN", "NI", "PA", "DO", "SV"}
)
_REGION_NAME_TO_CODES: dict[str, frozenset[str]] = {
    "north america": frozenset({"US", "CA", "MX"}),
    # US-only regions that name no country: "Remote (West Coast)", "SF Bay Area".
    "west coast": frozenset({"US"}),
    "east coast": frozenset({"US"}),
    "bay area": frozenset({"US"}),
    "san francisco bay area": frozenset({"US"}),
    "sf bay area": frozenset({"US"}),
    "silicon valley": frozenset({"US"}),
    "americas": frozenset({"US", "CA"}) | _LATIN_AMERICA_CODES,
    "the americas": frozenset({"US", "CA"}) | _LATIN_AMERICA_CODES,
    "latin america": _LATIN_AMERICA_CODES,
    "latam": _LATIN_AMERICA_CODES,
    "south america": frozenset({"BR", "AR", "CL", "CO", "PE", "EC", "BO", "PY", "UY"}),
    "europe": _EUROPE_CODES,
    "emea": _EUROPE_CODES | frozenset(
        {
            # Middle East
            "IL", "JO", "SA", "AE", "TR",
            # Africa
            "DZ", "EG", "ET", "GH", "KE", "MA", "NG", "ZA",
        }
    ),
    "apac": frozenset(
        {"AU", "BD", "KH", "CN", "IN", "ID", "JP", "MY", "NP", "NZ", "PK", "PH", "SG", "KR", "LK", "TW", "TH", "VN"}
    ),
    "asia pacific": frozenset(
        {"AU", "BD", "KH", "CN", "IN", "ID", "JP", "MY", "NP", "NZ", "PK", "PH", "SG", "KR", "LK", "TW", "TH", "VN"}
    ),
    "asia-pacific": frozenset(
        {"AU", "BD", "KH", "CN", "IN", "ID", "JP", "MY", "NP", "NZ", "PK", "PH", "SG", "KR", "LK", "TW", "TH", "VN"}
    ),
}

_TRUE_WORLDWIDE_DEFAULTS = ("worldwide", "anywhere", "global", "international")
_REMOTE_DASH_RE = re.compile(r"remote\s*[-–—]\s*([^;|]+)", re.IGNORECASE)
_REMOTE_PAREN_RE = re.compile(r"remote\s*\(([^)]+)\)", re.IGNORECASE)
# "Remote, <place>" / "Remote: <place>" — same idea as the dash/paren forms
# above, just a different separator ("Remote, Portugal", "Remote: EMEA").
_REMOTE_COMMA_RE = re.compile(r"remote\s*,\s*([^;|]+)", re.IGNORECASE)
_REMOTE_COLON_RE = re.compile(r"remote\s*:\s*([^;|]+)", re.IGNORECASE)
# "remote within <place>" (e.g. "Krakow/Remote within Poland", "... or
# Remote within Canada or United States") states the restriction plainly.
_REMOTE_WITHIN_RE = re.compile(r"remote\s+within\s+([^;|]+)", re.IGNORECASE)
# The reverse order — "<place> - Remote" / "<place> (Remote)" — is at least
# as common as "Remote - <place>" on job boards (e.g. "United States
# (Remote)", "Canada - Remote (ON, AB, BC, or NS Only)"), but wasn't
# recognized at all: it fell through to is_worldwide=True, silently
# dropping the country restriction. An optional "full/fully" qualifier
# covers "Europe (Full Remote)".
_LEADING_REMOTE_RE = re.compile(
    r"^(.+?)\s*[-–—(,:|]\s*(?:full(?:y)?\s+)?remote\b", re.IGNORECASE
)
# "<place> or Remote(ly)" (e.g. "Boston or Remote", "Wrocław or remotely") —
# no punctuation between place and the "or remote" qualifier.
_LEADING_OR_REMOTE_RE = re.compile(r"^(.+?)\s+or\s+(?:fully\s+)?remote(?:ly)?\b", re.IGNORECASE)
# Bare "<place> Remote" / "<place> Anywhere" with no punctuation at all
# (e.g. "Ohio Remote", "Ukraine Anywhere") — anchored to the whole string so
# it can't accidentally eat an unrelated leading word.
_BARE_TRAILING_REMOTE_RE = re.compile(
    r"^([a-z][a-z\s]{1,30}?)\s+(?:remote(?:ly)?|anywhere)$", re.IGNORECASE
)
# Symmetric bare form with "Remote" first and no separator at all — this
# turns out to be one of the most common shapes in practice ("Remote US",
# "Remote UK", "Remote Canada", "Remote Germany", "Remote India", ...).
_BARE_LEADING_REMOTE_RE = re.compile(r"^remote\s+([a-z][a-z\s]{1,30})$", re.IGNORECASE)
_COUNTRY_SPLIT_RE = re.compile(r"\s*(?:,|/|\||\band\b|\bor\b)\s*", re.IGNORECASE)
_LOCATED_IN_RE = re.compile(
    r"(?:must\s+(?:be\s+)?(?:located|based|reside|living)\s+in|"
    r"only\s+(?:for\s+)?(?:candidates\s+in|open\s+to)\s+|"
    r"(?:authorized|eligible)\s+to\s+work\s+in)\s+"
    r"([a-z][a-z\s.\-]{1,40})",
    re.IGNORECASE,
)
_ONLY_SUFFIX_RE = re.compile(r"^(.+?)\s+only$", re.IGNORECASE)
# "Are you legally authorized to work in the United States?" / "Are you
# currently located in the US?" — application-form questions that sit at the
# end of the page, far past the part of the description scanned for places.
_US_VISA_RE = re.compile(
    r"sponsor\w*[^\n]{0,120}?\b(?:h-?1b|opt|f-?1)\b|\b(?:h-?1b|opt)\b[^\n]{0,120}?sponsor",
    re.IGNORECASE,
)
_US_WORK_AUTH_RE = re.compile(
    r"(?:authorized|eligible|permitted|able)\s+(?:legally\s+)?to\s+work\s+(?:lawfully\s+)?(?:for\s+any\s+employer\s+)?in\s+the\s+"
    r"(?:united\s+states|u\.?s\.?a?)\b"
    r"|(?:applicants|candidates)\s+(?:residing\s+)?(?:from\s+)?anywhere\s+in\s+the\s+(?:united\s+states|u\.?s\.?a?)\b"
    r"|currently\s+(?:located|based|residing|living)\s+in\s+the\s+(?:united\s+states|u\.?s\.?a?)\b",
    re.IGNORECASE,
)
# Statements that a role is for US persons or US-located staff. Unlike the
# application-form questions above, these are requirements the posting itself
# makes, so they hold even when the board tags the job "Worldwide".
_HARD_US_RE = re.compile(
    r"\bITAR\b"
    r"|\bU\.?S\.?\s+Persons?\b"
    r"|\b(?:requires?|requiring|must\s+(?:be|hold|have)|need\s+to\s+be)\b[^.\n]{0,40}\bU\.?S\.?\s+citizen(?:ship)?\b"
    r"|\bU\.?S\.?\s+citizenship\s+(?:is\s+)?(?:required|needed|mandatory)"
    r"|\b(?:eligible\s+to\s+obtain|obtain\s+and\s+maintain|active)\b[^.\n]{0,40}\b(?:secret|top\s+secret|TS/SCI)?\s*(?:security\s+)?clearance\b"
    r"|\b(?:top\s+secret|secret|TS/SCI)\s+(?:security\s+)?clearance\b"
    r"|\bauthori[sz]ation\s+to\s+work\s+in\s+the\s+(?:united\s+states|u\.?s\.?a?)\b"
    r"|\b(?:remote\s+and|(?:must|can|should|only|physically)(?:\s+be)?)\s+based\s+in\s+the\s+(?:united\s+states|u\.?s\.?a?)\b"
    r"|\b(?:fully\s+)?remote\s+(?:position\s+)?(?:in|within)\s+the\s+(?:united\s+states|u\.?s\.?a?)\b"
    r"|\bopen\s+only\s+to\s+candidates\s+(?:who\s+)?(?:currently\s+)?(?:live|reside|located)\s+in\s+the\s+(?:united\s+states|u\.?s\.?a?)\b",
    re.IGNORECASE,
)
# A requirement line that opens with "Based in Malaysia ..." names the country
# the hire must live in. Anchored to a line or bullet start so a company
# blurb ("We are based in Berlin") does not count.
_BASED_IN_LINE_RE = re.compile(
    r"(?:^|[\n\r\u2022*\-\u2013])[^\S\r\n]*(?:based|located|residing|residen(?:ce|cy|t))\s+in\s+([a-z][a-z .\-]{1,30})",
    re.IGNORECASE,
)
# "(France)" at the end of a title: "Customs AI Engineer (France)".
_TITLE_COUNTRY_RE = re.compile(r"\(([^()]{2,30})\)\s*$")
# "Senior Platform Engineer - US Remote" / "US-based Engineer".
_TITLE_US_RE = re.compile(r"\b(?:US|U\.S\.|USA)[\s-]+(?:remote|based)\b", re.IGNORECASE)
# ATS location strings use US states as the restriction: "Remote (Any State)",
# "Remote-MO". The country names above never match those.
_US_POSTAL_CODES = frozenset(
    "AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO "
    "MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY".split()
)
_US_STATE_QUALIFIER_RE = re.compile(r"^(?:any\s+states?|([A-Za-z]{2}))$", re.IGNORECASE)
# A "Country: Brazil" header line, as written into enriched descriptions
# (Workday exposes the country only as a structured field).
_DESCRIPTION_COUNTRY_RE = re.compile(r"^\s*country\s*:\s*(.+?)\s*$", re.IGNORECASE | re.MULTILINE)


@dataclass(frozen=True)
class ParsedLocation:
    is_worldwide: bool
    allowed_country_codes: frozenset[str] | None
    restriction_label: str = ""


# "Anywhere in France, Belgium and Spain": a worldwide-sounding word qualified
# by a place means anywhere *within that place*. "Anywhere in the world" is
# still worldwide.
_ANYWHERE_IN_RE = re.compile(
    r"\b(?:anywhere|worldwide|global(?:ly)?)\s+(?:in|within|across|from)\s+(?:the\s+)?(?P<place>.+)$",
    re.IGNORECASE,
)
_WORLD_WORDS = {"world", "globe", "planet", "world wide", "worldwide"}


def _anywhere_in_codes(loc: str) -> set[str]:
    """Country codes named after "anywhere in", or none if it names the whole world
    or a place we cannot resolve (which stays worldwide rather than being rejected)."""
    m = _ANYWHERE_IN_RE.search(loc or "")
    if not m:
        return set()
    place = m.group("place").strip(" .")
    if _normalize_token(place) in _WORLD_WORDS:
        return set()
    codes = set(_extract_remote_country_codes(f"Remote - {place}"))
    for token in re.split(r",|/|&|\band\b|\bor\b", place, flags=re.IGNORECASE):
        code = _token_to_code(token.strip(" ."))
        if code:
            codes.add(code)
    return codes


def _worldwide_markers() -> tuple[str, ...]:
    cfg = get_config()
    defaults = list(_TRUE_WORLDWIDE_DEFAULTS)
    custom = cfg.get("filters", {}).get("worldwide_markers") or []
    seen: set[str] = set()
    out: list[str] = []
    for marker in defaults + custom:
        key = str(marker).lower().strip()
        if key and key not in seen:
            seen.add(key)
            out.append(key)
    return tuple(out)


def _restricted_markers() -> tuple[str, ...]:
    cfg = get_config()
    defaults = [
        "us only",
        "uk only",
        "eu only",
        "canada only",
        "usa only",
        "australia only",
        "germany only",
        "must be located in",
        "must reside in",
        "authorized to work in the us",
        "authorized to work in the united states",
    ]
    custom = cfg.get("filters", {}).get("restricted_markers") or []
    seen: set[str] = set()
    out: list[str] = []
    for marker in defaults + custom:
        key = str(marker).lower().strip()
        if key and key not in seen:
            seen.add(key)
            out.append(key)
    return tuple(out)


# Punctuation boards wrap around or append to a location without changing its
# meaning: "-REMOTE, USA-", "Europe*" (footnote marker), "Canada +".
_EDGE_DECORATION = " \t-–—•·|*+†"


def _unwrap_parens(text: str) -> str:
    """"(Canada - Remote (ON or BC only))" -> "Canada - Remote (ON or BC only)".

    Only a single pair that encloses the whole string is removed: in
    "(Remote) USA" the first parenthesis closes early, so it is left alone.
    """
    while text.startswith("(") and text.endswith(")"):
        depth = 0
        for index, char in enumerate(text):
            depth += (char == "(") - (char == ")")
            if depth == 0 and index < len(text) - 1:
                return text
        text = text[1:-1].strip(_EDGE_DECORATION)
    return text


def _clean_location(text: str) -> str:
    return _unwrap_parens((text or "").strip(_EDGE_DECORATION))


def _normalize_token(text: str) -> str:
    cleaned = re.sub(r"\s+", " ", (text or "").lower().strip(_EDGE_DECORATION))
    return cleaned.rstrip(".")


def _token_to_code(token: str) -> str | None:
    token = _normalize_token(token)
    if not token:
        return None
    if token in _worldwide_markers():
        return None
    if token in _COUNTRY_NAME_TO_CODE:
        return _COUNTRY_NAME_TO_CODE[token]
    if token in _CITY_NAME_TO_CODE:
        return _CITY_NAME_TO_CODE[token]
    if token in _US_STATE_NAMES:
        return "US"
    only = _ONLY_SUFFIX_RE.match(token)
    if only:
        return _token_to_code(only.group(1))
    if len(token) == 2 and token.upper() in set(_COUNTRY_NAME_TO_CODE.values()):
        return token.upper()
    return None


def _token_to_code_strict(token: str) -> str | None:
    """Like _token_to_code but refuses bare 2-letter tokens (e.g. "CA", "GA")
    that collide with US state postal codes, since those only appear once we
    start splitting "City, X" segments out of a multi-office listing."""
    token = _normalize_token(token)
    if not token or len(token) <= 2:
        return None
    if token in _worldwide_markers():
        return None
    if token in _COUNTRY_NAME_TO_CODE:
        return _COUNTRY_NAME_TO_CODE[token]
    if token in _CITY_NAME_TO_CODE:
        return _CITY_NAME_TO_CODE[token]
    if token in _US_STATE_NAMES:
        return "US"
    only = _ONLY_SUFFIX_RE.match(token)
    if only:
        return _token_to_code_strict(only.group(1))
    return None


_LOCATION_LIST_SPLIT_RE = re.compile(r"\s*;\s*")


def _extract_office_country_codes(location: str) -> set[str]:
    """Extract country codes out of an explicit multi-office listing such as
    "Amsterdam, Netherlands; Berlin, Germany; Remote, Germany" — a format job
    boards commonly use that otherwise matches none of the remote-location or
    single-country patterns and silently falls through to "worldwide"."""
    segments = _LOCATION_LIST_SPLIT_RE.split(location)
    if len(segments) < 2:
        return set()
    codes: set[str] = set()
    for segment in segments:
        segment = segment.strip()
        if not segment:
            continue
        tail = segment.rsplit(",", 1)[-1].strip()
        code = _token_to_code_strict(tail) or _token_to_code_strict(segment)
        if code:
            codes.add(code)
    return codes


def _tokens_to_codes(text: str) -> set[str]:
    codes: set[str] = set()
    for part in _COUNTRY_SPLIT_RE.split(text):
        normalized = _normalize_token(part)
        region_codes = _REGION_NAME_TO_CODES.get(normalized)
        if region_codes:
            codes.update(region_codes)
            continue
        code = _token_to_code(part)
        if code:
            codes.add(code)
    return codes


def _tokens_to_codes_safe(text: str) -> set[str]:
    """Like _tokens_to_codes, but only trusts a bare 2-letter token (e.g.
    "US") when it's the *only* part of the text. Once there's more than one
    comma/slash-separated part (e.g. "Chicago, IL"), a bare 2-letter token
    is as likely to be a US state postal code as a country code, so it's
    resolved with the strict lookup instead — real country names and full
    US state names still match, only the ambiguous guess is suppressed.
    Used for the newer, looser patterns (below) that are more likely to
    sweep up a "City, ST" fragment than the original dash/paren forms."""
    parts = _COUNTRY_SPLIT_RE.split(text)
    single = len(parts) == 1
    codes: set[str] = set()
    for part in parts:
        normalized = _normalize_token(part)
        region_codes = _REGION_NAME_TO_CODES.get(normalized)
        if region_codes:
            codes.update(region_codes)
            continue
        code = _token_to_code(part) if single else _token_to_code_strict(part)
        if code:
            codes.add(code)
    return codes


def _codes_with_dash_fallback(text: str, resolver) -> set[str]:
    """Resolve `text` as a whole, then — if that finds nothing and `text`
    itself contains a dash — retry against just the segment after the last
    dash. Covers "<Company> - <City> (Remote)" style listings, where the
    leading-capture regexes above pull in the company name along with the
    city and the combined phrase doesn't match anything on its own."""
    codes = resolver(text)
    if codes:
        return codes
    for sep in ("-", "–", "—"):
        if sep in text:
            tail = text.rsplit(sep, 1)[-1].strip()
            tail_codes = resolver(tail)
            if tail_codes:
                return tail_codes
    return codes


def _us_state_qualifier(text: str) -> bool:
    m = _US_STATE_QUALIFIER_RE.match(text.strip())
    return bool(m) and (m.group(1) is None or m.group(1).upper() in _US_POSTAL_CODES)


def _extract_remote_country_codes(location: str) -> set[str]:
    codes: set[str] = set()
    for match in _REMOTE_DASH_RE.finditer(location):
        codes.update(_tokens_to_codes(match.group(1)))
        if _us_state_qualifier(match.group(1)):
            codes.add("US")
    for match in _REMOTE_PAREN_RE.finditer(location):
        codes.update(_tokens_to_codes(match.group(1)))
        if _us_state_qualifier(match.group(1)):
            codes.add("US")
    for match in _REMOTE_COMMA_RE.finditer(location):
        codes.update(_tokens_to_codes_safe(match.group(1)))
    for match in _REMOTE_COLON_RE.finditer(location):
        codes.update(_tokens_to_codes_safe(match.group(1)))
    for match in _REMOTE_WITHIN_RE.finditer(location):
        codes.update(_tokens_to_codes(match.group(1)))
    leading_match = _LEADING_REMOTE_RE.match(location)
    if leading_match:
        codes.update(_codes_with_dash_fallback(leading_match.group(1), _tokens_to_codes))
    or_match = _LEADING_OR_REMOTE_RE.match(location)
    if or_match:
        codes.update(_codes_with_dash_fallback(or_match.group(1), _tokens_to_codes_safe))
    bare_match = _BARE_TRAILING_REMOTE_RE.match(location)
    if bare_match:
        codes.update(_tokens_to_codes_safe(bare_match.group(1)))
    bare_leading_match = _BARE_LEADING_REMOTE_RE.match(location)
    if bare_leading_match:
        codes.update(_tokens_to_codes_safe(bare_leading_match.group(1)))
    return codes


def _extract_description_country_codes(description: str, location: str = "") -> set[str]:
    codes: set[str] = set()
    # A role that says "Worldwide" is trusted over a generic US-compliance
    # question; anything vaguer ("Remote", a US region) is not.
    if not _has_worldwide_marker(location) and (
        _US_WORK_AUTH_RE.search(description or "") or _US_VISA_RE.search(description or "")
    ):
        codes.add("US")
    if _HARD_US_RE.search(description or ""):
        codes.add("US")
    for match in _BASED_IN_LINE_RE.finditer(description or ""):
        codes.update(_tokens_to_codes_safe(match.group(1).split(" available ")[0].split(" with ")[0]))
    desc = (description or "")[:4000]
    for match in _DESCRIPTION_COUNTRY_RE.finditer(desc[:300]):
        codes.update(_tokens_to_codes(match.group(1)))
    for match in _LOCATED_IN_RE.finditer(desc):
        codes.update(_tokens_to_codes(match.group(1)))
    desc_lower = desc.lower()
    for marker in _restricted_markers():
        if marker in desc_lower:
            tail = desc_lower.split(marker, 1)[-1][:60]
            codes.update(_tokens_to_codes(tail))
    return codes


def title_country_codes(title: str) -> set[str]:
    """Countries a job title restricts the role to, e.g. "Engineer (France)"."""
    codes: set[str] = set()
    match = _TITLE_COUNTRY_RE.search(title or "")
    if match:
        codes |= _tokens_to_codes_safe(match.group(1))
    if _TITLE_US_RE.search(title or ""):
        codes.add("US")
    return codes


def _location_is_bare_remote(loc: str) -> bool:
    normalized = _normalize_token(loc)
    return normalized in {"remote", "fully remote", "100% remote", "work from home", "wfh"}


def _has_worldwide_marker(text: str) -> bool:
    lower = _normalize_token(text)
    return any(marker in lower for marker in _worldwide_markers())


def says_worldwide(location: str) -> bool:
    """True when the listed location itself says worldwide / anywhere / global."""
    return _has_worldwide_marker(_clean_location(location))


def country_name(code: str) -> str:
    """A readable name for an ISO code ("ET" -> "Ethiopia"); the code itself if unknown."""
    names = [k for k, v in _COUNTRY_NAME_TO_CODE.items() if v == (code or "").upper() and len(k) > 3 and k not in ("usa", "u.s.a.")]
    return max(names, key=len).title() if names else (code or "")


# Words that may sit beside "remote" in a location without naming a place.
# Africa is included on purpose: a role open to Africa is open to this candidate.
_GENERIC_LOCATION_WORDS = frozenset(
    "remote remotely job worker workers position role work working from home anywhere worldwide world "
    "global globally international everywhere the in of to any all and or only fully first friendly "
    "flexible distributed virtual online telecommute telework wfh location locations office offices "
    "eligible worldwide-remote full time part contract contractor freelance permanent a an is are "
    "candidates candidate based africa african east eastern pan wide sub saharan remoto remota teletrabajo".split()
)
_PRIVATE_USE_RE = re.compile("[\ue000-\uf8ff]")
# A location naming only an Africa-wide region that includes Ethiopia ("Africa", "East Africa",
# "Sub-Saharan Africa"); West/North/Southern Africa do not include it and stay restricted.
_AFRICA_WIDE_RE = re.compile(
    r"^(?:pan[- ])?(?:(?:east(?:ern)?|sub[- ]saharan)\s+)?africa(?:n)?(?:[- ]wide|\s+region)?$", re.IGNORECASE
)


def _names_an_unresolved_place(location: str) -> bool:
    """True when a remote location carries words that are not generic, i.e. a place
    (a city, region or "Europe-based") the parser could not turn into countries."""
    words = re.findall(r"[^\W\d_]+", _PRIVATE_USE_RE.sub(" ", location).lower())
    return any(w not in _GENERIC_LOCATION_WORDS for w in words)


def parse_job_location(location: str = "", description: str = "") -> ParsedLocation:
    """Parse a location, treating "remote" plus a place we cannot resolve as restricted.

    "Remote / USA", "Remote - Tallinn, Tartu" or "Remote (Europe-based candidates
    only)" are not open to anyone; only a location with nothing but generic words
    beside "remote" (or "worldwide", "anywhere") counts as worldwide.
    """
    cleaned = _PRIVATE_USE_RE.sub("", location or "").strip()
    parsed = _parse_job_location(cleaned, description)
    if parsed.is_worldwide and cleaned and _names_an_unresolved_place(cleaned):
        return ParsedLocation(
            is_worldwide=False,
            allowed_country_codes=frozenset(),
            restriction_label=cleaned,
        )
    return parsed


def _parse_job_location(location: str = "", description: str = "") -> ParsedLocation:
    loc = _clean_location(location)
    loc_lower = loc.lower()
    desc = description or ""

    remote_codes = _extract_remote_country_codes(loc)
    desc_codes = _extract_description_country_codes(desc, loc)
    office_codes = _extract_office_country_codes(loc)
    allowed = remote_codes | desc_codes | office_codes

    if loc_lower in _COUNTRY_NAME_TO_CODE:
        allowed.add(_COUNTRY_NAME_TO_CODE[loc_lower])

    only_match = _ONLY_SUFFIX_RE.match(loc_lower)
    if only_match:
        code = _token_to_code(only_match.group(1))
        if code:
            allowed.add(code)

    # "Anywhere, USA" / "Worldwide, Canada" — a worldwide-sounding word
    # immediately qualified by an explicit country means "remote anywhere
    # *within that country*", not truly worldwide.
    comma_parts = [p.strip() for p in loc.split(",")]
    if len(comma_parts) == 2 and _normalize_token(comma_parts[0]) in _worldwide_markers():
        qualifier_code = _token_to_code(comma_parts[1])
        if qualifier_code:
            allowed.add(qualifier_code)

    allowed |= _anywhere_in_codes(loc)

    if not allowed and _AFRICA_WIDE_RE.match(loc.strip()):
        return ParsedLocation(is_worldwide=True, allowed_country_codes=None)

    if _has_worldwide_marker(loc) and not allowed:
        return ParsedLocation(is_worldwide=True, allowed_country_codes=None)

    if allowed:
        if _has_worldwide_marker(loc) and len(allowed) == 0:
            return ParsedLocation(is_worldwide=True, allowed_country_codes=None)
        label = loc or ", ".join(sorted(allowed))
        return ParsedLocation(
            is_worldwide=False,
            allowed_country_codes=frozenset(allowed),
            restriction_label=label,
        )

    if any(marker in loc_lower for marker in _restricted_markers()):
        return ParsedLocation(
            is_worldwide=False,
            allowed_country_codes=frozenset(),
            restriction_label=loc,
        )

    if desc_codes:
        return ParsedLocation(
            is_worldwide=False,
            allowed_country_codes=frozenset(desc_codes),
            restriction_label=loc or "description restriction",
        )

    if _location_is_bare_remote(loc) or not loc:
        if any(marker in (desc or "").lower() for marker in _restricted_markers()):
            return ParsedLocation(
                is_worldwide=False,
                allowed_country_codes=frozenset(desc_codes),
                restriction_label="description restriction",
            )
        return ParsedLocation(is_worldwide=True, allowed_country_codes=None)

    if _has_worldwide_marker(loc):
        return ParsedLocation(is_worldwide=True, allowed_country_codes=None)

    code = _token_to_code(loc)
    if code:
        return ParsedLocation(
            is_worldwide=False,
            allowed_country_codes=frozenset({code}),
            restriction_label=loc,
        )

    # An unrecognized place that never mentions remote work ("Zürich",
    # "Cheltenham") is an office location, not an open-to-anyone listing.
    # "remot" also covers Spanish/Portuguese "remoto"/"remota".
    if "remot" not in loc_lower:
        return ParsedLocation(
            is_worldwide=False,
            allowed_country_codes=frozenset(),
            restriction_label=loc,
        )

    return ParsedLocation(is_worldwide=True, allowed_country_codes=None)


def is_worldwide(location: str, description: str = "") -> bool:
    parsed = parse_job_location(location, description)
    if parsed.allowed_country_codes:
        return False
    if not parsed.is_worldwide and parsed.restriction_label:
        return False
    return parsed.is_worldwide


def candidate_matches_location(
    parsed: ParsedLocation,
    candidate_country: str,
) -> tuple[bool, str]:
    if parsed.is_worldwide or parsed.allowed_country_codes is None:
        return True, ""

    if not parsed.allowed_country_codes:
        return False, f"Location restricted: {parsed.restriction_label or 'unknown'}"

    cc = (candidate_country or "").upper()
    if not cc:
        return False, "Country-restricted role; set your country in profile"

    if cc in parsed.allowed_country_codes:
        return True, ""

    label = parsed.restriction_label or ", ".join(sorted(parsed.allowed_country_codes))
    return False, f"Restricted to {label}; candidate is {cc}"
