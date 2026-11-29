"""
Object storage that cannot leave its tenant: every key and prefix is checked against the scope before
the provider sees it, and a prefix never reaches an S3-style store without its trailing slash.
"""

import asyncio
import re
import string

import boto3
import pytest
from hypothesis import example, given, settings
from hypothesis import strategies as st
from moto import mock_aws

from app.db import ID_RE, TenancyViolation
from app.storage import LocalStorage, S3Storage, StorageProvider
from app.tenancy import DomainError, OrgScope, ProjectScope, TenantStorage
from app.tenancy.storage import _ID

BUCKET = "fa-test-tenant-bucket"
REGION = "us-east-1"

MEDIA = "org_1/prj_1/ses_1/media/000001.webm"
EVENTS = "org_1/prj_1/ses_1/events/000001.ndjson"

# Keys of seven tenants whose ids start alike: the shape of a real collision.
BUCKET_CONTENTS = [
    MEDIA,
    EVENTS,
    "org_1/prj_1/ses_10/events/000001.ndjson",  # same project, a session whose id starts like ses_1
    "org_1/prj_10/ses_1/events/000001.ndjson",  # same org, a project whose id starts like prj_1
    "org_1/prj_2/ses_1/events/000001.ndjson",
    "org_10/prj_1/ses_1/events/000001.ndjson",  # an org whose id starts like org_1
    "org_2/prj_1/ses_1/events/000001.ndjson",
]
OWN_KEYS = sorted(BUCKET_CONTENTS[:3])
ORG_KEYS = sorted(BUCKET_CONTENTS[:5])


class FakeProvider(StorageProvider):
    """
    An in-memory store with S3's raw string-prefix `list` (no directory semantics) that records every
    call. `leaky` makes `list` ignore its prefix, the way a buggy or hostile provider could.
    """

    def __init__(self, keys: list[str] | None = None, *, leaky: bool = False):
        self.objects = {key: b"x" for key in keys or []}
        self.calls: list[tuple[str, str]] = []
        self.leaky = leaky

    async def presign_put(
        self, key: str, *, content_type: str, content_length: int, expires_in_sec: int
    ) -> str:
        self.calls.append(("presign_put", key))
        return (
            f"https://store.invalid/{key}?put&ct={content_type}&len={content_length}"
            f"&ttl={expires_in_sec}"
        )

    async def presign_get(self, key: str, *, expires_in_sec: int) -> str:
        self.calls.append(("presign_get", key))
        return f"https://store.invalid/{key}?get&ttl={expires_in_sec}"

    async def put_object(self, key: str, body: bytes, content_type: str) -> None:
        self.calls.append(("put_object", key))
        self.objects[key] = body

    async def get_object(self, key: str) -> bytes | None:
        self.calls.append(("get_object", key))
        return self.objects.get(key)

    async def delete(self, key: str) -> None:
        self.calls.append(("delete", key))
        self.objects.pop(key, None)

    # `list_sizes` stays above `list`: below the method `list`, the name no longer means the builtin type.
    async def list_sizes(self, prefix: str) -> list[tuple[str, int]]:
        self.calls.append(("list_sizes", prefix))
        found = (k for k in self.objects if self.leaky or k.startswith(prefix))
        return sorted((k, len(self.objects[k])) for k in found)

    async def list(self, prefix: str):
        self.calls.append(("list", prefix))
        return sorted(key for key in self.objects if self.leaky or key.startswith(prefix))

    async def read_range(self, key: str, start: int, end: int):
        self.calls.append(("read_range", key))
        yield self.objects[key][start : end + 1]


def project(provider: StorageProvider | None = None, org: str = "org_1", prj: str = "prj_1"):
    return TenantStorage(FakeProvider() if provider is None else provider, ProjectScope(org, prj))


def whole_org(provider: StorageProvider | None = None, org: str = "org_1"):
    return TenantStorage(FakeProvider() if provider is None else provider, OrgScope(org))


# --- the hazard, and the keys the server builds ----------------------------------------------------


async def test_a_string_prefix_store_crosses_tenants_without_the_guard():
    """Positive control: this is why the guard exists. Everything below has to beat this behaviour."""
    store = FakeProvider(BUCKET_CONTENTS)
    assert len(await store.list("org_1/prj_1")) == 4  # includes prj_10's key
    assert "org_10/prj_1/ses_1/events/000001.ndjson" in await store.list("org_1")
    assert len(await store.list("org_1/prj_1/ses_1")) == 3  # includes ses_10's key


