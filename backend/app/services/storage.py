"""S3-compatible object storage. Keys are always server-generated (users/<uid>/...); never a user filename."""
from __future__ import annotations

import uuid

import boto3
from botocore.client import Config
from botocore.exceptions import ClientError

from app.core.config import get_settings

_s3 = None
_signer = None


def _client(endpoint: str):
    s = get_settings()
    return boto3.client("s3", endpoint_url=endpoint, region_name=s.s3_region,
                        aws_access_key_id=s.s3_access_key.get_secret_value(),
                        aws_secret_access_key=s.s3_secret_key.get_secret_value(),
                        config=Config(signature_version="s3v4", s3={"addressing_style": "path"},
                                      connect_timeout=3, read_timeout=30, retries={"max_attempts": 2}))


def s3():
    """Client for the servers' own storage calls (internal endpoint, e.g. http://objectstore:8333 in compose)."""
    global _s3
    if _s3 is None:
        _s3 = _client(get_settings().s3_url)
    return _s3


def signer():
    """Client that only signs URLs for browsers: a presigned URL is bound to its host, so it must be signed for the
    public storage address (S3_PUBLIC_ENDPOINT, e.g. https://storage.example.com). Defaults to the internal one."""
    global _signer
    if _signer is None:
        s = get_settings()
        _signer = _client(s.s3_public_endpoint) if s.s3_public_endpoint else s3()
    return _signer


def bucket() -> str:
    return get_settings().s3_bucket


def ensure_bucket() -> None:
    """Create the bucket if needed and allow direct browser uploads from the app's origins (CORS)."""
    try:
        s3().head_bucket(Bucket=bucket())
    except ClientError:
        s3().create_bucket(Bucket=bucket())
    s3().put_bucket_cors(Bucket=bucket(), CORSConfiguration={"CORSRules": [{
        "AllowedOrigins": get_settings().cors_origins, "AllowedMethods": ["PUT", "GET", "HEAD"],
        "AllowedHeaders": ["*"], "ExposeHeaders": ["ETag"], "MaxAgeSeconds": 3600}]})


PART_SIZE = 8 * 1024 * 1024


def create_multipart(key: str, content_type: str) -> str:
    return s3().create_multipart_upload(Bucket=bucket(), Key=key, ContentType=content_type)["UploadId"]


def presign_part(key: str, upload_id: str, n: int) -> str:
    return signer().generate_presigned_url("upload_part", Params={"Bucket": bucket(), "Key": key,
                                                                  "UploadId": upload_id, "PartNumber": n},
                                           ExpiresIn=get_settings().presign_ttl_s)


def list_parts(key: str, upload_id: str) -> list[dict]:
    out, marker = [], 0
    while True:
        r = s3().list_parts(Bucket=bucket(), Key=key, UploadId=upload_id, PartNumberMarker=marker)
        out += [{"n": p["PartNumber"], "etag": p["ETag"], "size": p["Size"]} for p in r.get("Parts", [])]
        if not r.get("IsTruncated"):
            return out
        marker = r["NextPartNumberMarker"]


def complete_multipart(key: str, upload_id: str, parts: list[dict]) -> None:
    s3().complete_multipart_upload(Bucket=bucket(), Key=key, UploadId=upload_id, MultipartUpload={
        "Parts": [{"PartNumber": p["n"], "ETag": p["etag"]} for p in sorted(parts, key=lambda p: p["n"])]})


def abort_multipart(key: str, upload_id: str) -> None:
    try:
        s3().abort_multipart_upload(Bucket=bucket(), Key=key, UploadId=upload_id)
    except ClientError:
        pass


def new_key(user_id: uuid.UUID, kind: str, ext: str) -> str:
    return f"users/{user_id}/{kind}/{uuid.uuid4()}{ext}"


def presign_put(key: str, content_type: str) -> str:
    return signer().generate_presigned_url("put_object", Params={"Bucket": bucket(), "Key": key,
                                                             "ContentType": content_type},
                                       ExpiresIn=get_settings().presign_ttl_s)


def presign_get(key: str, download_name: str | None = None, internal: bool = False) -> str:
    """internal=True: a URL for the servers themselves (e.g. ffprobe of an upload), signed for the internal host."""
    params = {"Bucket": bucket(), "Key": key}
    if download_name:
        params["ResponseContentDisposition"] = f'attachment; filename="{download_name}"'
    return (s3() if internal else signer()).generate_presigned_url("get_object", Params=params,
                                                                   ExpiresIn=get_settings().presign_ttl_s)


def head(key: str) -> dict | None:
    try:
        return s3().head_object(Bucket=bucket(), Key=key)
    except ClientError:
        return None


def read_head(key: str, n: int) -> bytes:
    try:
        return s3().get_object(Bucket=bucket(), Key=key, Range=f"bytes=0-{n - 1}")["Body"].read()
    except ClientError:
        return b""


def delete(key: str) -> None:
    s3().delete_object(Bucket=bucket(), Key=key)


def delete_prefix(prefix: str) -> int:
    n = 0
    for page in s3().get_paginator("list_objects_v2").paginate(Bucket=bucket(), Prefix=prefix):
        objs = [{"Key": o["Key"]} for o in page.get("Contents", [])]
        if objs:
            s3().delete_objects(Bucket=bucket(), Delete={"Objects": objs})
            n += len(objs)
    return n
