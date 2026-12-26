"""Grounded reports for synthetic telemetry. Only explicit model requests use AWS."""
from __future__ import annotations

import json
import re
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

TASKS = ("summary", "quality", "change")
_PURPOSE = {
    "summary": "Revisa la cobertura y el rango de caudales del lote. La media pondera por muestras.",
    "quality": "Revisa los duplicados y los rechazos, incluidos los conflictos y caudales inválidos.",
    "change": "Compara los dos últimos días observados dando igual peso a cada serie común.",
}
_FOCUS = {"summary": "mean_flow_cms", "quality": "rejected", "change": "change_cms"}
_SYSTEM = (
    "Revisas telemetría sintética en español. Explica un hallazgo y plantea dos preguntas "
    "distintas para comprobar la calidad de los datos, usando solo las métricas recibidas. "
    "Evita causas supuestas, pronósticos, alertas, instrucciones y decisiones de ingeniería. "
    'Devuelve solo JSON con esta forma {"explanation":"...","checklist":["¿...?","¿...?"]}. '
    "En cada frase cita al menos una clave recibida entre llaves, como {received} "
    "registros. La aplicación insertará cifras y unidades. No escribas números ni "
    "unidades. Usa solo letras, espacios, punto, coma y signos de pregunta fuera de "
    "las referencias. Máximo 240 caracteres por frase."
)
# Preserve token boundaries so two valid references cannot synthesize a new number.
_REFERENCE = re.compile(r"(?<![^ ¿])\{([a-z_]+)\}(?=[ ,.?]|$)")


def _count(value: int) -> int:
    if type(value) is not int or not 0 <= value < 2**63:
        raise ValueError("Invalid observation count.")
    return value


def _rounded(value: Decimal) -> float:
    return float(value.quantize(Decimal("0.001"), rounding=ROUND_HALF_UP))


def _report(gold: list[dict], quality: dict, task: str) -> tuple[dict, str, bool]:
    # Never forward the original objects, even if a future schema adds free text.
    facts = {k: _count(quality[k]) for k in ("received", "accepted", "duplicates", "rejected")}
    if facts["received"] != facts["accepted"] + facts["duplicates"] + facts["rejected"]:
        raise ValueError("Quality counts do not reconcile.")
    if task == "quality":
        reasons = quality.get("reasons", {})
        conflicts = _count(reasons.get("conflicting_event_id", 0))
        invalid = _count(reasons.get("invalid_flow", 0))
        if conflicts + invalid > facts["rejected"]:
            raise ValueError("Rejection counts do not reconcile.")
        facts.update(conflicting_id_rows=conflicts, invalid_flow_rows=invalid)
        entries = "un registro" if facts["received"] == 1 else f"{facts['received']} registros"
        text = (
            f"El lote contiene {entries}. El proceso aceptó {facts['accepted']}, "
            f"descartó {facts['duplicates']} por duplicidad y rechazó {facts['rejected']}."
        )
        if conflicts:
            text += f" Hay {conflicts} filas con identificadores en conflicto."
        if invalid:
            text += f" El control de caudal invalidó {invalid}."
        if facts["rejected"]:
            text += " Revisa los motivos de rechazo en la cuarentena antes de repetir la carga."
        if facts["duplicates"]:
            text += " Comprueba si el origen reenvió eventos."
        return facts, text, bool(facts["received"])

    days = {}
    weighted = Decimal(0)
    samples = 0
    minimum, maximum = 1_000_000, 0
    for row in gold:
        n = _count(row["samples"])
        low, mean, high = (row[f"{key}_flow_cms"] for key in ("min", "mean", "max"))
        if not all(type(x) in (int, float) for x in (low, mean, high)):
            raise ValueError("Expected numeric flow rates.")
        if not n or not 0 <= low <= mean <= high <= 1_000_000:
            raise ValueError("Invalid daily aggregate.")
        series = days.setdefault(date.fromisoformat(row["day"]), {})
        key = (row["station_id"], row["reach"])
        if key in series:
            raise ValueError("Duplicate daily aggregate.")
        series[key] = Decimal(str(mean))
        samples += n
        minimum, maximum = min(minimum, low), max(maximum, high)
        weighted += series[key] * n
    if samples != facts["accepted"]:
        raise ValueError("Sample count does not match accepted records.")
    facts["observed_days"] = len(days)
    if task == "summary":
        if not samples:
            return facts, "El lote carece de muestras válidas.", False
        average = _rounded(weighted / samples)
        period = "un día" if len(days) == 1 else f"{len(days)} días"
        count = "una muestra válida" if samples == 1 else f"{samples} muestras válidas"
        facts.update(min_flow_cms=minimum, mean_flow_cms=average, max_flow_cms=maximum)
        return facts, (
            f"El lote contiene {count} en {period} UTC. "
            f"El caudal abarca de {minimum} a {maximum} m³/s, "
            f"con una media ponderada aproximada de {average} m³/s."
        ), True

    if len(days) < 2:
        return facts, "Se necesitan al menos dos días con datos para comparar.", False
    previous, latest = sorted(days)[-2:]
    common = days[previous].keys() & days[latest].keys()
    facts.update(common_series=len(common), interval_days=(latest - previous).days)
    if not common:
        return facts, "Los dos últimos días carecen de series comunes.", False
    # Weight each matched station/reach equally on both days, regardless of sample count.
    before, after = (
        _rounded(sum(days[day][k] for k in common) / len(common))
        for day in (previous, latest)
    )
    delta = round(after - before, 3)
    facts.update(previous_mean_cms=before, latest_mean_cms=after, change_cms=delta)
    scope = "la serie común" if len(common) == 1 else f"las {len(common)} series comunes"
    return facts, (
        f"Entre {previous} y {latest} UTC, la media de {scope} "
        f"pasó de {before} a {after} m³/s. La diferencia fue de {delta:+} m³/s."
    ), True


