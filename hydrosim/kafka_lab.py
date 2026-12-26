"""Replay a finite JSONL batch on the local, single-broker Kafka lab."""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from uuid import uuid4

from hydrosim.analytics import MAX_BYTES, MAX_ROWS, read_input

BROKER = "127.0.0.1:9092"
TOPIC = "hydrosim.telemetry.v1"
LAB = Path("data/lab/kafka")
MAX_MESSAGE_BYTES = 512 * 1024
TIMEOUT_SECONDS = 60


def _write(path: Path, data: bytes | bytearray) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=path.parent) as directory:
        staged = Path(directory) / path.name
        staged.write_bytes(data)
        staged.replace(path)


def _remaining(deadline: float) -> float:
    remaining = deadline - monotonic()
    if remaining <= 0:
        raise TimeoutError("Se agotó el tiempo de espera de Kafka.")
    return remaining


def publish(kafka, source: Path, receipt: Path) -> dict:
    if source.resolve() == receipt.resolve():
        raise ValueError("El recibo debe ser distinto del archivo de entrada.")
    raw = read_input(source)
    count = raw.count(b"\n") + (not raw.endswith(b"\n"))
    if not 1 <= count <= MAX_ROWS:
        raise ValueError("Se requiere un lote de 1 a 50 000 líneas.")
    lines = list(io.BytesIO(raw))
    if any(len(line) > MAX_MESSAGE_BYTES for line in lines):
        raise ValueError("Cada mensaje de Kafka admite hasta 512 KiB en el laboratorio.")

    # Independent deliveries of the same batch must remain distinguishable.
    run_id = uuid4().hex
    key = run_id.encode("ascii")
    producer = kafka.KafkaProducer(
        bootstrap_servers=BROKER, bootstrap_timeout_ms=10_000,
        acks="all", enable_idempotence=True, max_block_ms=10_000,
    )
    deadline = monotonic() + TIMEOUT_SECONDS
    offsets = []
    try:
        for start in range(0, count, 500):
            _remaining(deadline)
            pending = [
                producer.send(TOPIC, key=key, value=line, partition=0)
                for line in lines[start:start + 500]
            ]
            for future in pending:
                offsets.append(future.get(timeout=_remaining(deadline)).offset)
    finally:
        producer.close(timeout=2)

    result = {
        "batch_id": hashlib.sha256(raw).hexdigest(),
        "run_id": run_id,
        "records": count,
        "first_offset": offsets[0],
        "last_offset": offsets[-1],
    }
    _write(receipt, json.dumps(result).encode("utf-8"))
    return result


def _read_receipt(path: Path) -> dict:
    receipt = json.loads(path.read_text(encoding="utf-8"))
    if not (
        isinstance(receipt, dict)
        and isinstance(receipt.get("batch_id"), str)
        and re.fullmatch("[a-f0-9]{64}", receipt["batch_id"])
        and isinstance(receipt.get("run_id"), str)
        and re.fullmatch("[a-f0-9]{32}", receipt["run_id"])
        and all(type(receipt.get(k)) is int for k in ("records", "first_offset", "last_offset"))
        and 0 <= receipt["first_offset"] <= receipt["last_offset"] < 2**63
        and 1 <= receipt["records"] <= MAX_ROWS
        and receipt["records"] <= receipt["last_offset"] - receipt["first_offset"] + 1
    ):
        raise ValueError("Recibo de Kafka inválido.")
    return receipt


def consume(kafka, receipt: Path, output: Path) -> dict:
    if receipt.resolve() == output.resolve():
        raise ValueError("El recibo debe ser distinto del archivo de salida.")
    expected = _read_receipt(receipt)
    key = expected["run_id"].encode("ascii")
    partition = kafka.TopicPartition(TOPIC, 0)
    consumer = kafka.KafkaConsumer(
        bootstrap_servers=BROKER, bootstrap_timeout_ms=10_000,
        enable_auto_commit=False, group_id=None, auto_offset_reset="none",
    )
    raw = bytearray()
    records = 0
    deadline = monotonic() + TIMEOUT_SECONDS
    try:
        consumer.assign([partition])
        consumer.seek(partition, expected["first_offset"])
        while records < expected["records"]:
            timeout_ms = min(500, int(_remaining(deadline) * 1000))
            for message in consumer.poll(timeout_ms=timeout_ms).get(partition, []):
                if message.offset > expected["last_offset"]:
                    raise ValueError("El intervalo de Kafka está incompleto.")
                if message.key != key:
                    continue
                if (
                    not message.value
                    or len(message.value) > MAX_MESSAGE_BYTES
                    or len(raw) + len(message.value) > MAX_BYTES
                ):
                    raise ValueError("Tamaño de mensaje o de lote inválido.")
                raw.extend(message.value)
                records += 1
                if records == expected["records"]:
                    if message.offset != expected["last_offset"]:
                        raise ValueError("El último offset no coincide con el recibo.")
                    break
    finally:
        consumer.close(autocommit=False)
    if hashlib.sha256(raw).hexdigest() != expected["batch_id"]:
        raise ValueError("El SHA-256 del lote no coincide con el recibo.")
    _write(output, raw)
    return expected


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    sender = actions.add_parser("publish")
    sender.add_argument("--input", type=Path, required=True)
    reader = actions.add_parser("consume")
    reader.add_argument("--output", type=Path, default=LAB / "events.jsonl")
    for command in (sender, reader):
        command.add_argument("--receipt", type=Path, default=LAB / "receipt.json")
    args = parser.parse_args()
    try:
        import kafka
        from kafka.errors import KafkaError
    except ImportError:
        parser.error("Instala el cliente con python -m pip install '.[kafka]'.")
    try:
        if args.action == "publish":
            result = publish(kafka, args.input, args.receipt)
        else:
            result = consume(kafka, args.receipt, args.output)
    except (ValueError, OSError, KafkaError) as error:
        parser.error(str(error))
    print(json.dumps(result))


if __name__ == "__main__":
    main()
