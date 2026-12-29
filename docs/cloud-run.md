# Ejecutar y conciliar un lote en AWS

[La CLI](../hydrosim/cloud_run.py) admite dos rutas sobre infraestructura ya
existente. El modo predeterminado calcula la referencia local y muestra el plan
sin conectarse a AWS ni escribir archivos. **Añadir `--execute` inicia una
ejecución facturable**. La CLI no crea, elimina ni detiene recursos.

## Probar sin credenciales

Desde la raíz, ejecuta el ejemplo sintético en una terminal POSIX. La cuenta y el
bucket siguientes son ficticios.

```sh
RAW=$(python3 -m hydrosim.lab run --days 14 | python3 -c 'import json,sys; print(json.load(sys.stdin)["raw"])')
python3 -m hydrosim.cloud_run glue --input "$RAW" --job-name hydrosim-cloud-telemetry-dev \
  --bucket ejemplo-hydrosim --expected-owner 111122223333 --output data/lab/prueba-glue.json
python3 -m unittest discover -s tests -p test_cloud_run.py -v
```

Espera `dry_run: true` y 28 filas en `expected.gold_rows`. Las pruebas simulan
el SDK, incluida una retirada incompleta de Small y un informe obsoleto.

## Elegir una ejecución autorizada

Instala el extra `aws` con boto3 actualizado. Prepara [el job de dev y el envío
a S3](spark.md#glue-directo-en-dev) hasta obtener `verified: true`. Usa sus
valores reales para `RAW`, `JOB`, `BUCKET`, `OWNER` y `AWS_REGION`. La CLI comprueba
cuenta, propietario, checksum, destino, límites del job y ausencia de trabajo
pendiente al ejecutar. Revisa primero la salida sin `--execute`.

**Glue directo** sirve de control independiente. Define `EVIDENCE` como una
carpeta nueva. Esta ruta genera un identificador de intento al ejecutar.

```sh
python3 -m hydrosim.cloud_run glue --input "$RAW" --region "$AWS_REGION" \
  --job-name "$JOB" --bucket "$BUCKET" --expected-owner "$OWNER" \
  --output "$EVIDENCE/glue.json"
```

**MWAA Serverless** sustituye el inicio manual y la descarga de la fase 2.
Completa la [retirada de Small](airflow.md) y la [creación del flujo
manual](mwaa-serverless.md) hasta obtener `WF` y `WF_VERSION`, sin arrancarlo.
Reutiliza `REQUEST` del YAML y `EVIDENCE` de la fase 1. Define `SMALL_NAME` con
el nombre exacto del entorno retirado. El flujo debe ser nuevo, con la versión
de S3 fijada y el YAML generado para ese job e intento.

```sh
python3 -m hydrosim.cloud_run serverless --input "$RAW" --region "$AWS_REGION" \
  --job-name "$JOB" --bucket "$BUCKET" --expected-owner "$OWNER" \
  --workflow-arn "$WF" --workflow-version "$WF_VERSION" --request-id "$REQUEST" \
  --small-name "$SMALL_NAME" --previous-report "$EVIDENCE/small.json" \
  --output "$EVIDENCE/serverless.json"
```

El operador necesita consultar identidad, leer el lote, el informe y la versión
del YAML en S3, consultar el job y su historial, y lanzar solo la ruta elegida.
Serverless requiere además listar los entornos MWAA y los [permisos de
consulta e inicio de flujos](https://docs.aws.amazon.com/service-authorization/latest/reference/list_mwaa-serverless.html).
El rol del flujo necesita los permisos de Glue descritos en la guía de Serverless.

## Interpretar el resultado

Con `--execute`, solo se escribe el informe al obtener `matched: true`. Serverless
exige además dos intentos distintos en `matched_runs` y exactamente un job
exitoso para `REQUEST`. El control previo de concurrencia no sustituye mantener
un único escritor durante todo el ensayo.

La espera de sondeo es de 1.500 segundos por defecto. Ajusta `--timeout` entre
1 y 1.800 segundos. Las solicitudes del SDK tienen sus propios límites.
Si se pierde la respuesta o vence la espera, el trabajo remoto puede seguir
activo. Consulta `<salida>.attempt.jsonl` y el historial antes de repetir.
La CLI desactiva reintentos automáticos del SDK y rechaza rutas con evidencia
previa. Recupera el resultado con [la verificación manual](airflow.md) si ya
terminó. Conserva los archivos originales.
