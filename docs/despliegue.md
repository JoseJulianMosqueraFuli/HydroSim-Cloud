# Configurar despliegues de HydroSim Cloud en AWS

GitHub Actions obtiene credenciales temporales por OIDC. Usa el proyecto `hydrosim-cloud` y el workspace `default`.

## 1. Preparar el estado desde una sesión local

Usa Terraform 1.10 o posterior. Define `AWS_ACCOUNT_ID` y `AWS_REGION` y confirma la cuenta con `aws sts get-caller-identity`. Si ya existe el [bootstrap](../infra/bootstrap/), recupera su estado local y sus variables originales. Conserva una copia cifrada fuera del repositorio.

Para una cuenta nueva, crea `infra/bootstrap/terraform.tfvars` desde el [ejemplo](../infra/bootstrap/terraform.tfvars.example) con la región elegida y `github_oidc = null`. El operador necesita gestionar el bucket y, al activar OIDC, el proveedor, los roles y sus políticas. Desde la raíz, confirma `apply` solo tras revisar y aprobar el plan.

```sh
terraform -chdir=infra/bootstrap init -lockfile=readonly
terraform -chdir=infra/bootstrap plan
terraform -chdir=infra/bootstrap apply
```

El [backend S3](https://developer.hashicorp.com/terraform/language/backend/s3) usa `hydrosim-cloud-tfstate-<cuenta>-<región>`, privado, cifrado y versionado. **Dedica este bucket solo a los estados de HydroSim.** Los cuatro roles pueden listar sus claves. Cada rol lee únicamente `hydrosim-cloud/<entorno>/terraform.tfstate` y gestiona su bloqueo `.tflock`. Solo el rol de despliegue escribe el estado correspondiente. Ninguno puede borrar estados ni leer el del otro entorno.

Si hay un estado anterior, pausa los cambios y conserva un respaldo. Verifica cuenta, región, clave, versiones y bloqueos antes de migrar. Si el destino tiene historial, reconcilia el linaje y el inventario antes de escribir. Para `mwaa-lab.tfstate` sigue la [migración desde estado local](mwaa-small.md#si-ya-administrabas-la-ventana-con-estado-local). Si `dev` ya utiliza la misma clave S3, conserva su estado.

## 2. Seleccionar las políticas IAM

Prepara el `terraform.tfvars` local de [dev](../infra/environments/dev/terraform.tfvars.example) y [mwaa-lab](../infra/environments/mwaa-lab/terraform.tfvars.example) con las opciones previstas. Un plan con `lab = null` y estado vacío omite MWAA. Para planificar su alta necesitas el bucket de artefactos de `dev` y la [red privada](mwaa-small.md). Si aún faltan, prepara primero `dev` en una sesión local autorizada o usa dos políticas de MWAA sin permisos efectivos hasta que puedas revisar el plan de esa segunda fase.

Desde la raíz, ejecuta [IAM Policy Autopilot](https://github.com/awslabs/iam-policy-autopilot#cli-usage) con `TARGET=dev` y repite con `TARGET=mwaa-lab`. Usa una terminal privada. [El JSON del plan contiene valores sensibles en texto claro](https://developer.hashicorp.com/terraform/cli/commands/show).

```sh
(
  set -eu
  umask 077
  TARGET=dev
  ROOT="infra/environments/$TARGET"
  TF_STATE_BUCKET=$(terraform -chdir=infra/bootstrap output -raw state_bucket_name)
  terraform -chdir="$ROOT" init -lockfile=readonly \
    -backend-config="bucket=$TF_STATE_BUCKET" -backend-config="region=$AWS_REGION" \
    -backend-config="allowed_account_ids=[\"$AWS_ACCOUNT_ID\"]"
  work=$(mktemp -d /tmp/hydrosim-iam.XXXXXXXX)
  ABSOLUTE_PLAN_JSON="$work/plan.json"
  trap 'rm -f "$work/plan.tfplan" "$ABSOLUTE_PLAN_JSON" && rmdir "$work"' EXIT
  terraform -chdir="$ROOT" plan -input=false -out="$work/plan.tfplan"
  terraform -chdir="$ROOT" show -json "$work/plan.tfplan" > "$ABSOLUTE_PLAN_JSON"
  uvx iam-policy-autopilot@latest generate-policies "$ABSOLUTE_PLAN_JSON" --region "$AWS_REGION" --account "$AWS_ACCOUNT_ID" --pretty
)
```

Revisa los avisos y contrasta las sugerencias con las altas, cambios y retiradas. Crea políticas administradas por el cliente en la misma cuenta con ARN distintos para planificar y desplegar. El bootstrap añade el acceso al backend.

| Roles | Comprobaciones que requieren ambos roles además de las lecturas de Terraform |
| --- | --- |
| `dev-plan` y `dev-deploy` | `airflow:ListEnvironments`, `glue:GetJobRuns` para retirar Glue y `states:ListExecutions` sobre `hydrosim-cloud-scenarios-dev` para impedir la retirada con escenarios en ejecución. |
| `mwaa-lab-plan` y `mwaa-lab-deploy` | `airflow:ListEnvironments` y `glue:GetJob` para comprobar si existen la ventana y el job. |

Limita estas lecturas de Glue a `hydrosim-cloud-telemetry-dev`. Reserva las escrituras de infraestructura para `-deploy` y limita [`iam:PassRole`](https://docs.aws.amazon.com/IAM/latest/UserGuide/id_roles_use_passrole.html) a los roles de ejecución y servicios previstos. Excluye cambios al bootstrap, al proveedor OIDC, a los roles de GitHub y a sus propias políticas.

## 3. Activar OIDC

Añade este bloque al `terraform.tfvars` del bootstrap con los ARN aprobados. [Terraform](../infra/bootstrap/github.tf) valida el formato de los ARN. Revisa también el contenido y las versiones de cada política.

```hcl
github_oidc = {
  create_provider = false
  subject_format  = "immutable"
  policy_arns = {
    dev-plan        = ["arn:aws:iam::111122223333:policy/hydrosim/dev-plan"]
    dev-deploy      = ["arn:aws:iam::111122223333:policy/hydrosim/dev-deploy"]
    mwaa-lab-plan   = ["arn:aws:iam::111122223333:policy/hydrosim/mwaa-lab-plan"]
    mwaa-lab-deploy = ["arn:aws:iam::111122223333:policy/hydrosim/mwaa-lab-deploy"]
  }
}
```

Reutiliza `token.actions.githubusercontent.com` con audiencia `sts.amazonaws.com`. Usa `create_provider = true` solo si falta el proveedor. Comprueba el [formato de `sub` en GitHub](https://docs.github.com/en/actions/reference/security/oidc#immutable-subject-claims). Elige `legacy` únicamente si los sujetos aún usan nombres sin identificadores.

Revisa y aplica el bootstrap. Verifica los cuatro roles y sujetos con `terraform -chdir=infra/bootstrap output github_roles`. La [confianza en IAM](https://docs.aws.amazon.com/IAM/latest/UserGuide/reference_policies_iam-condition-keys.html) exige este repositorio, `main` y el [workflow reutilizable](../.github/workflows/terraform-aws.yml). Los despliegues requieren además el entorno correspondiente.

## 4. Configurar el repositorio

En **Settings → Secrets and variables → Actions** configura estos valores a nivel de repositorio. El flujo deduce el bucket a partir de la cuenta y la región.

| Tipo | Nombre | Valor |
| --- | --- | --- |
| Secreto | `AWS_ACCOUNT_ID` | ID de 12 dígitos de la cuenta del bootstrap. |
| Secreto | `MWAA_SUBNET_IDS` | Dos subredes privadas de la misma VPC en zonas distintas, por ejemplo `["subnet-0123456789abcdef0","subnet-0123456789abcdef1"]`. |
| Secreto | `MWAA_SECURITY_GROUP_ID` | Grupo dedicado de esa VPC, por ejemplo `sg-0123456789abcdef0`. |
| Secreto | `BUDGET_EMAIL` | Destinatario de las alertas. Opcional para un alta nueva. Si ya existe, conserva el valor para evitar un plan de eliminación. La dirección queda en el estado de `dev`. |
| Variable | `AWS_REGION` | Región del bootstrap, por ejemplo `us-east-1`. |
| Variable | `DEV_TAGS` | Opcional. Objeto JSON de cadenas, por ejemplo `{"Cycle":"lab-01"}`. |
| Variable | `BUDGET_LIMIT_USD` | Opcional. Importe positivo con hasta dos decimales. Terraform usa 200 USD por defecto. |

El [presupuesto](../infra/environments/dev/budget.tf) avisa sobre el gasto de toda la cuenta. Las alertas no apagan recursos. Evita imprimir las subredes por separado porque [GitHub puede dejar visibles partes de un secreto JSON](https://docs.github.com/en/actions/reference/security/secure-use).

Los entornos `aws-dev` y `aws-mwaa-lab` ya admiten solo `main` y exigen aprobación del propietario. Los administradores no pueden omitir esa revisión. El propietario puede aprobar su propia ejecución.

## 5. Levantar, revisar y retirar

Abre [Actions → AWS · Terraform → Run workflow](https://github.com/JoseJulianMosqueraFuli/HydroSim-Cloud/actions/workflows/deploy.yml) en `main` después de que la CI termine correctamente. El [flujo manual](../.github/workflows/deploy.yml) serializa los dos destinos porque comparten datos y Glue. Evita cambios simultáneos desde otra terminal.

| Paso | `target` | `operation` | Otros campos |
| --- | --- | --- | --- |
| Ver el plan sin aplicar | `dev` | `plan` | Marca `enable_glue` si vas a utilizar el job. |
| Crear o actualizar | `dev` | `apply` | Mantén la misma selección de Glue. |
| Revisar y abrir la ventana | `mwaa-lab` | Primero `plan`, luego `apply` | Indica `window_id`, por ejemplo `lab01`. Requiere Glue en dev. |
| Retirar Small | `mwaa-lab` | `destroy` | Mismo `window_id` y confirmación exacta `destroy mwaa-lab`. |
| Cerrar los servicios de desarrollo | `dev` | `destroy` | Confirmación exacta `destroy dev`. |

Deja en blanco los campos que no correspondan. Marca `enable_glue` solo para planificar o aplicar `dev`. Cada solicitud genera su propio plan. El rol de planificación puede tomar y soltar el bloqueo de S3. El [control de cambios](../scripts/deployment.py) bloquea reemplazos y eliminaciones implícitas en altas y actualizaciones. Si necesitas quitar Glue, cierra primero los servicios de desarrollo y vuelve a levantarlos sin el job.

**Antes de aprobar**, revisa el commit, la región, los recursos y sus acciones en **Summary**. Para una retirada, pausa nuevos envíos, espera a que terminen las tareas y exporta informes y logs. Si hay cambios y elegiste `apply` o `destroy`, abre **Review deployments**, selecciona el entorno y aprueba o rechaza. Cancelar la solicitud pendiente conserva los recursos ya existentes. El plan completo y el estado contienen información privada y no se suben como artefactos.

El [control de GitHub](../scripts/deployment_gate.py) comprueba el último push exitoso de CI, la punta de `main`, las reglas y la aprobación de esa ejecución antes de solicitar la sesión de escritura. El runner vuelve a planificar y compara una huella de los cambios, sus valores, las salidas modificadas, el commit y la configuración. Solo aplica el plan guardado que coincide. Si el plan cambia, falla la CI o expira la sesión, revisa el estado e inicia **Run workflow** de nuevo. Una reejecución no reutiliza la aprobación.

### Qué verificar al terminar

- **MWAA Small** genera cargos mientras siga aprovisionado. Comprueba [el cierre y la retirada de endpoints](mwaa-small.md) antes de pasar a Serverless. La red, el bucket de datos y Glue pertenecen a otras configuraciones. El flujo no programa un apagado automático.
- **Dev** bloquea el cierre si detecta un Small de HydroSim, ejecuciones activas del job de Glue o escenarios en curso en Step Functions. El cierre usa `runtime_enabled=false` y admite solo eliminaciones de servicios identificados. La tabla, el bucket, las versiones de objetos y el presupuesto existente se conservan. Mantén las etiquetas y las opciones del presupuesto iguales a las desplegadas. La API tendrá otra URL al reactivarla.
- **Bootstrap** queda fuera de ambos cierres. Conserva los estados y los roles OIDC. Para investigar un fallo parcial consulta el inventario desde una sesión privada y reconcilia antes de repetir. Revisa el gasto restante por almacenamiento y conectividad.
