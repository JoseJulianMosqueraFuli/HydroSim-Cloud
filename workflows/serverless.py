"""Render one manual MWAA Serverless workflow. No AWS access or YAML library needed."""
from __future__ import annotations

import argparse
import re
from pathlib import Path
from string import Template
from uuid import uuid4


def render(job_name: str, batch_id: str, request_id: str | None = None) -> str:
    if request_id is None:
        request_id = uuid4().hex
    if not re.fullmatch(r"[a-zA-Z0-9-]{1,128}", job_name):
        raise ValueError("Usa el nombre del job Glue de dev.")
    if not re.fullmatch(r"[0-9a-f]{64}", batch_id):
        raise ValueError("Se espera el SHA-256 del lote en hexadecimal minúsculo.")
    if not re.fullmatch(r"[0-9a-f]{32}", request_id):
        raise ValueError("El intento requiere un UUID hexadecimal sin guiones.")
    template = Path(__file__).with_name("hydrosim.yaml.tmpl").read_text(encoding="utf-8")
    return Template(template).substitute(job=job_name, batch=batch_id, request=request_id)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--job-name", required=True)
    parser.add_argument("--batch-id", required=True)
    parser.add_argument("--request-id", help="UUID hexadecimal. Si se omite se genera uno nuevo.")
    args = parser.parse_args()
    try:
        print(render(args.job_name, args.batch_id, args.request_id), end="")
    except ValueError as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