def test_keys_are_built_from_the_scope_and_validated_parts():
    storage = project()
    assert storage.scope == ProjectScope("org_1", "prj_1")
    assert storage.prefix == "org_1/prj_1/"
    assert storage.media_key("ses_1", 3, "webm") == "org_1/prj_1/ses_1/media/000003.webm"
    assert storage.media_key("ses_1", 0, "mp4") == "org_1/prj_1/ses_1/media/000000.mp4"
    assert storage.events_key("ses_1", 12) == "org_1/prj_1/ses_1/events/000012.ndjson"
    assert storage.events_key("ses_1", 999_999) == "org_1/prj_1/ses_1/events/999999.ndjson"
    assert storage.session_prefix("ses_1") == "org_1/prj_1/ses_1/"
    assert storage.final_media_key("ses_1", "webm") == "org_1/prj_1/ses_1/final/media.webm"
    assert storage.final_media_key("ses_1", "mp4") == "org_1/prj_1/ses_1/final/media.mp4"
    assert storage.final_events_key("ses_1") == "org_1/prj_1/ses_1/final/events.json.gz"
    with pytest.raises(DomainError):
        storage.final_media_key("ses_1", "exe")


@pytest.mark.parametrize("seq", [-1, 1_000_000, "1", 1.0, 1.5, None, True, False, b"1", [1]])
def test_a_bad_sequence_number_is_an_ordinary_400(seq):
    storage = project()
    assert storage.events_key("ses_1", 1)  # positive control
    for build in (
        lambda: storage.media_key("ses_1", seq, "webm"),
        lambda: storage.events_key("ses_1", seq),
    ):
        with pytest.raises(DomainError) as raised:
            build()
        assert (raised.value.status, raised.value.code) == (400, "bad_seq")


@pytest.mark.parametrize(
    "ext", ["exe", "WEBM", "", None, "webm/", "web", "ndjson", ".webm", "webm\n", 5]
)
def test_a_bad_file_type_is_an_ordinary_400(ext):
    storage = project()
    assert storage.media_key("ses_1", 1, "webm")  # positive control
    with pytest.raises(DomainError) as raised:
        storage.media_key("ses_1", 1, ext)
    assert (raised.value.status, raised.value.code) == (400, "bad_request")


@pytest.mark.parametrize("session_id", ["", "../x", "a/b", "ses 1", "x" * 65, "ses_1\n", None, 5])
def test_a_session_id_that_is_not_an_id_is_a_bug_not_an_answer(session_id):
    storage = project()
    for build in (
        lambda: storage.media_key(session_id, 1, "webm"),
        lambda: storage.events_key(session_id, 1),
        lambda: storage.session_prefix(session_id),
    ):
        with pytest.raises(TenancyViolation):
            build()


def test_an_org_scope_cannot_build_object_keys():
    storage = whole_org()
    for build in (
        lambda: storage.media_key("ses_1", 1, "webm"),
        lambda: storage.events_key("ses_1", 1),
        lambda: storage.session_prefix("ses_1"),
    ):
        with pytest.raises(TenancyViolation):
            build()


SESSION_IDS = st.from_regex(ID_RE.pattern, fullmatch=True)


@settings(max_examples=300, deadline=None)
@given(
    session_id=SESSION_IDS,
    seq=st.integers(0, 999_999),
    ext=st.sampled_from(["webm", "mp4"]),
)
def test_every_key_the_builder_makes_passes_its_own_check(session_id, seq, ext):
    storage = project()
    media = storage.media_key(session_id, seq, ext)
    events = storage.events_key(session_id, seq)
    assert storage.check_key(media) == media
    assert storage.check_key(events) == events
    assert media.split("/") == ["org_1", "prj_1", session_id, "media", f"{seq:06d}.{ext}"]
    assert events.split("/") == ["org_1", "prj_1", session_id, "events", f"{seq:06d}.ndjson"]


# --- the key check ---------------------------------------------------------------------------------

ACCEPTED = [
    # what the worker makes of a finished session (tenancy/finalize.py)
    "org_1/prj_1/ses_1/final/media.webm",
    "org_1/prj_1/ses_1/final/media.mp4",
    "org_1/prj_1/ses_1/final/events.json.gz",
    MEDIA,
    "org_1/prj_1/ses_1/media/000001.mp4",
    EVENTS,
    "org_1/prj_1/ses_1/events/999999.ndjson",
    "org_1/prj_1/ses-1/media/000000.webm",
    "org_1/prj_1/S1/media/000000.webm",
    "org_1/prj_1/" + "s" * 64 + "/events/000001.ndjson",
]

