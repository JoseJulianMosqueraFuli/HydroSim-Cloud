# MWAA Serverless después de retirar Small

Esta es la segunda fase del [ensayo de Airflow](airflow.md). Conserva el lote de S3,
el job de Terraform y la evidencia de Small. El [generador](../workflows/serverless.py)
convierte una [plantilla](../workflows/hydrosim.yaml.tmpl) en un flujo manual
con una tarea `GlueJobOperator`, incluida entre los [operadores admitidos por AWS](https://docs.aws.amazon.com/mwaa/latest/mwaa-serverless-userguide/operators.html).

El operador inicia el job existente y espera su finalización. La verificación
que ejecutaba la tercera tarea del [DAG de Small](../dags/hydrosim_glue.py) pasa a
la CLI local, donde se comparan ambos informes con los bytes originales. Anota
también el tiempo de esa comprobación al comparar las dos rutas.

## Preparar y probar sin AWS

Desde la raíz, esta prueba de generación funciona con la biblioteca estándar.
Los valores de ejemplo solo sirven para inspeccionar el YAML.

```sh
python3 -m unittest discover -s tests -p test_serverless.py -v
python3 -m workflows.serverless --job-name hydrosim-cloud-telemetry-dev \
  --batch-id "$(python3 -c 'from hydrosim.analytics import synthetic, transform; print(transform(synthetic()).batch_id)')"
```

Para verificar que el YAML instancia el operador y usa el job existente, hay
una prueba opcional con un cliente Glue simulado. Usa un entorno virtual
independiente de Python 3.12 con las [versiones publicadas para el worker](https://docs.aws.amazon.com/mwaa/latest/mwaa-serverless-userguide/custom-code-operators.html).
Esta prueba verifica DAG Factory y el proveedor Amazon. La validación del
servicio, IAM y la ejecución en AWS requieren una cuenta autorizada.

```sh
python -m pip install apache-airflow==3.0.6 apache-airflow-providers-amazon==9.38.0 dag-factory==1.0.0
DO_NOT_TRACK=1 AWS_EC2_METADATA_DISABLED=true HYDROSIM_TEST_SERVERLESS=1 \
  python -m unittest discover -s tests -p test_serverless.py -v
```

El YAML declara `schedule: null`, cero reintentos de Airflow y un
[tiempo máximo de tarea](https://docs.aws.amazon.com/mwaa/latest/mwaa-serverless-userguide/supported-airflow-parameters.html)
de 1.200 segundos mediante [`datetime.timedelta` en DAG Factory](https://astronomer.github.io/dag-factory/latest/configuration/custom_py_object/).
Glue mantiene sus propios 15 minutos y un único trabajo simultáneo. La espera
activa forma parte de la duración de la tarea. La [tarifa de MWAA Serverless](https://aws.amazon.com/managed-workflows-for-apache-airflow/pricing/)
se calcula por segundo con un mínimo de 60 segundos por tarea. Glue, S3 y logs
se cobran aparte.

## Preparar los permisos

Usa la misma cuenta y región de Glue, credenciales temporales y AWS CLI v2 con
`mwaa-serverless`. El procedimiento presupone un grupo de logs con retención
definida y un rol de ejecución **distinto del rol retirado de Small**. Asigna
sus valores a `LOG_GROUP` y `SERVERLESS_ROLE_ARN`. El laboratorio utiliza la red
gestionada predeterminada del servicio y el cifrado predeterminado.

- El [rol de ejecución](https://docs.aws.amazon.com/mwaa/latest/mwaa-serverless-userguide/get-started-execution-role.html)
  debe confiar en `airflow-serverless.amazonaws.com` para `sts:AssumeRole`.
  Para la tarea concede `glue:GetJob`, `glue:StartJobRun`, `glue:GetJobRun`
  y `glue:BatchStopJobRun` sobre `arn:aws:glue:<región>:<cuenta>:job/<job>`.
  Limita `logs:CreateLogStream` y `logs:PutLogEvents` al grupo dedicado.
  Restringe las lecturas de definiciones a las versiones de YAML de este ensayo.
  La ejecución de Spark conserva su propio rol. Evita conceder al flujo
  `glue:CreateJob`, `glue:UpdateJob`, escritura de raw o acceso a parámetros secretos.
- El operador humano necesita cargar y leer la versión del YAML, leer el informe
  de S3, consultar entornos MWAA y ejecuciones de Glue, y [administrar el flujo](https://docs.aws.amazon.com/service-authorization/latest/reference/list_mwaa-serverless.html)
  con las acciones `airflow-serverless` indicadas abajo. Restringe `iam:PassRole`
  al rol de este flujo y `iam:PassedToService` a `airflow-serverless.amazonaws.com`.
  Revisa la [creación inicial del rol vinculado al servicio](https://docs.aws.amazon.com/mwaa/latest/mwaa-serverless-userguide/using-service-linked-roles.html).

## Comprobar la retirada y generar el intento

Antes de **crear y antes de iniciar** el flujo, vuelve al [punto de control
de la fase 1](airflow.md). Comprueba que Small ya desapareció de la cuenta y
región correctas, que conservas su informe validado y que el job está libre.
El primer comando debe omitir el nombre de Small y el segundo devolver una lista
vacía. Un fallo de autorización o una retirada en progreso bloquean el ensayo.

```sh
aws mwaa list-environments --region "$AWS_REGION" --query Environments --output json
aws glue get-job-runs --region "$AWS_REGION" --job-name "$JOB" --output json \
  --query "JobRuns[?JobRunState=='STARTING' || JobRunState=='RUNNING' || JobRunState=='WAITING' || JobRunState=='STOPPING'].[Id,JobRunState]"
python3 -m hydrosim.lab compare --input "$RAW" --report "$EVIDENCE/small.json" \
  --expected-run-id "$SMALL_REQUEST"
```

Utiliza las variables de la primera fase, incluida `EVIDENCE=data/lab/airflow/$SESSION`.
Conserva `REQUEST` como identificador de esta repetición. Genera una versión por
intento para que un informe anterior no satisfaga la comparación.

```sh
REQUEST=$(python3 -c 'from uuid import uuid4; print(uuid4().hex)')
YAML="$EVIDENCE/$REQUEST.yaml"
KEY="labs/serverless/$SESSION/$REQUEST.yaml"
python3 -m workflows.serverless --job-name "$JOB" --batch-id "$BATCH" \
  --request-id "$REQUEST" > "$YAML"
cat "$YAML"
```

## Crear e iniciar en AWS con autorización

Estos comandos cargan la definición y ejecutan servicios facturables. Verifica
el presupuesto antes de continuar y detente ante cualquier error. La [creación
del flujo](https://docs.aws.amazon.com/cli/latest/reference/mwaa-serverless/create-workflow.html)
toma una instantánea de la versión de S3. Usa el bucket versionado del laboratorio
y confirma que `VERSION` contenga una versión real antes de crear el flujo.

```sh
VERSION=$(aws s3api put-object --region "$AWS_REGION" --bucket "$BUCKET" \
  --expected-bucket-owner "$OWNER" --key "$KEY" --body "$YAML" \
  --if-none-match '*' --query VersionId --output text)
printf '%s\n' "$VERSION"
```

```sh
CREATE="$EVIDENCE/create-$REQUEST.json"
aws mwaa-serverless create-workflow --region "$AWS_REGION" \
  --name "hydrosim-$REQUEST" --role-arn "$SERVERLESS_ROLE_ARN" \
  --definition-s3-location "Bucket=$BUCKET,ObjectKey=$KEY,VersionId=$VERSION" \
  --logging-configuration "LogGroupName=$LOG_GROUP" --engine-version 1 \
  --client-token "create-$REQUEST" --output json > "$CREATE"
cat "$CREATE"
WF=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["WorkflowArn"])' "$CREATE")
WF_VERSION=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["WorkflowVersion"])' "$CREATE")
```

Comprueba `WorkflowStatus=READY`, revisa cualquier advertencia y verifica que no
haya programación. Repite el control de retirada e inactividad. [Inicia una
única ejecución](https://docs.aws.amazon.com/cli/latest/reference/mwaa-serverless/start-workflow-run.html)
de la versión inspeccionada. Conserva el mismo token si debes recuperar la
respuesta de la misma solicitud.

```sh
RUN=$(aws mwaa-serverless start-workflow-run --region "$AWS_REGION" \
  --workflow-arn "$WF" --workflow-version "$WF_VERSION" \
  --client-token "start-$REQUEST" --query RunId --output text)
printf '%s\n' "$RUN"
```

Repite solo la [consulta de estado](https://docs.aws.amazon.com/cli/latest/reference/mwaa-serverless/get-workflow-run.html)
hasta el estado terminal. Distingue el identificador del flujo `RUN`, el de Glue
y el identificador de correlación `REQUEST`.

```sh
aws mwaa-serverless get-workflow-run --region "$AWS_REGION" \
  --workflow-arn "$WF" --run-id "$RUN" --query RunDetail --output json
aws glue get-job-runs --region "$AWS_REGION" --job-name "$JOB" \
  --query "JobRuns[?Arguments.\"--request_id\"=='$REQUEST'].[Id,JobRunState,ExecutionTime]" \
  --output json
```

Exige `RunState=SUCCESS` y exactamente un job `SUCCEEDED` con ese identificador.
Continúa con la [descarga del informe y la aceptación de ambas fases](airflow.md)
en `$EVIDENCE/serverless.json` usando `--expected-run-id "$REQUEST"` y
`--previous-report "$EVIDENCE/small.json"`. El éxito de la tarea por sí solo
no confirma la paridad de datos.

## Interrupción y cierre

Ante `FAILED`, `TIMEOUT` o `STOPPED`, conserva la evidencia e investiga el job.
Si aún se está ejecutando el flujo y debes interrumpirlo, utiliza
[`stop-workflow-run`](https://docs.aws.amazon.com/cli/latest/reference/mwaa-serverless/stop-workflow-run.html)
con `--workflow-arn "$WF" --run-id "$RUN" --region "$AWS_REGION"`. El operador
intenta detener Glue al cancelar la tarea. Comprueba el estado real de Glue
antes de reintentar o cerrar. No solapes dos escritores.

Cuando termine el ensayo, conserva el YAML, la versión, los identificadores,
los tiempos y la evidencia de conciliación. Revisa la [retirada del flujo](https://docs.aws.amazon.com/cli/latest/reference/mwaa-serverless/delete-workflow.html)
sin ejecuciones activas y los recursos auxiliares que requieren limpieza con
autorización. Las versiones de objetos S3 y los logs siguen su propia retención.
Una nueva repetición independiente necesita otro `REQUEST` y una nueva carpeta
de evidencia para evitar sobrescribir el informe anterior.
