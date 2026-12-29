# Un lote, dos formas de ejecutar Spark y un DAG opcional

[El job de PySpark](../jobs/telemetry.py) transforma un lote de telemetría v1.
AWS Glue administra los workers. Amazon EMR Serverless permite experimentar con su
configuración de Spark. [El DAG de Airflow](../dags/hydrosim_glue.py) añade
orquestación y conciliación a Glue. Elige **una ruta por vez para un mismo lote**.

| Ruta | Conviene cuando | Qué medir |
| --- | --- | --- |
| Python local | Se está afinando el contrato con lotes pequeños | Duración de la transformación, descartes y resultado de referencia |
| Glue directo | Se quiere ejecutar Spark por lotes bajo demanda | Arranque, duración total y DPU por tiempo facturado |
| MWAA con Glue | El equipo ya opera Airflow y debe coordinar dependencias, incidencias o reprocesos | Tiempo total del DAG menos duración del job, fallos detectados y costo del entorno |
| EMR Serverless | El rendimiento depende de la memoria, el paralelismo o las dependencias del runtime | Tiempo de arranque, CPU, memoria y almacenamiento por ejecución |

Para los 14 días sintéticos empezaría localmente. El primer experimento en AWS
sería Glue directo. El arranque y la operación de servicios adicionales pueden
dominar el costo para una muestra tan pequeña. Compara costos por **lote conciliado**
incluyendo ejecuciones fallidas, logs, almacenamiento versionado y cualquier
capacidad ociosa. Repite con el mismo archivo, registra corridas frías y calientes
por separado y guarda cada informe antes del siguiente ensayo.

## Pruebas sin cuenta de AWS

Desde la raíz, con Python 3.11 o superior, ejecuta las pruebas de publicación simulada
y genera el lote de referencia.

```sh
python3 -m unittest discover -s tests -p test_spark.py -v
python3 -m hydrosim.lab run --days 14
```

Hay dos integraciones opcionales. Usa entornos virtuales separados y conserva la
raíz como directorio de trabajo. La primera utiliza Java 17 y Python 3.11. Lee y
escribe Parquet temporal, incluye un empate de redondeo y prueba un lote sin
eventos válidos. La segunda importa el DAG con Python 3.12 y ejecuta sus funciones
con clientes simulados.

```sh
# Entorno Spark
python -m pip install pyspark==3.5.6
HYDROSIM_TEST_SPARK=1 SPARK_LOCAL_IP=127.0.0.1 PYSPARK_PYTHON="$(command -v python)" \
  python -m unittest discover -s tests -p test_spark.py -v

# Entorno Airflow, separado de Spark y de la API
python -m pip install apache-airflow==3.2.1 boto3 \
  --constraint https://raw.githubusercontent.com/apache/airflow/constraints-3.2.1/constraints-3.12.txt
HYDROSIM_TEST_AIRFLOW=1 python -m unittest discover -s tests -p test_spark_airflow.py -v
```

## Flujo y publicación

El identificador del lote es el SHA-256 de los bytes originales. El job valida el
checksum almacenado en S3 y usa el mismo [analizador v1](../hydrosim/telemetry.py)
que Python local. Las rutas siguientes parten de `s3://<bucket>/analytics/`.

| Ruta | Contenido |
| --- | --- |
| `raw/<batch_id>/events.jsonl` | Único archivo de entrada del lote |
| `quarantine/<batch_id>/` | Parquet con número de línea y motivo de rechazo |
| `silver/<batch_id>/` | Parquet con una lectura por ID válido. Todas las copias con ID en conflicto pasan a cuarentena |
| `gold/<batch_id>/` | Parquet por estación, tramo y día UTC, con muestras, mínimo, media y máximo en m³/s |
| `reports/<batch_id>.json` | Identificadores de lote y ejecución, conteos y SHA-256 del contenido lógico de gold |

El job retira el informe anterior antes de sobrescribir las salidas. Relee gold,
comprueba la suma de muestras y calcula su huella sobre JSONL canónico ordenado
por estación, tramo y día. Comprueba que la versión de entrada siga igual antes de
publicar el nuevo informe. Las capas pueden quedar a medias si falla la escritura.
Solo consume los resultados del intento correcto tras confirmar el éxito del job y
la conciliación. Si faltó el informe, revisa el error y repite el lote completo.

Este protocolo presupone un escritor a la vez y consumidores en espera. El límite
de Glue controla únicamente su propio job. No hay transacción entre prefijos,
deduplicación entre lotes ni instantáneas históricas de tablas. Para lectores
concurrentes, evalúa salidas inmutables por ejecución y publicación condicional
de un puntero a la versión validada. Para volúmenes mayores, mide el costo de
ordenar y transferir gold al driver antes de conservar la conciliación completa.

## Glue directo en dev