REFUSED = [
    # the final objects have exactly these names
    "org_2/prj_1/ses_1/final/media.webm",
    "org_1/prj_2/ses_1/final/events.json.gz",
    "org_1/prj_1/ses_1/final/media.exe",
    "org_1/prj_1/ses_1/final/media.WEBM",
    "org_1/prj_1/ses_1/final/events.json",
    "org_1/prj_1/ses_1/final/events.json.gz.bak",
    "org_1/prj_1/ses_1/final/000001.webm",
    "org_1/prj_1/ses_1/final/media.webm/",
    "org_1/prj_1/ses_1/final/../ses_2/media/000001.webm",
    # another tenant, and ids that only start like ours
    "org_2/prj_1/ses_1/media/000001.webm",
    "org_10/prj_1/ses_1/media/000001.webm",
    "org_1/prj_2/ses_1/media/000001.webm",
    "org_1/prj_10/ses_1/media/000001.webm",
    "ORG_1/prj_1/ses_1/media/000001.webm",
    "org_1x/prj_1/ses_1/media/000001.webm",
    # path tricks
    "org_1/prj_1/../prj_2/ses_1/media/000001.webm",
    "org_1/prj_1/ses_1/media/../../../prj_2/ses_1/events/000001.ndjson",
    "org_1/prj_1/./ses_1/media/000001.webm",
    "org_1/prj_1/ses_1/media/./000001.webm",
    "../org_2/prj_1/ses_1/media/000001.webm",
    "/org_1/prj_1/ses_1/media/000001.webm",
    "org_1//prj_1/ses_1/media/000001.webm",
    "org_1/prj_1//ses_1/media/000001.webm",
    "org_1/prj_1/ses_1//media/000001.webm",
    "org_1/prj_1/ses_1/media//000001.webm",
    "org_1\\prj_1\\ses_1\\media\\000001.webm",
    "org_1/prj_1/%2e%2e/ses_1/media/000001.webm",
    "org_1/prj_1/ses_1/media/000001.webm/",
    "org_1/prj_1/ses_1/media/000001.webm/extra",
    # a key of the wrong shape inside the right project
    "org_1/prj_1/ses_1/media/000001.webm\n",
    "org_1/prj_1/ses_1\n/media/000001.webm",
    "org_1/prj_1/ses_1/media/000001.WEBM",
    "org_1/prj_1/ses_1/media/000001.ndjson",
    "org_1/prj_1/ses_1/events/000001.webm",
    "org_1/prj_1/ses_1/media/1.webm",
    "org_1/prj_1/ses_1/media/0000001.webm",
    "org_1/prj_1/ses_1/media/00000a.webm",
    "org_1/prj_1/ses_1/media/０００００１.webm",  # fullwidth digits
    "org_1/prj_1/ses_1/media/٠٠٠٠٠١.webm",  # Arabic-Indic digits
    "org_1/prj_1/ses_1/events/０００００１.ndjson",
    "org_1/prj_1/ses_1/events/٠٠٠٠٠١.ndjson",
    "org_1/prj_1/ses_1/media/000001.exe",
    "org_1/prj_1/ses_1/media/000001.webm.exe",
    "org_1/prj_1/ses_1/media/000001.mp3",
    "org_1/prj_1/ses_1/events/000001.json",
    "org_1/prj_1/ses_1/events/000001.ndjson.bak",
    "org_1/prj_1/ses_1/other/000001.webm",
    "org_1/prj_1/ses_1/000001.webm",
    "org_1/ses_1/media/000001.webm",
    "org_1/prj_1/ses 1/media/000001.webm",
    "org_1/prj_1/ses_1\x00/media/000001.webm",
    "org_1/prj_1/" + "s" * 65 + "/media/000001.webm",
    "org_1/prj_1/ses_1/media/000001.webm ",
    " org_1/prj_1/ses_1/media/000001.webm",
    "_probe/123",
    "",
    "/",
]

NOT_STRINGS = [None, 5, b"org_1/prj_1/ses_1/media/000001.webm", ["org_1"], {"k": "v"}]


