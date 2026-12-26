"""Run a synthetic migration locally, optionally transfer it or reconcile Spark."""
from __future__ import annotations

import argparse
import json
import re
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from uuid import uuid4

from hydrosim.analytics import Batch, jsonl, read_input, synthetic, transform
from hydrosim.engine import run_engine
from hydrosim.forecast import evaluate
from hydrosim.insights import TASKS, generate_insight
from hydrosim.service import normalize_scenario
from hydrosim.transfer import upload


def _write_json(path: Path, value: dict) -> None:
    path.write_text(json.dumps(value, indent=2, sort_keys=True, allow_nan=False) + "\n",
                    encoding="utf-8")


def _archive(root: Path, batch_id: str, data: bytes) -> Path:
    directory = root / "raw" / batch_id
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "events.jsonl"
    # Concurrent writers for this key necessarily have the same digest.
    if path.exists():
        if read_input(path) != data:
            raise ValueError("El lote archivado cambió. Revisa el origen antes de repetir.")
    else:
        with TemporaryDirectory(dir=directory) as tmp:
            staged = Path(tmp) / path.name
            staged.write_bytes(data)
            staged.replace(path)
    return path


def _scenario(batch: Batch) -> dict:
    # For ties the first station/reach in the canonical sort order wins.
    latest = max(batch.gold, key=lambda row: row["day"])
    return normalize_scenario({
        "name": f"demo-{batch.batch_id[:12]}-{latest['day']}",
        "engine": "demo",
        "parameters": {
            "batch_id": batch.batch_id,
            "station_id": latest["station_id"],
            "reach": latest["reach"],
            "day": latest["day"],
            "flow_rate_cms": latest["mean_flow_cms"],
        },
    })


def _dashboard(batch: Batch, insight: dict, experiment: dict) -> str:
    # Keep the interactive report small. Full results are in gold.jsonl and ml.json.
    payload = {
        "batch": batch.batch_id,
        "quality": batch.quality,
        "gold": batch.gold[:1000],
        "rows": len(batch.gold),
        "insight": insight["text"],
        "provider": insight["provider"],
        "models": experiment["series"][:1000],
    }
    template = Path(__file__).with_name("report.html").read_text(encoding="utf-8")
    return template.replace("__LAB_DATA__", json.dumps(payload, allow_nan=False).replace("<", r"\u003c"))


def run(data: bytes, root: Path, *, task: str = "summary", model_id: str | None = None,
        region: str = "us-east-1") -> dict:
    started = perf_counter()
    batch = transform(data)
    elapsed_ms = round((perf_counter() - started) * 1000, 3)
    raw = _archive(root, batch.batch_id, data)
    report = batch.report()
    experiment = evaluate(batch.gold)
    run_id = uuid4().hex
    runs = root / "runs"
    runs.mkdir(parents=True, exist_ok=True)
    output = runs / run_id
    with TemporaryDirectory(dir=runs) as tmp:
        staged = Path(tmp) / "artifacts"
        staged.mkdir()
        for layer in ("silver", "gold", "quarantine"):
            (staged / f"{layer}.jsonl").write_bytes(jsonl(getattr(batch, layer)))
        _write_json(staged / "quality.json", batch.quality)
        _write_json(staged / "ml.json", experiment)
        _write_json(staged / "report.json", {
            **report, "run_id": run_id, "transform_ms": elapsed_ms,
            "bytes": len(data), "created_at": datetime.now(UTC).isoformat(),
        })
        if batch.gold:
            scenario = _scenario(batch)
            _write_json(staged / "scenario.json", scenario)
            _write_json(staged / "result.json", run_engine(scenario["engine"], scenario["parameters"]))
        insight = generate_insight(batch.gold, batch.quality, task=task,
                                   model_id=model_id, region=region)
        _write_json(staged / "insights.json", insight)
        (staged / "index.html").write_text(_dashboard(batch, insight, experiment), encoding="utf-8")
        staged.rename(output)
    return {
        **report, "raw": str(raw), "output": str(output),
        "dashboard": str(output / "index.html"), "transform_ms": elapsed_ms,
        "provider": insight["provider"], "summary": insight["text"],
    }


def compare(data: bytes, report: dict) -> dict:
    expected = transform(data).report()
    if not isinstance(report, dict):
        raise ValueError("Se esperaba un objeto JSON con el informe de Spark.")
    differences = [
        key for key, value in expected.items()
        if type(report.get(key)) is not type(value) or report[key] != value
    ]
    if differences:
        raise ValueError("El informe difiere en " + ", ".join(differences))
    return {**expected, "matched": True}


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    commands = parser.add_subparsers(dest="command", required=True)
    lab = commands.add_parser("run", help="Procesar una muestra o un JSONL local", allow_abbrev=False)
    source = lab.add_mutually_exclusive_group()
    source.add_argument("--input", type=Path)
    source.add_argument("--days", type=int, default=14)
    lab.add_argument("--task", choices=TASKS, default="summary")
    lab.add_argument("--model-id", help="Invocar Amazon Bedrock con coste por uso")
    push = commands.add_parser("upload", help="Enviar explícitamente un lote a S3", allow_abbrev=False)
    push.add_argument("--batch-id", required=True)
    push.add_argument("--bucket", required=True)
    push.add_argument("--expected-owner", required=True)
    for cmd in (lab, push):
        cmd.add_argument("--root", default=Path("data/lab"), type=Path)
        cmd.add_argument("--region", default="us-east-1")
    check = commands.add_parser("compare", help="Comparar JSONL de origen e informe de Spark")
    check.add_argument("--input", type=Path, required=True)
    check.add_argument("--report", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "run":
            data = read_input(args.input) if args.input else synthetic(args.days)
            result = run(data, args.root, task=args.task, model_id=args.model_id, region=args.region)
        elif args.command == "upload":
            if not re.fullmatch("[0-9a-f]{64}", args.batch_id):
                raise ValueError("Identificador de lote inválido.")
            data = read_input(args.root / "raw" / args.batch_id / "events.jsonl")
            result = upload(data, args.batch_id, args.bucket, args.expected_owner, args.region)
        else:
            result = compare(read_input(args.input), json.loads(read_input(args.report)))
    except (ValueError, OSError, RuntimeError, RecursionError) as error:
        parser.error(str(error))
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
