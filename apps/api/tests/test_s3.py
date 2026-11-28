import asyncio
import tempfile
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlparse

import boto3
import pytest
from botocore.exceptions import ClientError
from moto import mock_aws

import app.storage.s3 as s3_module
from app.config import S3Config, Settings
from app.storage import (
    ByobConfig,
    LocalStorage,
    S3Storage,
    StorageConfigError,
    reset_storage_cache,
    storage_for,
)

BUCKET = "fa-test-bucket"
REGION = "us-east-1"


@pytest.fixture(autouse=True)
def aws_env(monkeypatch):
    for k in (
        "AWS_PROFILE",
        "AWS_SESSION_TOKEN",
        "S3_BUCKET",
        "S3_REGION",
        "S3_ENDPOINT_URL",
        "STORAGE_BACKEND",
    ):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", REGION)
    reset_storage_cache()
    yield
    reset_storage_cache()


@pytest.fixture
def s3():
    with mock_aws():
        boto3.client("s3", region_name=REGION).create_bucket(Bucket=BUCKET)
        yield S3Storage.managed(BUCKET, region=REGION)


def run(coro):
    return asyncio.run(coro)


def test_put_get_roundtrip_and_content_type(s3):
    run(s3.put_object("proj/sess/events/000001.ndjson", b"hello", "application/x-ndjson"))
    assert run(s3.get_object("proj/sess/events/000001.ndjson")) == b"hello"
    head = boto3.client("s3", region_name=REGION).head_object(
        Bucket=BUCKET, Key="proj/sess/events/000001.ndjson"
    )
    assert head["ContentType"] == "application/x-ndjson"


def test_get_missing_returns_none(s3):
    assert run(s3.get_object("nope/missing")) is None


def test_put_file_stores_the_object_with_its_type_and_encoding(s3):
    key = "p/s/final/events.json.gz"
    with tempfile.TemporaryFile() as source:
        source.write(b"packed")  # left at its end: put_file reads from the start
        run(s3.put_file(key, source, "application/json", content_encoding="gzip"))
    head = boto3.client("s3", region_name=REGION).head_object(Bucket=BUCKET, Key=key)
    assert (head["ContentType"], head["ContentEncoding"], head["ContentLength"]) == (
        "application/json",
        "gzip",
        6,
    )
    assert run(s3.get_object(key)) == b"packed"


def test_put_file_sends_a_large_file_in_parts_and_without_an_encoding_when_none_is_given(s3):
    body = bytes(range(256)) * (9 * 4096)  # 9 MB: past the 8 MB part size
    key = "p/s/final/media.webm"
    with tempfile.TemporaryFile() as source:
        source.write(body)
        run(s3.put_file(key, source, "video/webm"))
    head = boto3.client("s3", region_name=REGION).head_object(Bucket=BUCKET, Key=key)
    assert head["ContentLength"] == len(body) and "ContentEncoding" not in head
    assert run(s3.get_object(key)) == body


def test_local_put_file_writes_the_whole_file(tmp_path):
    local = LocalStorage(tmp_path, "secret")
    with tempfile.TemporaryFile() as source:
        source.write(b"abcdef")
        run(local.put_file("o/p/s/final/media.webm", source, "video/webm"))
    assert run(local.get_object("o/p/s/final/media.webm")) == b"abcdef"


def test_list_sorted_directory_semantics_and_pagination(s3):
    for i in (10, 2, 33, 1):
        run(s3.put_object(f"p/s/media/{i:06d}.webm", b"x", "video/webm"))
    run(
        s3.put_object("p/s2/media/000000.webm", b"x", "video/webm")
    )  # sibling with a shared name prefix
    assert run(s3.list("p/s")) == [f"p/s/media/{i:06d}.webm" for i in (1, 2, 10, 33)]
    assert run(s3.list("p/none")) == []


def test_list_over_1000_keys(s3):
    client = boto3.client("s3", region_name=REGION)
    for i in range(1005):
        client.put_object(Bucket=BUCKET, Key=f"big/{i:06d}", Body=b"")
    keys = run(s3.list("big"))
    assert len(keys) == 1005 and keys == sorted(keys)


def test_delete(s3):
    run(s3.put_object("a/b", b"1", "text/plain"))
    run(s3.delete("a/b"))
    assert run(s3.get_object("a/b")) is None
    run(s3.delete("a/b"))  # deleting a missing key is not an error


