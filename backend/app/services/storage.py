"""S3-compatible object storage. Keys are always server-generated (users/<uid>/...); never a user filename."""
from __future__ import annotations

import uuid

import boto3
from botocore.client import Config
from botocore.exceptions import ClientError

from app.core.config import get_settings

_s3 = None


def s3():
    global _s3
    if _s3 is None:
        s = get_settings()
        _s3 = boto3.client("s3", endpoint_url=s.s3_url, region_name=s.s3_region,
                           aws_access_key_id=s.s3_access_key.get_secret_value(),
                           aws_secret_access_key=s.s3_secret_key.get_secret_value(),
                           config=Config(signature_version="s3v4", s3={"addressing_style": "path"},
                                         connect_timeout=3, read_timeout=30, retries={"max_attempts": 2}))
    return _s3


def bucket() -> str:
    return get_settings().s3_bucket


def ensure_bucket() -> None:
    try:
        s3().head_bucket(Bucket=bucket())
    except ClientError:
        s3().create_bucket(Bucket=bucket())


def new_key(user_id: uuid.UUID, kind: str, ext: str) -> str:
    return f"users/{user_id}/{kind}/{uuid.uuid4()}{ext}"


def presign_put(key: str, content_type: str) -> str:
    return s3().generate_presigned_url("put_object", Params={"Bucket": bucket(), "Key": key,
                                                             "ContentType": content_type},
                                       ExpiresIn=get_settings().presign_ttl_s)


def presign_get(key: str, download_name: str | None = None) -> str:
    params = {"Bucket": bucket(), "Key": key}
    if download_name:
        params["ResponseContentDisposition"] = f'attachment; filename="{download_name}"'
    return s3().generate_presigned_url("get_object", Params=params, ExpiresIn=get_settings().presign_ttl_s)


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