@pytest.mark.parametrize("key", ACCEPTED)
def test_a_project_accepts_exactly_its_own_object_keys(key):
    assert project().check_key(key) == key  # returned as is: nothing is normalised behind our back


@pytest.mark.parametrize("key", [*REFUSED, *NOT_STRINGS])
def test_a_project_refuses_everything_else(key):
    storage = project()
    assert storage.check_key(MEDIA) == MEDIA  # positive control: the check does accept a real key
    with pytest.raises(TenancyViolation):
        storage.check_key(key)


@pytest.mark.parametrize(
    "key",
    [
        "org_1/prj_9/ses_1/media/000001.webm",
        MEDIA,
        EVENTS,
    ],
)
def test_an_org_accepts_the_keys_of_all_its_projects(key):
    assert whole_org().check_key(key) == key


@pytest.mark.parametrize(
    "key",
    [
        "org_2/prj_1/ses_1/media/000001.webm",
        "org_10/prj_1/ses_1/media/000001.webm",
        "org_1x/prj_1/ses_1/media/000001.webm",
        "ORG_1/prj_1/ses_1/media/000001.webm",
        "org_1/prj_1/../../org_2/prj_1/ses_1/media/000001.webm",
        "org_1/prj_1/ses_1/media/000001.webm\n",
        "",
        None,
    ],
)
def test_an_org_refuses_other_orgs_and_malformed_keys(key):
    storage = whole_org()
    assert storage.check_key(MEDIA) == MEDIA
    with pytest.raises(TenancyViolation):
        storage.check_key(key)


# --- the prefix check ------------------------------------------------------------------------------

PROJECT_PREFIXES = {
    "org_1/prj_1": "org_1/prj_1/",
    "org_1/prj_1/": "org_1/prj_1/",
    "org_1/prj_1/ses_1": "org_1/prj_1/ses_1/",
    "org_1/prj_1/ses_1/": "org_1/prj_1/ses_1/",
    "org_1/prj_1/ses_1/media": "org_1/prj_1/ses_1/media/",
    "org_1/prj_1/ses_1/events/": "org_1/prj_1/ses_1/events/",
    "org_1/prj_1/ses_1/final": "org_1/prj_1/ses_1/final/",
}

PROJECT_PREFIXES_REFUSED = [
    "",
    "/",
    ".",
    "..",
    "*",
    "org_1",  # a project may not list its whole org
    "org_1/",
    "org_2/prj_1",
    "org_10/prj_1/",
    "org_1/prj_2",
    "org_1/prj_10",
    "org_1/prj_10/",
    "org_1/prj_1/..",
    "org_1/prj_1/../prj_2/",
    "org_1/prj_1//",
    "org_1/prj_1/ses_1//",
    "/org_1/prj_1/",
    "org_1/prj_1/*",
    "org_1/prj_1\n",
    "org_1/prj_1/ses_1\n",
    "org_1/prj_1/ses 1",
    "org_1\\prj_1",
    "org_1/prj_1/ses_1/other",
    "org_1/prj_1/ses_1/media/x",
    "org_1/prj_1/ses_1/media/extra/",
    "org_1/prj_1/ses_1/media/000001.webm",  # an object key is not a prefix
    "org_1/prj_1/ses_1/media/000001.webm/",
]


@pytest.mark.parametrize(("given", "expected"), PROJECT_PREFIXES.items())
def test_a_project_prefix_gets_its_trailing_slash(given, expected):
    assert project().check_prefix(given) == expected


@pytest.mark.parametrize("prefix", [*PROJECT_PREFIXES_REFUSED, *NOT_STRINGS])
def test_a_project_refuses_every_other_prefix(prefix):
    storage = project()
    assert storage.check_prefix("org_1/prj_1") == "org_1/prj_1/"  # positive control
    with pytest.raises(TenancyViolation):
        storage.check_prefix(prefix)


@pytest.mark.parametrize(
    ("given", "expected"),
    [
        ("org_1", "org_1/"),
        ("org_1/", "org_1/"),
        ("org_1/prj_9", "org_1/prj_9/"),
        ("org_1/prj_9/ses_1/events", "org_1/prj_9/ses_1/events/"),
    ],
)
def test_an_org_may_list_inside_itself(given, expected):
    assert whole_org().check_prefix(given) == expected