[Terraform](../infra/environments/dev/analytics.tf) deja
`enable_analytics_glue = false`. Si se habilita crea el script y el contrato
empaquetado en el bucket existente, un rol dedicado, dos grupos de logs con
retención de siete días y un job manual limitado a dos workers G.1X, un trabajo
concurrente, 15 minutos y cero reintentos automáticos. Consulta las
[versiones de Glue](https://docs.aws.amazon.com/glue/latest/dg/release-notes.html)
para el runtime 5.1, los [argumentos de Glue](https://docs.aws.amazon.com/glue/latest/dg/aws-glue-programming-etl-glue-arguments.html)
para la distribución del ZIP y [CloudWatch Logs](https://docs.aws.amazon.com/glue/latest/dg/monitor-continuous-logging.html)
para el diagnóstico.

Tras inicializar el entorno según la [guía de infraestructura](../infra/README.md),
revisa `terraform -chdir=infra/environments/dev plan -var=enable_analytics_glue=true`
con la configuración aprobada. Mantén la variable en la configuración local si se
despliega. Desactivarla más adelante retira el job, los logs administrados y los
artefactos de código del estado actual. Los datos generados y versiones previas del
bucket pueden seguir generando costos.

Los comandos siguientes **envían datos e inician un trabajo facturable**. Úsalos
solo con la cuenta de laboratorio, la región y el gasto autorizados, una sesión
temporal válida y el entorno ya desplegado. Define `AWS_REGION` según dev,
`OWNER` con el ID verificado de la cuenta propietaria y `BATCH` con el
`batch_id` del comando local. Instala el extra `aws` en el entorno de HydroSim.

```sh
BUCKET=$(terraform -chdir=infra/environments/dev output -raw artifacts_bucket_name)
JOB=$(terraform -chdir=infra/environments/dev output -raw analytics_glue_job_name)
python3 -m hydrosim.lab upload --bucket "$BUCKET" --batch-id "$BATCH" \
  --expected-owner "$OWNER" --region "$AWS_REGION"
```

Continúa solo si el envío indicó `verified: true`. Para ensayar MWAA, usa el
DAG de la sección siguiente en lugar de lanzar además este job directamente.

```sh
RUN=$(aws glue start-job-run --job-name "$JOB" --arguments="--batch_id=$BATCH" \
  --query JobRunId --output text)
aws glue get-job-run --job-name "$JOB" --run-id "$RUN" \
  --query 'JobRun.[JobRunState,StartedOn,CompletedOn,ExecutionTime,ErrorMessage]'
```

Repite **solo la consulta** hasta obtener `SUCCEEDED` o un error terminal. Tras
el éxito, descarga y compara el informe antes de iniciar otra ejecución.

```sh
aws s3api get-object --bucket "$BUCKET" --expected-bucket-owner "$OWNER" \
  --key "analytics/reports/$BATCH.json" "data/lab/spark-$BATCH.json"
python3 -m hydrosim.lab compare --input "data/lab/raw/$BATCH/events.jsonl" \
  --report "data/lab/spark-$BATCH.json"
```

Se espera `matched: true`. El lote de 14 días contiene 676 líneas, 672 lecturas
aceptadas, 1 duplicado, 3 rechazos y 28 agregados diarios. Una divergencia en
la huella con conteos correctos exige revisar los valores, el redondeo y el orden.

## Airflow en Amazon MWAA

Esta es la primera fase del [ensayo de migración de Airflow](airflow.md). El repositorio incluye el DAG para un [entorno MWAA con Airflow 3.2.1](https://docs.aws.amazon.com/mwaa/latest/userguide/airflow-versions.html)
existente o el [entorno Small opcional](mwaa-small.md). El entorno debe estar en la región de Glue y tener acceso a los
endpoints de S3 y Glue. Agrega a su rol los permisos `glue:GetJob`,
`glue:StartJobRun` y `glue:GetJobRun` para ese único job, y `s3:GetObject`
solo en el prefijo de informes para esta integración. Limita quién puede editar
el DAG y lanzar Glue. Publica el archivo Python en la carpeta de DAG del entorno.

Dispara `hydrosim_glue` manualmente con cuatro parámetros. Copia
`batch_id` y `gold_sha256` de la ejecución local, `bucket` y `job_name` de
los outputs de Terraform. El DAG verifica el destino, inicia Glue una vez y usa
un [sensor de Airflow](https://airflow.apache.org/docs/apache-airflow/3.2.1/tutorial/taskflow.html)
que libera el worker entre consultas. Exige un informe del intento actual,
gold no vacío, la huella esperada y conteos conciliados. Si se pierde la respuesta
de inicio o expira el sensor, consulta primero las ejecuciones activas de Glue.
El vencimiento del sensor por sí solo no detiene un trabajo externo.

## Variante EMR Serverless

Con una aplicación existente, configura un runtime compatible con PySpark 3.5,
Python 3.11 y boto3 en el driver. El rol de ejecución de EMR necesita acceso a
los mismos prefijos del job de Glue y a los logs que configures. Usa una
identidad de ejecución independiente, fija topes de capacidad y limita la duración.
Los [parámetros de Spark](https://docs.aws.amazon.com/emr/latest/EMR-Serverless-UserGuide/jobs-spark.html)
y la [distribución de dependencias Python](https://docs.aws.amazon.com/emr/latest/EMR-Serverless-UserGuide/using-python-libraries.html)
permiten reutilizar los artefactos sin el SDK de Glue. Este es el objeto
`jobDriver` de ejemplo para `StartJobRun`, sustituyendo ambos marcadores.

```json
{
  "sparkSubmit": {
    "entryPoint": "s3://<bucket>/analytics/jobs/telemetry.py",
    "entryPointArguments": ["--bucket", "<bucket>", "--batch_id", "<batch_id>"],
    "sparkSubmitParameters": "--conf spark.submit.pyFiles=s3://<bucket>/analytics/jobs/contract.zip"
  }
}
```

Al terminar, vuelve a descargar el informe y ejecuta la misma conciliación.
El Terraform de dev deja fuera la aplicación EMR, el entorno MWAA, el catálogo y
las tablas de consulta. La [práctica de ingeniería de datos](casos/datos.md)
explica cuándo merece la pena incorporarlos.
