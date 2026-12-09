"""Private multipart storage. Docs: docs/decisions/0002-workflow-and-delivery.md."""

import os
from functools import cache
from typing import TypedDict

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

PART_SIZE = 5 * 1024 * 1024
URL_TTL = 300
PREFIX = "tendr-media/"
ORIGINAL_TYPE = "application/octet-stream"
LEGACY_TYPE = "video/mp4"
ORIGINAL_EXTENSION = "tendr-original-extension"


class StoragePart(TypedDict):
    PartNumber: int
    ETag: str
    Size: int


def missing(error: ClientError) -> bool:
    return error.response["Error"]["Code"] in {"404", "NotFound", "NoSuchKey", "NoSuchUpload"}


@cache
def client(public: bool = False):
    return boto3.client(
        "s3",
        endpoint_url=os.environ["S3_PUBLIC_ENDPOINT" if public else "S3_ENDPOINT"],
        aws_access_key_id=os.environ["S3_ACCESS_KEY"],
        aws_secret_access_key=os.environ["S3_SECRET_KEY"],
        region_name="us-east-1",
        config=Config(
            signature_version="s3v4",
            s3={"addressing_style": "path"},
            connect_timeout=3,
            read_timeout=15,
            retries={"total_max_attempts": 2},
        ),
    )


def path(office: str, provider: str, upload_id: str) -> dict[str, str]:
    """Keep the M1 key for originals; the suffix is not a format assertion."""
    return {
        "Bucket": os.environ["S3_BUCKET"],
        "Key": f"{PREFIX}{office}/{provider}/{upload_id}.mp4",
    }


def derivative(original: dict[str, str], extension: str) -> dict[str, str]:
    return {**original, "Key": f"{original['Key'].rsplit('.', 1)[0]}/playback{extension}"}


def create(location: dict[str, str], extension: str) -> str:
    """Persist the server-selected suffix independently of the original's MIME label."""
    return client().create_multipart_upload(
        **location, ContentType=ORIGINAL_TYPE, Metadata={ORIGINAL_EXTENSION: extension}
    )["UploadId"]


def original_extension(info: dict) -> str | None:
    return info.get("Metadata", {}).get(ORIGINAL_EXTENSION)


def parts(location: dict[str, str], multipart_id: str) -> list[StoragePart]:
    pages = client().get_paginator("list_parts").paginate(**location, UploadId=multipart_id)
    return [
        {"PartNumber": part["PartNumber"], "ETag": part["ETag"], "Size": part["Size"]}
        for page in pages
        for part in page.get("Parts", [])
    ]


def complete(location: dict[str, str], multipart_id: str, manifest: list[StoragePart]) -> None:
    client().complete_multipart_upload(
        **location,
        UploadId=multipart_id,
        MultipartUpload={
            "Parts": [{"PartNumber": item["PartNumber"], "ETag": item["ETag"]} for item in manifest]
        },
    )


def head(location: dict[str, str]):
    try:
        return client().head_object(**location)
    except ClientError as error:
        if not missing(error):
            raise
        return None


def abort(location: dict[str, str], multipart_id: str) -> None:
    try:
        client().abort_multipart_upload(**location, UploadId=multipart_id)
    except ClientError as error:
        if not missing(error):
            raise


def sign_part(location: dict[str, str], multipart_id: str, number: int, length: int) -> str:
    return client(public=True).generate_presigned_url(
        "upload_part",
        Params={
            **location,
            "UploadId": multipart_id,
            "PartNumber": number,
            "ContentLength": length,
        },
        ExpiresIn=URL_TTL,
    )


def sign_playback(location: dict[str, str]) -> str:
    return client(public=True).generate_presigned_url(
        "get_object",
        Params=location,
        ExpiresIn=URL_TTL,
    )
