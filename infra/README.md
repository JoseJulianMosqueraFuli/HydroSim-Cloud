# Terraform

## Estructura

Para el flujo de GitHub Actions sigue la [guía de despliegue con OIDC](../docs/despliegue.md). El bootstrap se administra desde una sesión autorizada aparte.

- `bootstrap/` crea el bucket de estado versionado y cifrado y, opcionalmente, la federación OIDC y los roles de GitHub.
- `environments/dev/` administra los recursos de desarrollo y el job opcional de Glue.
- `environments/mwaa-lab/` administra una sola ventana temporal de MWAA Small.

El bootstrap empieza con estado local porque el bucket remoto todavía no existe. Conserva ese estado protegido y fuera de Git. Los dos ambientes usan claves S3 independientes con cifrado y bloqueo nativo por archivo (`use_lockfile`). Si ya trabajabas con MWAA Small, revisa [la migración de su estado](../docs/mwaa-small.md#si-ya-administrabas-la-ventana-con-estado-local) antes de usar el flujo.

La raíz separada [mwaa-lab](environments/mwaa-lab/) permite estudiar MWAA Small temporalmente sobre red existente. Está inactiva por defecto y usa su propio estado. Revisa [la secuencia de Airflow](../docs/airflow.md) antes de utilizarla. La segunda fase, MWAA Serverless, se gestiona por separado.

## Requisitos previos

- Terraform 1.10 o superior.
- AWS CLI configurado con credenciales autorizadas para la cuenta objetivo.
- Cuenta, region y nombres/tags aprobados.
- Acceso IAM minimo para crear y administrar los recursos del bootstrap y del entorno.

## Inicializar y revisar

Primero copia `bootstrap/terraform.tfvars.example` a `bootstrap/terraform.tfvars` y fija la region aprobada. Desde `infra/bootstrap/`, ejecuta:

```sh
terraform init
terraform fmt -check
terraform validate
terraform plan
```

Revisa el plan. `terraform apply` crea recursos en AWS y requiere aprobacion explicita de cuenta, region y costo. No lo ejecutes automaticamente desde CI.

Cuando el bucket exista, copia el valor de `terraform output -raw state_bucket_name`. Copia `environments/dev/terraform.tfvars.example` a `environments/dev/terraform.tfvars` y fija la misma region. Desde `infra/environments/dev/`, inicializa el backend pasando el bucket y region aprobados:

```sh
terraform init \
  -backend-config="bucket=<state-bucket-name>" \
  -backend-config="region=<approved-region>"
terraform fmt -check
terraform validate
terraform plan
```

## Alcance de desarrollo

El entorno `dev` incluye API Gateway HTTP con autorización IAM, dos funciones Lambda, Step Functions, DynamoDB bajo demanda y un bucket privado versionado. El worker usa el motor sintético. La región propuesta es `us-east-1`. El entorno no aprovisiona VPC, VPN, NAT, Redshift, Batch, EC2, HEC-RAS, MWAA, EMR, MSK ni endpoints de ML.

| Opción en terraform.tfvars | Valor inicial | Efecto al habilitar |
| --- | --- | --- |
| `runtime_enabled` | `true` | Con `false` retira los servicios, sus roles, logs y artefactos del job. Mantiene el bucket, sus protecciones, la tabla y el presupuesto configurado. Los bloques `moved` conservan los recursos existentes al adoptar la nueva configuración. |
| `enable_analytics_glue` | `false` | Instala [el job de PySpark](../docs/spark.md), código, rol y logs. El job solo corre cuando se inicia. Máximo de dos workers G.1X, 15 minutos, una ejecución simultánea y cero reintentos automáticos. |
| `budget_email` | `null` | Crea un presupuesto mensual sin filtros de proyecto. Usa la cuenta miembro de laboratorio y comprueba el ámbito de facturación. La dirección queda en el estado, aunque se marque sensible. |
| `monthly_budget_usd` | `200` | Define el umbral del presupuesto cuando existe un destinatario. Los avisos de costo real usan 50 %, 80 % y 100 %. Hay otro de previsión al 100 %. |
| `tags` | `{}` | Añade etiquetas a los recursos compatibles. El ejemplo indica el ciclo de la práctica. |

El objetivo de la [ruta de cinco jornadas](../docs/laboratorio.md) es de 10 a 20 USD por jornada dentro del presupuesto mensual de 200 USD. [AWS Budgets](https://docs.aws.amazon.com/cost-management/latest/userguide/budgets-managing-costs.html) tiene demora. Verifica la recepción de los avisos y lleva un control de horas por separado. La alerta no detiene recursos. Si se retira el correo del plan se elimina el presupuesto opcional.

Para cada jornada revisa el plan con las variables del ciclo. Al finalizar, comprueba trabajos activos y exporta informes y logs antes de retirar los servicios. Para replicar el cierre de `dev` localmente prepara un plan con `-var=runtime_enabled=false`. Conserva etiquetas y configuración de presupuesto. El bucket y DynamoDB tienen `prevent_destroy`. El código del job y los resultados pueden conservar versiones en S3.

## Validación sin cuenta de AWS

En una copia limpia, desde la raíz del repositorio, usa los proveedores fijados en los archivos de bloqueo. La inicialización descarga paquetes y omite el backend. Tanto dev como mwaa-lab prueban planes con AWS simulado. No sustituyen una revisión del plan contra el entorno autorizado.

```sh
terraform fmt -check -recursive infra
terraform -chdir=infra/bootstrap init -backend=false -lockfile=readonly
terraform -chdir=infra/bootstrap validate
terraform -chdir=infra/bootstrap test
terraform -chdir=infra/environments/dev init -backend=false -lockfile=readonly
terraform -chdir=infra/environments/dev validate
terraform -chdir=infra/environments/dev test
terraform -chdir=infra/environments/mwaa-lab init -backend=false -lockfile=readonly
terraform -chdir=infra/environments/mwaa-lab validate
terraform -chdir=infra/environments/mwaa-lab test
```

Al actualizar proveedores, regenera las sumas de verificación para el runner de GitHub Actions y para macOS con Apple Silicon. Ejecuta desde la raíz y revisa los cambios en los tres archivos `.terraform.lock.hcl` antes del commit. En CI se mantiene `-lockfile=readonly`.

```sh
for root in infra/bootstrap infra/environments/dev infra/environments/mwaa-lab
do
  terraform -chdir="$root" providers lock -platform=linux_amd64 -platform=darwin_arm64
done
```

## Seguridad y operacion

- No guardes `terraform.tfvars`, credenciales, estado ni planes con datos sensibles en Git.
- El bucket de estado usa versionado y bloqueo de acceso publico; los permisos IAM deben limitarse a los operadores/pipelines aprobados.
- El bucket de artefactos no tiene expiracion automatica hasta que se defina una politica de retencion.
- Los buckets tienen `prevent_destroy`; eliminar o reemplazar datos requiere un cambio revisado y aprobado.
- Guarda `.terraform.lock.hcl` en Git despues de la primera inicializacion para fijar las versiones seleccionadas del proveedor.
