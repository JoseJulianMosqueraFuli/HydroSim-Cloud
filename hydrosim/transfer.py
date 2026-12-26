"""Explicit outbound transfer to the lab bucket. No credentials or SDK needed offline."""
from __future__ import annotations

import base64
import hashlib
import re


def upload(data: bytes, batch_id: str, bucket: str, owner: str, region: str) -> dict:
    digest = hashlib.sha256(data)
    if digest.hexdigest() != batch_id:
        raise ValueError("El archivo local cambió desde la ingesta.")
    if not re.fullmatch(r"[0-9]{12}", owner):
        raise ValueError("El propietario esperado debe tener 12 dígitos.")
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,61}[a-z0-9]", bucket):
        raise ValueError("Indica el nombre del bucket del laboratorio.")
    try:
        import boto3
        from botocore.config import Config
        from botocore.exceptions import BotoCoreError, ClientError
    except ImportError:
        raise RuntimeError("Instala el extra aws para enviar el lote a S3.") from None

    key = f"analytics/raw/{batch_id}/events.jsonl"
    target = {"Bucket": bucket, "Key": key, "ExpectedBucketOwner": owner}
    checksum = base64.b64encode(digest.digest()).decode("ascii")
    try:
        s3 = boto3.client(
            "s3", region_name=region,
            config=Config(signature_version="s3v4", connect_timeout=5, read_timeout=30,
                          retries={"mode": "standard", "total_max_attempts": 3}),
        )
        created = True
        try:
            s3.put_object(**target, Body=data, ChecksumSHA256=checksum,
                          ContentType="application/x-ndjson", IfNoneMatch="*")
        except ClientError as exc:
            if exc.response["ResponseMetadata"]["HTTPStatusCode"] != 412:
                raise
            created = False
        head = s3.head_object(**target, ChecksumMode="ENABLED")
    except (BotoCoreError, ClientError) as exc:
        raise RuntimeError(
            f"S3 falló ({type(exc).__name__}). Revisa sesión, región y permisos. "
            "Conserva el lote y repite el envío."
        ) from None
    if head.get("ChecksumSHA256") != checksum or head.get("ContentLength") != len(data):
        raise RuntimeError("El objeto remoto no coincide con el lote local. Detén el proceso.")
    return {"batch_id": batch_id, "key": key, "created": created, "verified": True}