def _converse(model_id: str, region: str, task: str, facts: dict) -> dict:
    try:
        import boto3
        from botocore.config import Config
        from botocore.exceptions import BotoCoreError, ClientError
    except ImportError:
        raise RuntimeError("Para usar Bedrock instala el extra aws.") from None

    prompt = (
        f"{_PURPOSE[task]} Incluye {{{_FOCUS[task]}}} en la explicación.\n"
        + json.dumps(facts, sort_keys=True, allow_nan=False)
    )
    try:
        runtime = boto3.client(
            "bedrock-runtime", region_name=region,
            config=Config(connect_timeout=5, read_timeout=30,
                          retries={"mode": "adaptive", "total_max_attempts": 2}),
        )
        return runtime.converse(
            modelId=model_id,
            system=[{"text": _SYSTEM}],
            messages=[{"role": "user", "content": [{"text": prompt}]}],
            inferenceConfig={"maxTokens": 384},
        )
    except (BotoCoreError, ClientError) as error:
        raise RuntimeError(
            f"Bedrock falló ({type(error).__name__}). Revisa la sesión, región y modelo."
        ) from None


def _review(response: dict, facts: dict, task: str) -> dict:
    """Validate format and metric references. Semantic review still needs a human."""
    evidence = {}

    def render(sentence: str, *, question: bool = False) -> str:
        references = _REFERENCE.findall(sentence)
        body = _REFERENCE.sub("", sentence)
        if question:
            if not (body.startswith("¿") and body.endswith("?")):
                raise ValueError
            body = body[1:-1]
        if not references or len(sentence) > 240 or not re.fullmatch(
            r"[a-zA-ZáéíóúüñÁÉÍÓÚÜÑ ,.]{8,}", body
        ):
            raise ValueError
        for key in references:
            value = evidence[key] = facts[key]
            unit = " m³/s" if key.endswith("_cms") else ""
            sentence = sentence.replace("{" + key + "}", f"{value}{unit}")
        return sentence

    try:
        if response["stopReason"] != "end_turn":
            raise ValueError
        block, = response["output"]["message"]["content"]
        if set(block) != {"text"} or len(block["text"]) > 2048:
            raise ValueError
        result = json.loads(block["text"])
        checks = result["checklist"]
        if set(result) != {"explanation", "checklist"} or not isinstance(checks, list):
            raise ValueError
        if len(checks) != 2 or checks[0] == checks[1]:
            raise ValueError
        explanation = render(result["explanation"])
        if _FOCUS[task] not in evidence:
            raise ValueError
        return {
            "explanation": explanation,
            "checklist": [render(check, question=True) for check in checks],
            "evidence": evidence,
            "usage": {key: _count(response["usage"][key]) for key in ("inputTokens", "outputTokens")},
            "latency_ms": _count(response["metrics"]["latencyMs"]),
        }
    except (KeyError, TypeError, ValueError, RecursionError):
        raise ValueError("Respuesta de Bedrock incompleta o sin evidencia válida.") from None


def generate_insight(
    gold: list[dict], quality: dict, *, task: str = "summary",
    model_id: str | None = None, region: str = "us-east-1",
) -> dict:
    if task not in TASKS:
        raise ValueError("Unknown insight task.")
    if model_id is not None and not model_id.strip():
        raise ValueError("A nonempty model ID is required for Bedrock.")
    facts, text, sufficient = _report(gold, quality, task)
    report = {
        "provider": "local", "task": task, "facts": facts,
        "is_engineering_result": False,
        "text": f"{text} Datos sintéticos sin validez para ingeniería.",
    }
    if not sufficient:
        report["skipped_reason"] = "insufficient_data"
    elif model_id is not None:
        response = _converse(model_id, region, task, facts)
        review = _review(response, facts, task)
        report.update(provider="bedrock", model_id=model_id, region=region,
                      prompt_version=1, **review)
        report["text"] += (
            f"\nBorrador de IA para revisión humana. {review['explanation']}\n"
            + "\n".join(review["checklist"])
        )
    return report
