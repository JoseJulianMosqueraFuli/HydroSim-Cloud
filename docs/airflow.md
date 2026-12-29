# Ensayo secuencial de Airflow

**Decisión propuesta.** Usa MWAA Small para entender un entorno aprovisionado, observar el DAG Python y probar un fallo controlado. Guarda los resultados y retira el entorno. Repite la misma transformación con MWAA Serverless. Para una carga intermitente compatible con los operadores de Serverless, esta segunda opción evita mantener un entorno entre jornadas. Kafka es una práctica independiente.

```text
Datos comunes        S3 raw → mismo contrato v1 → mismo job de Glue
Fase 1               MWAA Small → DAG Python → Glue → verificación → informe A
Cierre               Guardar evidencia → retirar Small → comprobar recursos residuales
Fase 2               MWAA Serverless → flujo YAML → Glue → informe B
Aceptación           A y B contra el mismo origen → revisar duración, fallos y costo
```

Son dos formas de ejecutar la orquestación. El cambio requiere adaptar el DAG. [AWS compara los dos modelos](https://docs.aws.amazon.com/mwaa/latest/mwaa-serverless-userguide/what-is-mwaa-serverless.html) y documenta [la conversión a YAML](https://docs.aws.amazon.com/mwaa/latest/mwaa-serverless-userguide/workflows-migrate.html).

| Decisión | Primera fase · MWAA Small | Segunda fase · MWAA Serverless |
| --- | --- | --- |
| Artefacto | [DAG Python](../dags/hydrosim_glue.py) con tareas, sensor y verificación | [Generador de YAML](../workflows/serverless.py) con operador de Glue |
| Aislamiento | Rol del entorno compartido por sus DAG. Usar uno dedicado a la práctica. | Rol por flujo. Delimitar su acceso al job aprobado. |
| Validación | El DAG comprueba el intento, los conteos y la huella esperada de gold | El ejercicio comprueba el informe fuera del flujo con la CLI. Incluir ese trabajo al evaluar operación y tiempo total. |
| Costo que interesa medir | Tiempo facturable de entorno, incluso ocioso, más capacidad adicional y almacenamiento | Segundos de tareas, mínimo por tarea, esperas activas y repeticiones. Considerar la categoría de operador. |
| Cuándo preferirla | Entorno compartido ya utilizado, DAG dinámicos o requisitos de entorno difíciles de adaptar | Uso intermitente, flujo expresable en YAML y operadores compatibles. Si una sola llamada manual resuelve el requisito, probar Glue directo como control. |

## Ensayo local sin aprovisionar AWS

Genera dos informes independientes en una shell POSIX. La prueba solo comprueba la lógica de aceptación. El código Python de referencia procesa ambas entradas. En PowerShell puedes ejecutar `python -m hydrosim.lab run` dos veces y utilizar las rutas de `raw` y `output` de cada salida.

```sh
A=$(python3 -m hydrosim.lab run | python3 -c 'import json,sys; print(json.load(sys.stdin)["output"])')
B=$(python3 -m hydrosim.lab run | python3 -c 'import json,sys; print(json.load(sys.stdin)["output"])')
BATCH=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["batch_id"])' "$A/report.json")
RAW="data/lab/raw/$BATCH/events.jsonl"
python3 -m hydrosim.lab compare --input "$RAW" \
  --previous-report "$A/report.json" --report "$B/report.json"
python3 -m unittest discover -s tests -p test_lab.py -k mwaa_migration -v
```

Espera `matched: true` y dos identificadores diferentes. La prueba también rechaza el mismo informe dos veces, un intento inesperado, datos alterados y una salida vacía. No demuestra que el entorno se haya retirado ni acredita el origen AWS de los informes.

## Ensayo en una cuenta autorizada

**Preparación.** Verifica identidad, región, saldo de la jornada, dependencias de red y costos. En [Glue directo](spark.md) prepara el job y sube el lote. Para ensayar los orquestadores, omite el disparo manual de Glue. Guarda `BATCH`, `RAW`, la huella `gold_sha256`, `BUCKET`, `OWNER`, `JOB` y `AWS_REGION`. Mantén la misma versión del job durante ambas fases y un único escritor. Crea una carpeta distinta para cada ejercicio.

```sh
SESSION=$(python3 -c 'import uuid; print(uuid.uuid4().hex)')
EVIDENCE="data/lab/airflow/$SESSION"
mkdir -p "$EVIDENCE"
```

**1. Ventana corta de Small.** Reserva, por ejemplo, cuatro horas dentro de la jornada. Anota hora de cierre y responsable. Revisa [los requisitos de Small y su Terraform aislado](mwaa-small.md). Comprueba la ruta privada de administración antes de iniciar el reloj. Lanza el DAG una vez. Comprueba que el DAG ha validado la salida. Obtén el `request_id` del retorno de la tarea `start_glue` o del argumento `--request_id` del job asociado. Guárdalo en `SMALL_REQUEST`. Confirma que el valor proviene de la ejecución actual. Es distinto del JobRunId de AWS Glue.

```sh
aws s3api get-object --bucket "$BUCKET" --expected-bucket-owner "$OWNER" \
  --region "$AWS_REGION" --key "analytics/reports/$BATCH.json" "$EVIDENCE/small.json"
python3 -m hydrosim.lab compare --input "$RAW" \
  --expected-run-id "$SMALL_REQUEST" --report "$EVIDENCE/small.json"
```

**2. Retirada y punto de control.** Guarda evidencia antes de la siguiente escritura. Conserva tiempos, versión del código, identificadores del DAG y Glue y copia del informe. Bloquea nuevos disparos, comprueba que Airflow y Glue estén sin ejecuciones activas y sigue la retirada de la raíz aislada. Verifica en la región y cuenta correctas que el entorno se ha eliminado. Una petición de [DeleteEnvironment](https://docs.aws.amazon.com/mwaa/latest/API/API_DeleteEnvironment.html) aceptada inicia la eliminación. Revisa además red, logs, permisos y objetos que puedan quedar. No elimines el bucket común, el job ni las rutas compartidas. Ante un fallo de retirada, resuélvelo antes de la fase 2. Si el acceso a las consultas está denegado, no interpretes la ausencia de un resultado como una baja confirmada. El participante controla el horario, sin apagado automático.

**3. Repetición bajo demanda.** Sigue [la guía de MWAA Serverless](mwaa-serverless.md). Genera un identificador nuevo `REQUEST` y configura ejecución manual. Revisa el YAML y el rol de ejecución. Confirma el éxito del flujo y del job antes de recoger el segundo informe. Si repites la prueba, cambia el identificador y conserva las dos evidencias por separado.

```sh
aws s3api get-object --bucket "$BUCKET" --expected-bucket-owner "$OWNER" \
  --region "$AWS_REGION" --key "analytics/reports/$BATCH.json" "$EVIDENCE/serverless.json"
python3 -m hydrosim.lab compare --input "$RAW" --expected-run-id "$REQUEST" \
  --previous-report "$EVIDENCE/small.json" --report "$EVIDENCE/serverless.json"
```

**4. Aceptación y recuperación.** Exige el mismo `batch_id`, las mismas cantidades y la misma huella de gold, con dos intentos independientes. Revisa tiempo hasta dato disponible, observabilidad, equivalencia de controles y gasto real. Si falta el segundo informe o falla la comparación, no promociones esos datos. Mantén como referencia el lote y el informe aprobados, corrige el flujo y repite sin otro escritor. Un informe conserva metadatos y huellas, no una copia completa de los Parquet. Si necesitas restaurar los archivos, guarda antes una instantánea o regenera desde el origen. La vuelta a Small exigiría crear otro entorno.

## Ejemplo de costo para una sola repetición por fase

Con [tarifas públicas ilustrativas de MWAA](https://aws.amazon.com/managed-workflows-for-apache-airflow/pricing/) y [Glue](https://aws.amazon.com/glue/pricing/), las cuatro horas de Small cuestan 1,96 USD de entorno y una tarea gestionada de 900 segundos cuesta 0,02 USD de orquestación. Cada fase suma un job de 2 DPU durante 15 minutos por 0,22 USD. El subtotal del ejercicio es **2,42 USD**. Para el modelo por tarea, se cuentan por separado los segundos de cada tarea gestionada con un mínimo de 60 segundos. Los tiempos son supuestos, no mediciones en AWS. Si los registros indican otros tiempos o clases de tarea, recalcula con los valores observados.

Red, capacidad extra, gestión de metadatos, almacenamiento, transferencia, logs, intentos fallidos e impuestos se presupuestan aparte. Un NAT o unos endpoints que sigan levantados entre las sesiones pueden dominar el costo. Contrasta con facturación y registra lo que quedó activo en la [bitácora](laboratorio.md).