@pytest.mark.parametrize(
    "prefix",
    [
        "",
        "/",
        "org_10",
        "org_10/",
        "org_2",
        "org_1x",
        "ORG_1",
        "org_1/..",
        "org_1//",
        "org_1\n",
        None,
        5,
    ],
)
def test_an_org_refuses_a_similar_org_and_malformed_prefixes(prefix):
    storage = whole_org()
    assert storage.check_prefix("org_1") == "org_1/"
    with pytest.raises(TenancyViolation):
        storage.check_prefix(prefix)


# --- both checks against an independent statement of the rule --------------------------------------

_OBJECT_TAIL = re.compile(r"(media/[0-9]{6}\.(webm|mp4)|events/[0-9]{6}\.ndjson)")


def key_rule(candidate: str, org: str, prj: str | None) -> bool:
    """The rule in words, written with split() instead of one regex, so the two can disagree."""
    parts = candidate.split("/")
    if len(parts) != 5:
        return False
    org_id, project_id, session_id, kind, name = parts
    if org_id != org or (prj is not None and project_id != prj):
        return False
    if not (ID_RE.fullmatch(project_id) and ID_RE.fullmatch(session_id)):
        return False
    return _OBJECT_TAIL.fullmatch(f"{kind}/{name}") is not None


def prefix_rule(candidate: str, org: str, prj: str | None) -> bool:
    parts = (candidate if candidate.endswith("/") else candidate + "/")[:-1].split("/")
    if not 1 <= len(parts) <= 4:
        return False
    if not all(ID_RE.fullmatch(part) for part in parts[:3]):
        return False
    if len(parts) == 4 and parts[3] not in ("media", "events"):
        return False
    if parts[0] != org:
        return False
    return prj is None or (len(parts) >= 2 and parts[1] == prj)


def pick(good: list[str], bad: list[str]):
    return st.sampled_from(good * 4 + bad)  # mostly valid, so that accepted keys really occur


KEYS = st.tuples(
    pick(["org_1", "org_1"], ["org_10", "org_2", "ORG_1", "", "..", "org_1\n"]),
    pick(["prj_1", "prj_9"], ["prj_10", "prj_2", "", "..", ".", "prj 1"]),
    pick(["ses_1", "ses-2", "S3"], ["ses_10", "", "..", ".", "ses/x", "ses\n"]),
    pick(["media", "events"], ["other", "..", "", "MEDIA"]),
    pick(
        ["000001.webm", "000001.mp4", "000001.ndjson", "000000.webm", "999999.ndjson"],
        ["1.webm", "../x", "", "000001.WEBM", "0000001.webm", "000001.webm\n", "０００００１.webm"],
    ),
).map("/".join)

NOISE = st.text(alphabet=string.ascii_letters + string.digits + "_-./\n\x00% \\é٣", max_size=60)
PATHS = st.lists(
    st.sampled_from(
        [
            "org_1",
            "prj_1",
            "ses_1",
            "media",
            "events",
            "000001.webm",
            "..",
            ".",
            "",
            "org_10",
            "prj_10",
        ]
    ),
    max_size=7,
).map("/".join)

SCOPES = [
    ("project", lambda: project(), "org_1", "prj_1"),
    ("org", lambda: whole_org(), "org_1", None),
]


@settings(max_examples=2500, deadline=None)
@given(candidate=st.one_of(KEYS, PATHS, NOISE))
@example(MEDIA)
@example(EVENTS)
@example("org_1/prj_9/ses_1/events/000001.ndjson")
def test_the_key_check_matches_the_rule_and_an_accepted_key_is_always_inside(candidate):
    for _name, make, org, prj in SCOPES:
        storage = make()
        try:
            checked = storage.check_key(candidate)
        except TenancyViolation:
            assert not key_rule(candidate, org, prj), candidate
            continue
        assert key_rule(candidate, org, prj), candidate
        parts = checked.split("/")
        assert checked == candidate
        assert checked.startswith(storage.prefix)
        assert len(parts) == 5
        assert not {"", ".", ".."} & set(parts)
        assert parts[0] == org
        assert prj is None or parts[1] == prj


PREFIXES = st.tuples(
    pick(["org_1"], ["org_10", "org_2", "", "..", "ORG_1"]),
    pick(["prj_1", "prj_9"], ["prj_10", "prj_2", "", ".."]),
    pick(["ses_1", "ses_2"], ["ses_10", "", "..", "ses\n"]),
    pick(["media", "events"], ["other", "", "000001.webm"]),
    st.sampled_from(["", "", "/"]),
).flatmap(lambda parts: st.integers(1, 4).map(lambda depth: "/".join(parts[:depth]) + parts[4]))


