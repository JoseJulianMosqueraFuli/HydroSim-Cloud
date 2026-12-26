"""One content-addressed telemetry batch, run on Glue or EMR Serverless."""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import re

from hydrosim.telemetry import parse_event


def _parse(indexed):
    record, index = indexed
    try:
        return index + 1, parse_event(record.value), None
    except ValueError as exc:
        return index + 1, None, str(exc)


def transform(spark, source: str, root: str, batch_id: str) -> dict:
    """Write Parquet, then reconcile counts and hash the materialized daily rows."""
    from pyspark.sql import Window, functions as F

    records = spark.read.text(source).rdd.zipWithIndex().map(_parse)
    parsed = spark.createDataFrame(records, """
        line LONG,
        event STRUCT<schema_version:INT, event_id:STRING, station_id:STRING,
                     reach:STRING, observed_at:STRING, flow_rate_cms:DOUBLE>,
        reason STRING
    """)
    # Compare complete structs before deduplicating. A collision rejects every
    # copy of that ID, even identical copies. Invalid rows keep their own reason.
    window = Window.partitionBy("event.event_id")
    conflict = F.min("event").over(window) != F.max("event").over(window)
    tagged = parsed.withColumn(
        "reason", F.when(conflict, "conflicting_event_id").otherwise(F.col("reason"))
    ).persist()
    silver = (
        tagged.where("reason IS NULL").select("event.*").dropDuplicates(["event_id"])
        .persist()
    )
    rejected = tagged.where("reason IS NOT NULL").select("line", "reason")
    flow = F.col("flow_rate_cms")
    gold = (
        silver.withColumn("day", F.substring("observed_at", 1, 10))
        .groupBy("station_id", "reach", "day")
        .agg(
            F.count("*").alias("samples"),
            F.min(flow).alias("min_flow_cms"),
            # Extra scale avoids rounding the average twice near .0005.
            F.round(F.avg(flow.cast("decimal(25,15)")), 3).cast("double").alias("mean_flow_cms"),
            F.max(flow).alias("max_flow_cms"),
        )
    )
    try:
        total, invalid = tagged.agg(F.count("*"), F.count("reason")).first()
        for layer, rows in (("quarantine", rejected), ("silver", silver), ("gold", gold)):
            rows.write.mode("overwrite").parquet(f"{root}/{layer}/{batch_id}")
        accepted = silver.count()
    finally:
        silver.unpersist()
        tagged.unpersist()

    actual = spark.read.parquet(f"{root}/gold/{batch_id}")
    digest = hashlib.sha256()
    groups = samples = 0
    for row in actual.orderBy("station_id", "reach", "day").toLocalIterator():
        encoded = json.dumps(row.asDict(), sort_keys=True, separators=(",", ":"), allow_nan=False)
        digest.update((encoded + "\n").encode())
        groups += 1
        samples += row.samples
    if samples != accepted:
        raise RuntimeError("Gold sample count differs from silver.")
    return {
        "batch_id": batch_id,
        "gold_sha256": digest.hexdigest(),
        "gold_rows": groups,
        "silver_rows": accepted,
        "rejected_rows": invalid,
        "duplicate_rows": total - accepted - invalid,
        "input_rows": total,
    }


def publish(spark, s3, bucket: str, batch_id: str, run_id: str) -> None:
    if not re.fullmatch("[0-9a-f]{64}", batch_id):
        raise ValueError("Expected a SHA-256 batch ID.")
    if not re.fullmatch("[a-z0-9][a-z0-9-]{1,61}[a-z0-9]", bucket):
        raise ValueError("Expected the dev bucket name.")
    source = f"analytics/raw/{batch_id}/events.jsonl"
    report_key = f"analytics/reports/{batch_id}.json"
    head = s3.head_object(Bucket=bucket, Key=source, ChecksumMode="ENABLED")
    expected = base64.b64encode(bytes.fromhex(batch_id)).decode()
    if head.get("ChecksumSHA256") != expected:
        raise ValueError("Raw object is missing its SHA-256 checksum or has changed.")

    # Single writer per batch. Never leave a previous success marker visible
    # while replacing that batch's Parquet files.
    s3.delete_object(Bucket=bucket, Key=report_key)
    report = transform(spark, f"s3://{bucket}/{source}", f"s3://{bucket}/analytics", batch_id)
    if s3.head_object(Bucket=bucket, Key=source).get("VersionId") != head.get("VersionId"):
        raise RuntimeError("Source version changed during processing.")
    s3.put_object(
        Bucket=bucket, Key=report_key, ContentType="application/json",
        Body=json.dumps(dict(report, run_id=run_id), sort_keys=True).encode(),
    )


def main() -> None:
    import boto3
    from pyspark.sql import SparkSession

    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("--batch_id", required=True)
    parser.add_argument("--bucket", required=True)
    parser.add_argument("--request_id")
    parser.add_argument("--JOB_RUN_ID")
    args, _ = parser.parse_known_args()  # Glue supplies additional runtime arguments.
    spark = SparkSession.builder.appName("hydrosim-telemetry").getOrCreate()
    try:
        run_id = args.request_id or args.JOB_RUN_ID or spark.sparkContext.applicationId
        publish(spark, boto3.client("s3"), args.bucket, args.batch_id, run_id)
    finally:
        spark.stop()


if __name__ == "__main__":
    main()