def test_list_sizes_pairs_each_key_with_its_size(s3):
    run(s3.put_object("p/s/media/000001.webm", b"12345", "video/webm"))
    run(s3.put_object("p/s/media/000000.webm", b"12", "video/webm"))
    run(s3.put_object("p/sx/media/000000.webm", b"x", "video/webm"))  # a sibling, not under p/s/
    sizes = run(s3.list_sizes("p/s"))
    assert sizes == [("p/s/media/000000.webm", 2), ("p/s/media/000001.webm", 5)]
    assert run(s3.list("p/s")) == [key for key, _ in sizes]
    assert run(s3.list_sizes("p/none")) == []


def test_read_range_reads_only_the_bytes_asked_for_and_in_pieces(s3, monkeypatch):
    run(s3.put_object("p/s/media/000000.webm", b"0123456789", "video/webm"))
    monkeypatch.setattr(s3_module, "READ_PIECE", 3)

    async def pieces(start, end):
        return [piece async for piece in s3.read_range("p/s/media/000000.webm", start, end)]

    assert run(pieces(2, 8)) == [b"234", b"567", b"8"]
    assert run(pieces(0, 0)) == [b"0"]
    assert run(pieces(9, 9)) == [b"9"]


def test_delete_many_goes_in_batches_and_skips_keys_that_are_not_there(s3):
    client = boto3.client("s3", region_name=REGION)
    for i in range(1005):  # more than the 1000 keys one DeleteObjects call takes
        client.put_object(Bucket=BUCKET, Key=f"many/{i:06d}", Body=b"")
    run(s3.delete_many([*run(s3.list("many")), "many/never-existed"]))
    assert run(s3.list("many")) == []
    run(s3.delete_many([]))


def test_delete_many_says_so_when_s3_refuses_a_key():
    class Refusing:
        def delete_objects(self, **_):
            return {"Errors": [{"Code": "AccessDenied"}]}

    with pytest.raises(RuntimeError, match="AccessDenied"):
        run(S3Storage(BUCKET, lambda: Refusing()).delete_many(["a/b"]))


def test_key_prefix_applied_and_stripped():
    with mock_aws():
        boto3.client("s3", region_name=REGION).create_bucket(Bucket=BUCKET)
        st = S3Storage.managed(BUCKET, region=REGION, key_prefix="showbug")
        run(st.put_object("p/s/1", b"x", "text/plain"))
        raw = boto3.client("s3", region_name=REGION).list_objects_v2(Bucket=BUCKET)["Contents"]
        assert [o["Key"] for o in raw] == ["showbug/p/s/1"]
        assert run(st.list("p")) == ["p/s/1"]
        assert run(st.list("")) == ["p/s/1"]


@pytest.mark.parametrize("bad", ["", "/abs", "a/../b", "../x"])
def test_rejects_bad_keys(s3, bad):
    with pytest.raises(ValueError):
        run(s3.put_object(bad, b"x", "text/plain"))


def test_presign_put_url_shape_and_content_type_is_signed(s3):
    url = run(
        s3.presign_put(
            "p/s/media/000001.webm",
            content_type="video/webm",
            content_length=123,
            expires_in_sec=300,
        )
    )
    u = urlparse(url)
    q = parse_qs(u.query)
    assert u.scheme == "https" and u.netloc.startswith(f"{BUCKET}.s3")
    assert u.path == "/p/s/media/000001.webm"
    assert q["X-Amz-Expires"] == ["300"]
    assert q["X-Amz-Algorithm"] == ["AWS4-HMAC-SHA256"]
    # Both are signed headers, so S3 refuses a PUT whose type or length is another one.
    assert q["X-Amz-SignedHeaders"][0].split(";") == ["content-length", "content-type", "host"]
    assert "testing" not in url.replace("X-Amz-Credential=testing", "")  # secret never in URL