@settings(max_examples=2500, deadline=None)
@given(candidate=st.one_of(PREFIXES, PATHS, NOISE))
@example("org_1/prj_1")
@example("org_1/prj_1/ses_1/media/")
@example("org_1")
def test_the_prefix_check_matches_the_rule_and_an_accepted_prefix_is_always_inside(candidate):
    for _name, make, org, prj in SCOPES:
        storage = make()
        try:
            checked = storage.check_prefix(candidate)
        except TenancyViolation:
            assert not prefix_rule(candidate, org, prj), candidate
            continue
        assert prefix_rule(candidate, org, prj), candidate
        assert checked.endswith("/")
        assert checked.startswith(f"{org}/")
        assert prj is None or checked.startswith(f"{org}/{prj}/")
        assert checked in (candidate, candidate + "/")


def test_the_object_key_id_pattern_is_the_validator_id_pattern():
    """The storage regex embeds the id rule; it must stay the rule the database validators enforce."""
    for value in [
        "a",
        "A",
        "0",
        "a-b_c",
        "_a",
        "-a",
        "",
        "a" * 64,
        "a" * 65,
        "a\n",
        "é",
        "٣",
        "a b",
    ]:
        assert (re.fullmatch(_ID, value) is not None) == (ID_RE.fullmatch(value) is not None), value


@settings(max_examples=500, deadline=None)
@given(st.text(alphabet=string.ascii_letters + string.digits + "_-\n é٣./", max_size=70))
def test_the_id_pattern_agrees_on_arbitrary_text(value):
    assert (re.fullmatch(_ID, value) is not None) == (ID_RE.fullmatch(value) is not None)


# --- what the provider sees ------------------------------------------------------------------------


async def test_a_project_lists_only_its_own_keys_and_the_provider_gets_a_slash():
    provider = FakeProvider(BUCKET_CONTENTS)
    assert await project(provider).list() == OWN_KEYS
    assert provider.calls == [("list", "org_1/prj_1/")]


async def test_a_session_listing_does_not_include_a_session_whose_id_starts_the_same():
    provider = FakeProvider(BUCKET_CONTENTS)
    storage = project(provider)
    expected = [MEDIA, EVENTS]
    assert await storage.list(storage.session_prefix("ses_1")) == sorted(expected)
    assert await storage.list("org_1/prj_1/ses_1") == sorted(expected)  # no slash given: added
    assert provider.calls == [("list", "org_1/prj_1/ses_1/")] * 2


async def test_an_org_lists_all_its_projects_but_not_an_org_whose_id_starts_the_same():
    provider = FakeProvider(BUCKET_CONTENTS)
    assert await whole_org(provider).list() == ORG_KEYS
    assert provider.calls == [("list", "org_1/")]


async def test_a_provider_that_ignores_the_prefix_cannot_widen_a_listing():
    provider = FakeProvider(BUCKET_CONTENTS, leaky=True)
    assert len(await provider.list("org_1/prj_1/")) == len(BUCKET_CONTENTS)  # positive control
    assert await project(provider).list() == OWN_KEYS
    assert await whole_org(provider).list() == ORG_KEYS
    # The tenants whose ids merely start like ours each see only their own single key.
    assert await project(provider, org="org_10").list() == [
        "org_10/prj_1/ses_1/events/000001.ndjson"
    ]
    assert await project(provider, prj="prj_10").list() == [
        "org_1/prj_10/ses_1/events/000001.ndjson"
    ]


async def test_each_operation_forwards_the_checked_key_unchanged():
    provider = FakeProvider([MEDIA])
    storage = project(provider)
    signed = await storage.presign_put(
        MEDIA, content_type="video/webm", content_length=7, expires_in_sec=60
    )
    assert "ttl=60" in signed and "len=7" in signed  # the declared length is forwarded to be signed
    assert "ttl=30" in await storage.presign_get(MEDIA, expires_in_sec=30)
    await storage.put_object(EVENTS, b"hello", "application/x-ndjson")
    assert await storage.get_object(EVENTS) == b"hello"
    assert await storage.get_object("org_1/prj_1/ses_1/events/000002.ndjson") is None
    await storage.delete(EVENTS)
    assert EVENTS not in provider.objects
    assert provider.calls == [
        ("presign_put", MEDIA),
        ("presign_get", MEDIA),
        ("put_object", EVENTS),
        ("get_object", EVENTS),
        ("get_object", "org_1/prj_1/ses_1/events/000002.ndjson"),
        ("delete", EVENTS),
    ]


