"""Append-only synthetic PostgreSQL source and resumable local JSONL extraction."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from hydrosim.analytics import MAX_ROWS, read_input, synthetic


@contextmanager
def _session(connection):
    # Serialize writers and exporters. A sequence alone cannot order concurrent commits.
    with connection.transaction(), connection.cursor() as cursor:
        cursor.execute("SET LOCAL lock_timeout = '10s'")
        cursor.execute("SELECT pg_advisory_xact_lock(82496511)")
        yield cursor


def _slots(days: int):
    # The quality fixtures stay at the end of a full snapshot, even after new days arrive.
    fixture = MAX_ROWS
    for index, line in enumerate(synthetic(days).splitlines(keepends=True)):
        if json.loads(line)["event_id"] == f"e-{index:06}":
            yield index, line
        else:
            fixture += 1
            yield fixture, line


def seed(connection, days: int) -> dict:
    candidates = dict(_slots(days))
    with _session(connection) as cursor:
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS hydrosim_telemetry (
                seq integer PRIMARY KEY CHECK (seq > 0),
                slot integer UNIQUE NOT NULL,
                origin uuid NOT NULL,
                payload bytea NOT NULL
            )
        """)
        cursor.execute("SELECT seq, slot, origin, payload FROM hydrosim_telemetry ORDER BY seq")
        rows = cursor.fetchall()
        origin = rows[0][2] if rows else uuid4()
        for expected, (seq, slot, stream_id, payload) in enumerate(rows, 1):
            if seq != expected or stream_id != origin or candidates.pop(slot, None) != payload:
                raise ValueError("El origen cambió o el horizonte solicitado es menor que el actual.")
        if candidates:
            with cursor.copy("COPY hydrosim_telemetry (seq, slot, origin, payload) FROM STDIN") as copy:
                for seq, (slot, line) in enumerate(candidates.items(), len(rows) + 1):
                    copy.write_row((seq, slot, origin, line))
        return {"origin": str(origin), "inserted": len(candidates), "total": len(rows) + len(candidates)}


def _publish(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=path.parent) as directory:
        staged = Path(directory) / path.name
        with staged.open("wb") as target:
            target.write(data)
            target.flush()
            os.fsync(target.fileno())
        staged.replace(path)


def _checkpoint(folder: Path) -> int:
    # A committed chunk is its own checkpoint. There is no second cursor to advance.
    last = 0
    for path in sorted(folder.glob("*.jsonl")):
        match = re.fullmatch(r"(\d{8})-(\d{8})-([a-f0-9]{64})\.jsonl", path.name)
        if not match or int(match[1]) != last + 1:
            raise ValueError(f"Secuencia incompleta en {folder}. Recupera el archivo o usa otra carpeta.")
        data = read_input(path)
        if (hashlib.sha256(data).hexdigest() != match[3]
                or not data.endswith(b"\n") or data.count(b"\n") != int(match[2]) - last):
            raise ValueError(f"Fragmento alterado en {path}.")
        last = int(match[2])
    return last


def export(connection, root: Path, *, full: bool = False, chunk_size: int = 250) -> dict:
    if not 1 <= chunk_size <= MAX_ROWS:
        raise ValueError(f"El tamaño de bloque debe estar entre 1 y {MAX_ROWS}.")
    with _session(connection) as cursor:
        cursor.execute("SELECT origin, count(*), max(seq) FROM hydrosim_telemetry GROUP BY origin")
        streams = cursor.fetchall()
        if len(streams) != 1 or streams[0][1] != streams[0][2]:
            raise ValueError("Se requiere un único origen con una secuencia continua.")
        origin, total, _ = streams[0]
        if full:
            cursor.execute("SELECT payload FROM hydrosim_telemetry ORDER BY slot")
            data = b"".join(row[0] for row in cursor)
            output = root / "events.jsonl"
            _publish(output, data)
            return {"output": str(output), "rows": total, "batch_id": hashlib.sha256(data).hexdigest()}

        folder = root / "chunks" / str(origin)
        last = _checkpoint(folder)
        if last > total:
            raise ValueError("El origen quedó detrás del último bloque local.")
        start = last
        outputs = []
        while last < total:
            cursor.execute(
                "SELECT seq, payload FROM hydrosim_telemetry WHERE seq > %s ORDER BY seq LIMIT %s",
                (last, chunk_size),
            )
            rows = cursor.fetchall()
            if not rows or rows[-1][0] != last + len(rows):
                raise ValueError("La secuencia del origen cambió durante la extracción.")
            data = b"".join(row[1] for row in rows)
            digest = hashlib.sha256(data).hexdigest()
            path = folder / f"{last + 1:08}-{rows[-1][0]:08}-{digest}.jsonl"
            _publish(path, data)
            outputs.append(str(path))
            last = rows[-1][0]
        return {"folder": str(folder), "rows": last - start, "last_seq": last, "outputs": outputs}


def connect():
    import psycopg

    password = os.environ.get("HYDROSIM_PG_PASSWORD")
    if not password:
        raise ValueError("Define HYDROSIM_PG_PASSWORD para la base local.")
    return psycopg.connect(
        host="127.0.0.1", hostaddr="127.0.0.1", port=55432, dbname="hydrosim_onprem",
        user="hydrosim", password=password, connect_timeout=5,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    populate = actions.add_parser("seed")
    populate.add_argument("--days", type=int, default=14)
    extract = actions.add_parser("export")
    extract.add_argument("--root", type=Path, default=Path("data/lab/onprem"))
    mode = extract.add_mutually_exclusive_group()
    mode.add_argument("--full", action="store_true")
    mode.add_argument("--chunk-size", type=int, default=250)
    args = parser.parse_args()
    try:
        import psycopg
    except ImportError:
        parser.error("Instala el cliente con python3 -m pip install '.[onprem]'.")
    try:
        with connect() as connection:
            if args.action == "seed":
                result = seed(connection, args.days)
            else:
                result = export(connection, args.root, full=args.full, chunk_size=args.chunk_size)
    except (ValueError, OSError) as error:
        parser.error(str(error))
    except psycopg.errors.UndefinedTable:
        parser.error("Inicializa el origen con python3 -m hydrosim.onprem seed.")
    except psycopg.Error as error:
        parser.error(f"PostgreSQL local ({type(error).__name__}). Revisa Compose y la conexión.")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
