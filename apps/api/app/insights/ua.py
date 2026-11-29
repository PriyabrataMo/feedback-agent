"""
A User-Agent string, read once: which browser and version, which operating system, and what kind of device.

The patterns are ordered because browsers lie: Edge, Opera and Samsung Internet all say "Chrome" and "Safari" too, and every
iOS browser says "Safari". A string nothing matches reads as "Other" rather than being guessed at. macOS is reported
without a version because Chrome, Firefox and Safari all freeze it at 10.15, and Windows 10 and 11 are one `NT 10.0`.
"""

import re
from typing import Final, NamedTuple

Device = str  # "desktop" | "mobile" | "tablet"


class Agent(NamedTuple):
    browser: str
    browser_version: str | None
    os: str
    os_version: str | None
    device: Device


# First match wins.
_BROWSERS: Final = (
    ("Edge", re.compile(r"\b(?:Edg|EdgA|EdgiOS|Edge)/(\d+)")),
    ("Opera", re.compile(r"\b(?:OPR|Opera)/(\d+)")),
    ("Samsung Internet", re.compile(r"\bSamsungBrowser/(\d+)")),
    ("Firefox", re.compile(r"\b(?:Firefox|FxiOS)/(\d+)")),
    ("Chrome", re.compile(r"\b(?:Chrome|CriOS)/(\d+)")),
    ("Safari", re.compile(r"\bVersion/(\d+)[\d.]*\s.*\bSafari/")),
    ("Internet Explorer", re.compile(r"\bMSIE (\d+)|\bTrident/.*\brv:(\d+)")),
)
_WINDOWS: Final = {"6.1": "7", "6.2": "8", "6.3": "8.1"}


def _browser(ua: str) -> tuple[str, str | None]:
    for name, pattern in _BROWSERS:
        if found := pattern.search(ua):
            return name, next(g for g in found.groups() if g)
    return "Other", None


def _os(ua: str) -> tuple[str, str | None]:
    if found := re.search(r"\b(?:iPhone|iPad|iPod)\b.*?\bOS (\d+)", ua):
        return "iOS", found.group(1)
    if found := re.search(r"\bAndroid (\d+)", ua):
        return "Android", found.group(1)
    if found := re.search(r"\bWindows NT (\d+\.\d+)", ua):
        return "Windows", _WINDOWS.get(found.group(1))
    if found := re.search(r"\bMac OS X (\d+)[_.](\d+)", ua):
        major, minor = int(found.group(1)), int(found.group(2))
        if major == 10:
            return "macOS", f"10.{minor}" if minor < 15 else None
        return "macOS", str(major)
    if "CrOS" in ua:
        return "ChromeOS", None
    if "Linux" in ua or "X11" in ua:
        return "Linux", None
    return "Other", None


def _device(ua: str) -> Device:
    if "iPad" in ua or "Tablet" in ua or ("Android" in ua and "Mobile" not in ua):
        return "tablet"
    if re.search(r"\b(?:iPhone|iPod|Mobile|Android)\b", ua):
        return "mobile"
    return "desktop"


def parse(user_agent: str) -> Agent:
    """Never raises: a missing or odd string is `Other` on a desktop."""
    ua = user_agent[:512]
    browser, version = _browser(ua)
    system, system_version = _os(ua)
    return Agent(browser, version, system, system_version, _device(ua))