async def test_sizes_stay_inside_the_scope_and_a_range_is_read_only_from_an_own_key():
    leaky = FakeProvider(
        BUCKET_CONTENTS, leaky=True
    )  # a provider that ignores the prefix it was given
    assert await project(leaky).list_sizes() == [(key, 1) for key in OWN_KEYS]
    assert [key for key, _ in await whole_org(leaky).list_sizes()] == ORG_KEYS
    assert [key for key, _ in await project(leaky).list_sizes("org_1/prj_1/ses_1/")] == [
        EVENTS,
        MEDIA,
    ]

    provider = FakeProvider([MEDIA])
    storage = project(provider)
    assert [piece async for piece in storage.read_range(MEDIA, 0, 0)] == [b"x"]
    foreign = "org_2/prj_1/ses_1/media/000001.webm"
    with pytest.raises(TenancyViolation):
        storage.read_range(foreign, 0, 0)  # refused at the call, before anything is iterated
    assert provider.calls == [("read_range", MEDIA)]


async def test_a_refused_key_or_prefix_never_reaches_the_provider():
    provider = FakeProvider(BUCKET_CONTENTS)
    storage = project(provider)
    foreign = "org_2/prj_1/ses_1/media/000001.webm"
    sibling = "org_1/prj_10/ses_1/events/000001.ndjson"
    operations = [
        lambda: storage.presign_put(
            foreign, content_type="video/webm", content_length=7, expires_in_sec=60
        ),
        lambda: storage.presign_get(sibling, expires_in_sec=60),
        lambda: storage.put_object(foreign, b"x", "video/webm"),
        lambda: storage.put_object(
            "org_1/prj_1/../prj_10/ses_1/events/000001.ndjson", b"x", "text/plain"
        ),
        lambda: storage.get_object(sibling),
        lambda: storage.delete(sibling),
        lambda: storage.list("org_1"),
        lambda: storage.list("org_2/prj_1"),
        lambda: storage.list("org_1/prj_10"),
        lambda: storage.purge("org_1"),
        lambda: storage.purge("org_1/prj_10"),
        lambda: storage.purge("/"),
        lambda: storage.purge(""),
    ]
    for operation in operations:
        with pytest.raises(TenancyViolation):
            await operation()
    assert provider.calls == []
    assert sorted(provider.objects) == sorted(BUCKET_CONTENTS)


# --- purge -----------------------------------------------------------------------------------------


async def test_purge_removes_everything_under_the_scope_and_nothing_beside_it():
    junk = [
        "org_1/prj_1/stray.txt",
        "org_1/prj_1/ses_1/media/junk.bin",
        "org_1/prj_1/ses_1/notes/a",
    ]
    provider = FakeProvider([*BUCKET_CONTENTS, *junk])
    removed = await project(provider).purge()
    assert removed == len(OWN_KEYS) + len(
        junk
    )  # unexpected shapes go too: they are what a purge is for
    assert sorted(provider.objects) == sorted(
        BUCKET_CONTENTS[3:]
    )  # prj_10, prj_2, org_10, org_2 stay
    assert await project(provider).purge() == 0  # idempotent


async def test_purge_of_one_session_leaves_the_other_sessions():
    provider = FakeProvider(BUCKET_CONTENTS)
    storage = project(provider)
    assert await storage.purge(storage.session_prefix("ses_1")) == 2
    assert sorted(provider.objects) == sorted(
        BUCKET_CONTENTS[2:]
    )  # ses_10 and everything else stay


async def test_an_org_purge_takes_all_its_projects_but_not_a_similar_org():
    provider = FakeProvider(BUCKET_CONTENTS)
    assert await whole_org(provider).purge() == len(ORG_KEYS)
    assert sorted(provider.objects) == sorted(BUCKET_CONTENTS[5:])


async def test_a_purge_through_a_provider_that_ignores_the_prefix_deletes_only_its_own_keys():
    provider = FakeProvider(BUCKET_CONTENTS, leaky=True)
    assert await project(provider).purge() == len(OWN_KEYS)
    assert sorted(provider.objects) == sorted(BUCKET_CONTENTS[3:])
    assert {key for op, key in provider.calls if op == "delete"} == set(OWN_KEYS)


# --- against real stores ---------------------------------------------------------------------------


