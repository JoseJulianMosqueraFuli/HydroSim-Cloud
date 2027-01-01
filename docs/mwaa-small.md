# Fase 1 · MWAA Small durante una ventana corta

El propósito es medir un DAG de tres tareas sobre el mismo lote de 14 días que luego usará [MWAA Serverless](airflow.md). El [entorno Terraform](../infra/environments/mwaa-lab/) está aislado de `dev`. Con `lab = null`, valor inicial, la configuración no declara recursos activos. Al definir el objeto `lab`, se solicita un entorno **aprovisionado y facturable hasta su retirada**. Anota quién estará a cargo del cierre y la hora de revisión. Reserva tiempo para aprovisionar, comprobar resultados y eliminar el entorno. No hay apagado automático ni garantía de que todo termine dentro de la ventana.

## Qué se crea y qué se conserva

| Dentro del estado temporal | Requisitos externos que se conservan |
| --- | --- |
| Amazon MWAA [`mw1.small`](https://docs.aws.amazon.com/mwaa/latest/userguide/environment-class.html), [Airflow 3.2.1](https://docs.aws.amazon.com/mwaa/latest/userguide/airflow-versions.html), un worker, dos schedulers y dos servidores web, interfaz privada | Dos subredes privadas en AZ distintas de una VPC propia y un grupo de seguridad dedicado ya autorizado |
| Un objeto en `labs/<nombre-entorno>/dags/hydrosim_glue.py` | Bucket versionado de `dev`, origen, salidas e informes de Glue |
| Un rol de ejecución, su política y dos grupos de [CloudWatch Logs](https://docs.aws.amazon.com/mwaa/latest/userguide/monitoring-airflow.html) con retención de tres días | Job de Glue creado en `dev` con `enable_analytics_glue = true` y rol propio |

Los endpoints internos de la base y del servidor web quedan a cargo de MWAA mediante `endpoint_management = "SERVICE"`. El [rol de ejecución](https://docs.aws.amazon.com/mwaa/latest/userguide/mwaa-create-role.html) confía en los servicios de MWAA para [la cuenta y el ARN de este entorno](https://docs.aws.amazon.com/mwaa/latest/userguide/cross-service-confused-deputy-prevention.html). Puede leer el DAG y los informes e iniciar y consultar el job específico. La política incluye permisos operativos para métricas, logs, colas Celery y la clave de AWS por medio de SQS. Restringe quién puede modificar código del DAG, la definición del job o sus scripts.

## Validación sin cuenta AWS

Desde la raíz de una copia limpia, con Terraform 1.10 o posterior, descarga los proveedores y prueba los planes con datos simulados. Esta ruta omite el backend y no migra ningún estado.

```sh
terraform -chdir=infra/environments/mwaa-lab init -backend=false -lockfile=readonly
terraform -chdir=infra/environments/mwaa-lab validate
terraform -chdir=infra/environments/mwaa-lab test
```

Las pruebas comprueban la opción inactiva, la capacidad y los controles de red. Para validar el código de Airflow en local, sigue la [prueba opcional del DAG](spark.md#pruebas-sin-cuenta-de-aws).

## Antes de abrir la ventana

1. Revisa las [tarifas de MWAA](https://aws.amazon.com/managed-workflows-for-apache-airflow/pricing/) y el [ejercicio de costos](laboratorio.md). Usa la cuenta de laboratorio y credenciales temporales. Confirma la región y los [permisos para administrar el entorno y acceder a la interfaz](https://docs.aws.amazon.com/mwaa/latest/userguide/access-policies.html). La primera creación puede requerir un rol vinculado al servicio.
2. Confirma los [requisitos de red](https://docs.aws.amazon.com/mwaa/latest/userguide/networking-about.html). Se comprueba por plan que ambas subredes pertenezcan a la cuenta, estén en AZ diferentes dentro de la VPC del grupo y tengan tablas de rutas explícitas sin conexión directa a un Internet Gateway. Deben tener desactivada la asignación automática de IPv4 pública.
3. Verifica manualmente IP disponibles, DNS, ACL, reglas del grupo para tráfico interno autorreferenciado y salida requerida. Habilita el acceso HTTPS de la estación autorizada mediante conectividad privada. Para la salida usa NAT ya aprobado o los [endpoints exigidos en redes privadas](https://docs.aws.amazon.com/mwaa/latest/userguide/vpc-vpe-create-access.html), con sus políticas y DNS, incluido acceso a Glue y S3 desde ambas subredes. Si falta la red, conserva la prueba local y calcula primero cuánto costaría completarla.
4. Prepara el lote con `python3 -m hydrosim.lab run --days 14`, conserva sus dos huellas y sigue el [envío a S3](spark.md#glue-directo-en-dev) hasta que la verificación sea positiva. Evita lanzamientos directos de Glue durante la práctica. Con `dev` ya desplegado comprueba el [bucket de MWAA](https://docs.aws.amazon.com/mwaa/latest/userguide/mwaa-s3-bucket.html) y el job. En una terminal POSIX define `AWS_REGION` y `OWNER` con la región y cuenta aprobadas.

```sh
aws sts get-caller-identity --region "$AWS_REGION"
BUCKET=$(terraform -chdir=infra/environments/dev output -raw artifacts_bucket_name)
JOB=$(terraform -chdir=infra/environments/dev output -raw analytics_glue_job_name)
aws s3api get-bucket-versioning --region "$AWS_REGION" --bucket "$BUCKET" --expected-bucket-owner "$OWNER"
aws s3api get-public-access-block --region "$AWS_REGION" --bucket "$BUCKET" --expected-bucket-owner "$OWNER"
aws glue get-job --region "$AWS_REGION" --job-name "$JOB" --query 'Job.NonOverridableArguments'
```

Se espera `Enabled`, los cuatro bloqueos de acceso público activos y `--bucket` igual al bucket de desarrollo. La configuración presupone el cifrado SSE-S3 de `dev`. Esas comprobaciones, las cuotas y el acceso real a la interfaz quedan fuera de las pruebas simuladas.

## Estado compartido de MWAA Small

La raíz usa el [backend S3 de Terraform](https://developer.hashicorp.com/terraform/language/backend/s3) con cifrado y bloqueo nativo por archivo. Usa el workspace `default` y los mismos valores de `TF_STATE_BUCKET` y `AWS_REGION` que en el flujo de despliegue. El bucket de estado procede del [bootstrap](../infra/README.md) y es distinto de `BUCKET`, donde están el DAG y los informes. Con el bootstrap disponible puedes confirmar ambos valores desde la raíz.

```sh
TF_STATE_BUCKET=$(terraform -chdir=infra/bootstrap output -raw state_bucket_name)
terraform -chdir=infra/bootstrap output -raw state_bucket_region
aws s3api get-bucket-versioning --region "$AWS_REGION" --bucket "$TF_STATE_BUCKET" --expected-bucket-owner "$OWNER"
```

Verifica que la región coincida, que el propietario sea el aprobado para ese bucket y que el versionado esté activo. La clave fija es `hydrosim-cloud/mwaa-lab/terraform.tfstate`. `window_id` cambia los nombres de recursos, pero todas las ventanas comparten **una sola clave**. Mantén una ventana a la vez. No cambies la clave por la de `dev`. El operador necesita listar el bucket, leer y escribir el estado y leer, escribir y eliminar el bloqueo `terraform.tfstate.tflock` del mismo prefijo.

### Si ya administrabas la ventana con estado local

**Antes de iniciar cualquier plan o workflow**, detén las operaciones concurrentes y localiza el último `infra/environments/mwaa-lab/mwaa-lab.tfstate` válido. Guarda una copia protegida fuera del repositorio junto con las variables exactas de esa ventana. El archivo `.terraform/terraform.tfstate` guarda la configuración del backend y no sustituye al estado de recursos. Si hay recursos activos y falta el estado, detente y recupera el inventario antes de continuar.

1. Comprueba si hay estado previo o un bloqueo en destino. Esta inspección requiere permiso para listar versiones. Un error de permisos o de red deja el destino sin verificar.

```sh
aws s3api list-object-versions --region "$AWS_REGION" \
  --bucket "$TF_STATE_BUCKET" --expected-bucket-owner "$OWNER" \
  --prefix hydrosim-cloud/mwaa-lab/terraform.tfstate \
  --query '{versiones:Versions[*].[Key,VersionId,IsLatest],borrados:DeleteMarkers[*].[Key,VersionId,IsLatest]}'
```

2. Si hay versiones, marcas de borrado o bloqueo, **no copies el archivo local sobre S3**. Reconcilia primero origen, cuenta, identificador de linaje (`lineage`), revisión (`serial`) y recursos con quien gestione ese estado. Si S3 ya es el origen vigente, conéctate desde una copia limpia según el apartado siguiente.
3. Solo para un destino confirmado vacío, usa una copia de trabajo aislada con la estructura del repositorio. Coloca allí una copia del estado con su nombre original `mwaa-lab.tfstate`. En esa copia restaura temporalmente el bloque anterior de [versions.tf](../infra/environments/mwaa-lab/versions.tf), `backend "local" { path = "mwaa-lab.tfstate" }`. Ejecuta `terraform -chdir=infra/environments/mwaa-lab init -lockfile=readonly`, luego `workspace list` y `state list` en esa misma raíz. Debe existir únicamente `default` y el inventario debe corresponder a esta ventana. Si está vacío inesperadamente o mezcla otros entornos, detente.
4. Anota el linaje y la revisión del archivo local con el siguiente comando. Restaura el bloque S3 de esta versión en la misma copia y conserva su directorio `.terraform` para que Terraform reconozca el backend local anterior. Confirma de nuevo que el destino siga vacío.

```sh
python3 -c 'import json,sys; s=json.load(open(sys.argv[1])); print(s["lineage"],s["serial"])' \
  infra/environments/mwaa-lab/mwaa-lab.tfstate
```

5. Ejecuta la [migración interactiva](https://developer.hashicorp.com/terraform/cli/commands/init#backend-initialization) solo con autorización para escribir el estado. Acepta únicamente copiar el origen verificado al destino vacío. Cancela cualquier propuesta de sobrescritura. Evita `-force-copy`, `-reconfigure` y `state push`.

```sh
terraform -chdir=infra/environments/mwaa-lab init -migrate-state -lockfile=readonly \
  -backend-config="bucket=${TF_STATE_BUCKET:?Falta el bucket de estado}" \
  -backend-config="region=${AWS_REGION:?Falta la región}"
terraform -chdir=infra/environments/mwaa-lab state list
terraform -chdir=infra/environments/mwaa-lab state pull | \
  python3 -c 'import json,sys; s=json.load(sys.stdin); print(s["lineage"],s["serial"])'
```

6. Compara inventario y linaje antes y después. Conserva el respaldo protegido y retira de uso las copias locales y los planes anteriores. Desde una copia limpia, inicializa S3 y revisa un plan con las mismas variables de la ventana. Investiga cualquier recreación o eliminación imprevista antes de reanudar la operación.

## Crear y medir

Dentro de `infra/environments/mwaa-lab`, copia [terraform.tfvars.example](../infra/environments/mwaa-lab/terraform.tfvars.example) a `terraform.tfvars` y descomenta el bloque. Configura el proyecto, región y cuenta de `dev` y los identificadores de red. Para una ventana nueva elige un `window_id` único y confirma que el prefijo de DAG esté libre. Para retomar una ventana migrada conserva su identificador y variables. El nombre del entorno será `<project_name>-small-<window_id>`. Protege los planes y las variables.

**Mantén el bloque `lab` durante toda la ventana.** Con un estado ya poblado, quitarlo o volver a `null` produce un plan de eliminación y se pierde la comprobación de cuenta configurada en el proveedor.

Desde una copia limpia sin estado local pendiente, inicializa el backend. Si Terraform propone migrar o reemplazar otro estado, detente. Comprueba que el workspace sea `default` y que la clave esté libre para una ventana nueva o contenga solo los recursos de la ventana que vas a retomar.

```sh
terraform -chdir=infra/environments/mwaa-lab init -lockfile=readonly \
  -backend-config="bucket=${TF_STATE_BUCKET:?Falta el bucket de estado}" \
  -backend-config="region=${AWS_REGION:?Falta la región}"
terraform -chdir=infra/environments/mwaa-lab workspace show
terraform -chdir=infra/environments/mwaa-lab state list
```

En la primera ejecución puede faltar todavía el archivo de estado. Confirma en S3 que sea un destino nuevo sin recursos asociados antes de preparar el plan.

```sh
terraform -chdir=infra/environments/mwaa-lab plan -out=small.tfplan
terraform -chdir=infra/environments/mwaa-lab show small.tfplan
```

Solo tras aprobar cuenta, región, costo y contenido del plan, el operador lo ejecuta con `terraform -chdir=infra/environments/mwaa-lab apply small.tfplan`. Espera el estado `AVAILABLE`. Accede a la interfaz privada y lanza [hydrosim_glue](../dags/hydrosim_glue.py) manualmente con `bucket`, `job_name`, `batch_id` y `gold_sha256`. El DAG inicia Glue, espera el resultado y comprueba el informe del intento actual. El sensor tiene un límite de 30 minutos. Si vence, consulta primero el estado real del job antes de reintentar.

Registra inicio del aprovisionamiento, disponibilidad, hora de disparo, ID y duración del job Glue, duración del DAG y resultado de la conciliación. Descarga el informe según [el ensayo secuencial](airflow.md#ensayo-en-una-cuenta-autorizada), contrástalo con `SMALL_REQUEST` y guarda una copia identificada como Small. Otro intento puede sustituir el informe del mismo lote.

## Retirada obligatoria antes de la fase 2

1. Suspende nuevos disparos. Espera a que se vacíen la cola y las tareas activas. Comprueba en Glue que el trabajo haya llegado a un estado terminal. Exporta el historial y los logs necesarios. La retirada elimina los grupos de logs de esta ventana incluso si todavía no venció su retención.
2. Usa la misma cuenta, región, variables y clave de estado. Si trabajas desde otra copia limpia, repite la inicialización S3 y comprueba el workspace. Inspecciona el inventario y la propuesta de retirada.

```sh
terraform -chdir=infra/environments/mwaa-lab state list
terraform -chdir=infra/environments/mwaa-lab plan -destroy -out=close.tfplan
terraform -chdir=infra/environments/mwaa-lab show close.tfplan
```

3. Detente si la retirada incluye recursos ajenos a la primera columna de la tabla. Tras aprobar la eliminación de esa ventana, el operador ejecuta `terraform -chdir=infra/environments/mwaa-lab apply close.tfplan`. Repite `state list` y confirma que esté vacío. Verifica con `aws mwaa list-environments --region "$AWS_REGION"` que el nombre ya no figure y comprueba la retirada de los endpoints administrados. [Solicitar la eliminación](https://docs.aws.amazon.com/mwaa/latest/API/API_DeleteEnvironment.html) deja un proceso en curso. Guarda el estado si se interrumpe y reconcilia antes de continuar.
4. Una vez terminado, devuelve `lab` a `null` en tu archivo local. Conserva el backend y su historial en S3. Revisa versiones y marcadores del objeto del DAG, almacenamiento de resultados, logs de Glue, NAT, VPN y endpoints de la VPC. Pueden seguir generando costos. Conserva el bucket de artefactos y el job para la comparación.
5. Con Small retirado, continúa con [MWAA Serverless](airflow.md). Reutiliza el lote, el job y las huellas para distinguir el costo de la orquestación del costo de transformación.