def s3_accepts(url: str, headers: dict[str, str]) -> bool:
    """
    What S3 does with a presigned PUT: rebuild the SigV4 canonical request from the request it received,
    using the headers the URL says are signed, and compare its signature with the one in the URL.
    """
    import hashlib
    import hmac
    from urllib.parse import quote

    u = urlparse(url)
    q = parse_qs(u.query, keep_blank_values=True)
    given = q.pop("X-Amz-Signature")[0]
    signed = q["X-Amz-SignedHeaders"][0].split(";")
    seen = {"host": u.netloc, **{k.lower(): v for k, v in headers.items()}}
    canonical = "\n".join(
        [
            "PUT",
            u.path,
            "&".join(f"{quote(k, safe='')}={quote(v[0], safe='')}" for k, v in sorted(q.items())),
            "".join(f"{h}:{seen[h].strip()}\n" for h in signed),
            ";".join(signed),
            "UNSIGNED-PAYLOAD",
        ]
    )
    stamp = q["X-Amz-Date"][0]
    _, day, region, service, _ = q["X-Amz-Credential"][0].split("/")
    scope = f"{day}/{region}/{service}/aws4_request"
    to_sign = (
        f"AWS4-HMAC-SHA256\n{stamp}\n{scope}\n{hashlib.sha256(canonical.encode()).hexdigest()}"
    )
    key = b"AWS4" + boto3.Session().get_credentials().get_frozen_credentials().secret_key.encode()
    for part in (day, region, service, "aws4_request"):
        key = hmac.new(key, part.encode(), hashlib.sha256).digest()
    return hmac.compare_digest(hmac.new(key, to_sign.encode(), hashlib.sha256).hexdigest(), given)


def test_a_put_of_another_length_fails_the_signature(s3):
    url = run(
        s3.presign_put(
            "p/s/media/000001.webm",
            content_type="video/webm",
            content_length=1000,
            expires_in_sec=300,
        )
    )
    right = {"Content-Type": "video/webm", "Content-Length": "1000"}
    assert s3_accepts(url, right)  # positive control: the check above is S3's own algorithm
    assert not s3_accepts(url, {**right, "Content-Length": "1001"})
    assert not s3_accepts(url, {**right, "Content-Length": "5000000000"})
    assert not s3_accepts(url, {**right, "Content-Type": "text/html"})


def test_presigned_put_and_get_work_end_to_end(s3):
    # moto intercepts `requests`/botocore, not httpx, so exercise the URLs through requests.
    import requests

    put = run(
        s3.presign_put(
            "p/s/media/000001.webm",
            content_type="video/webm",
            content_length=len(b"chunk"),
            expires_in_sec=300,
        )
    )
    r = requests.put(put, data=b"chunk", headers={"Content-Type": "video/webm"})
    assert r.status_code == 200
    get = run(s3.presign_get("p/s/media/000001.webm", expires_in_sec=300))
    assert requests.get(get).content == b"chunk"


def test_presign_get_shape(s3):
    url = run(s3.presign_get("p/s/x.webm", expires_in_sec=120))
    q = parse_qs(urlparse(url).query)
    assert q["X-Amz-Expires"] == ["120"] and "X-Amz-Signature" in q


def test_endpoint_url_uses_path_style():
    st = S3Storage.managed(BUCKET, region=REGION, endpoint_url="http://localhost:9000")
    url = run(st.presign_put("k/1", content_type="video/webm", content_length=1, expires_in_sec=60))
    u = urlparse(url)
    assert u.netloc == "localhost:9000" and u.path == f"/{BUCKET}/k/1"


def test_test_connection_success_leaves_no_probe_behind(s3):
    assert run(s3.test_connection()) == (True, None)
    assert run(s3.list("_probe")) == []


def test_test_connection_failure_missing_bucket():
    with mock_aws():
        st = S3Storage.managed("does-not-exist", region=REGION)
        ok, err = run(st.test_connection())
    assert ok is False
    assert "NoSuchBucket" in err and "bucket does not exist" in err


def test_test_connection_failure_access_denied():
    class Denied:
        def put_object(self, **kw):
            raise ClientError({"Error": {"Code": "AccessDenied", "Message": "nope"}}, "PutObject")

    st = S3Storage(BUCKET, lambda: Denied())
    ok, err = run(st.test_connection())
    assert not ok and "AccessDenied" in err and "access denied" in err


# --- BYOB ------------------------------------------------------------------------------------

BYOB = ByobConfig(
    bucket=BUCKET,
    region=REGION,
    role_arn="arn:aws:iam::123456789012:role/ShowbugAccess",
    external_id="ext-secret-123",
    key_prefix="showbug",
)


def test_byob_repr_hides_external_id():
    assert "ext-secret-123" not in repr(BYOB)