@pytest.fixture
def local(tmp_path):
    return LocalStorage(tmp_path / "objects", "test-secret")


async def test_on_local_disk_neighbouring_ids_stay_apart(local):
    mine = TenantStorage(local, ProjectScope("org_1", "prj_1"))
    neighbours = [
        TenantStorage(local, ProjectScope("org_1", "prj_10")),
        TenantStorage(local, ProjectScope("org_10", "prj_1")),
        TenantStorage(local, ProjectScope("org_2", "prj_1")),
    ]
    everyone = [mine, *neighbours]
    for storage in everyone:
        await storage.put_object(storage.events_key("ses_1", 1), b"events", "application/x-ndjson")
        await storage.put_object(storage.media_key("ses_1", 1, "webm"), b"media", "video/webm")

    for storage in everyone:
        assert await storage.list() == [
            storage.events_key("ses_1", 1),
            storage.media_key("ses_1", 1, "webm"),
        ]
    with pytest.raises(TenancyViolation):
        await mine.get_object(neighbours[0].events_key("ses_1", 1))
    with pytest.raises(TenancyViolation):
        await mine.list(neighbours[1].prefix)

    assert await mine.purge() == 2
    assert await mine.list() == []
    for storage in neighbours:
        assert len(await storage.list()) == 2
        assert await storage.get_object(storage.events_key("ses_1", 1)) == b"events"


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def aws(monkeypatch):
    for name in (
        "AWS_PROFILE",
        "AWS_SESSION_TOKEN",
        "S3_BUCKET",
        "S3_REGION",
        "S3_ENDPOINT_URL",
        "STORAGE_BACKEND",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", REGION)
    with mock_aws():
        client = boto3.client("s3", region_name=REGION)
        client.create_bucket(Bucket=BUCKET)
        yield client


def bucket_keys(client, prefix: str = "") -> list[str]:
    pages = client.get_paginator("list_objects_v2").paginate(Bucket=BUCKET, Prefix=prefix)
    return sorted(obj["Key"] for page in pages for obj in page.get("Contents", []))


@pytest.mark.parametrize("key_prefix", ["", "env", "env/dev"])
def test_on_s3_neighbouring_ids_stay_apart(aws, key_prefix):
    root = f"{key_prefix}/" if key_prefix else ""
    provider = S3Storage.managed(BUCKET, region=REGION, key_prefix=key_prefix)
    mine = TenantStorage(provider, ProjectScope("org_1", "prj_1"))
    neighbours = [
        TenantStorage(provider, ProjectScope("org_1", "prj_10")),
        TenantStorage(provider, ProjectScope("org_10", "prj_1")),
        TenantStorage(provider, ProjectScope("org_2", "prj_1")),
    ]
    everyone = [mine, *neighbours]

    async def fill():
        for storage in everyone:
            await storage.put_object(storage.events_key("ses_1", 1), b"e", "application/x-ndjson")

    run(fill())
    # Something outside the provider's own prefix, and something that merely starts like it.
    aws.put_object(Bucket=BUCKET, Key="elsewhere/org_1/prj_1/ses_1/events/000001.ndjson", Body=b"x")
    if key_prefix:
        aws.put_object(
            Bucket=BUCKET, Key=f"{key_prefix}2/org_1/prj_1/ses_1/events/000001.ndjson", Body=b"x"
        )

    # Positive control: S3 itself matches raw string prefixes, so the neighbours really are in reach.
    assert len(bucket_keys(aws, f"{root}org_1/prj_1")) == 2  # prj_1 and prj_10
    assert len(bucket_keys(aws, f"{root}org_1")) == 3  # org_1/prj_1, org_1/prj_10 and org_10/prj_1

    for storage in everyone:
        assert run(storage.list()) == [storage.events_key("ses_1", 1)]
    org_keys = run(TenantStorage(provider, OrgScope("org_1")).list())
    assert org_keys == sorted([mine.events_key("ses_1", 1), neighbours[0].events_key("ses_1", 1)])

    before = len(bucket_keys(aws))
    assert run(mine.purge()) == 1
    assert len(bucket_keys(aws)) == before - 1
    assert f"{root}org_1/prj_1/ses_1/events/000001.ndjson" not in bucket_keys(aws)
    for storage in neighbours:
        assert run(storage.list()) == [storage.events_key("ses_1", 1)]
    assert "elsewhere/org_1/prj_1/ses_1/events/000001.ndjson" in bucket_keys(aws)