def test_byob_assume_role_roundtrip():
    with mock_aws():
        boto3.client("s3", region_name=REGION).create_bucket(Bucket=BUCKET)
        st = S3Storage.byob(BYOB)
        assert run(st.test_connection()) == (True, None)
        run(st.put_object("p/s/1", b"x", "text/plain"))
        assert run(st.list("p")) == ["p/s/1"]
        keys = [
            o["Key"]
            for o in boto3.client("s3", region_name=REGION).list_objects_v2(Bucket=BUCKET)[
                "Contents"
            ]
        ]
        assert keys == ["showbug/p/s/1"]
        # presigned URLs are signed by the temporary credentials
        q = parse_qs(urlparse(run(st.presign_get("p/s/1", expires_in_sec=60))).query)
        assert "X-Amz-Security-Token" in q


class FakeSts:
    def __init__(self, ttl_sec: int):
        self.calls: list[dict] = []
        self.ttl = ttl_sec

    def assume_role(self, **kw):
        self.calls.append(kw)
        return {
            "Credentials": {
                "AccessKeyId": f"ASIA{len(self.calls)}",
                "SecretAccessKey": "s",
                "SessionToken": "t",
                "Expiration": datetime.now(UTC) + timedelta(seconds=self.ttl),
            }
        }


def test_byob_passes_external_id_and_caches_credentials():
    sts = FakeSts(ttl_sec=3600)
    st = S3Storage.byob(BYOB, sts_client_factory=lambda: sts)
    for _ in range(3):
        run(st.presign_get("k", expires_in_sec=60))
    assert len(sts.calls) == 1
    assert sts.calls[0]["ExternalId"] == "ext-secret-123"
    assert sts.calls[0]["RoleArn"] == BYOB.role_arn
    assert sts.calls[0]["RoleSessionName"].startswith("showbug-")


def test_byob_refreshes_credentials_near_expiry():
    sts = FakeSts(ttl_sec=300)  # inside the refresh margin, so every call re-assumes
    st = S3Storage.byob(BYOB, sts_client_factory=lambda: sts)
    run(st.presign_get("k", expires_in_sec=60))
    run(st.presign_get("k", expires_in_sec=60))
    assert len(sts.calls) == 2


def test_byob_assume_role_denied_surfaces_trust_policy_hint():
    class DenySts:
        def assume_role(self, **kw):
            raise ClientError(
                {"Error": {"Code": "AccessDenied", "Message": "not authorized"}}, "AssumeRole"
            )

    st = S3Storage.byob(BYOB, sts_client_factory=lambda: DenySts())
    ok, err = run(st.test_connection())
    assert not ok and "trust policy" in err and "ext-secret-123" not in err


# --- storage_for -----------------------------------------------------------------------------


def _local(tmp_path):
    return LocalStorage(tmp_path / "objects", "secret")


def test_storage_for_defaults_to_local(tmp_path):
    local = _local(tmp_path)
    assert storage_for(local, "proj_dev") is local


def test_storage_for_s3_managed_cached(tmp_path):
    local = _local(tmp_path)
    settings = Settings(storage_backend="s3", s3=S3Config(bucket=BUCKET, region=REGION))
    a = storage_for(local, "p1", settings=settings)
    assert isinstance(a, S3Storage) and a.bucket == BUCKET
    assert storage_for(local, "p2", settings=settings) is a


def test_storage_for_reads_env(tmp_path, monkeypatch):
    monkeypatch.setenv("STORAGE_BACKEND", "s3")
    monkeypatch.setenv("S3_BUCKET", BUCKET)
    monkeypatch.setenv("S3_REGION", REGION)
    st = storage_for(_local(tmp_path), "p1")
    assert isinstance(st, S3Storage) and st.bucket == BUCKET


def test_storage_for_s3_without_bucket_errors(tmp_path):
    with pytest.raises(StorageConfigError):
        storage_for(_local(tmp_path), "p", settings=Settings(storage_backend="s3"))
    with pytest.raises(StorageConfigError):
        storage_for(_local(tmp_path), "p", settings=Settings(storage_backend="gcs"))


def test_storage_for_byob_overrides_backend(tmp_path):
    st = storage_for(_local(tmp_path), "p", byob=BYOB, settings=Settings(storage_backend="local"))
    assert isinstance(st, S3Storage) and st.bucket == BUCKET
    assert storage_for(_local(tmp_path), "p", byob=BYOB) is st
