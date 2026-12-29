# Plan de migración — laboratorio on-premise → AWS

Fecha: 2026-10-24. Estado: propuesta en revisión.

Este documento complementa [plan-inicial.md](plan-inicial.md). El plan inicial cubre la ejecución de simulaciones en AWS. Este cubre el origen on-premise, la estrategia de migración, la capa de datos y la forma de operar el laboratorio.

## 1. Objetivo

Simular de punta a punta una migración on-premise → AWS como se haría en un proyecto real: evaluar, preparar, migrar por olas, ensayar el corte y operar. El alcance incluye la aplicación de escenarios y la arquitectura de datos (extracción, carga y transformación). Se empieza con AWS Glue y después se compara Spark en EMR Serverless y en Databricks.

El laboratorio usa datos sintéticos o públicos. El motor `demo` sigue sin producir resultados hidráulicos; HEC-RAS se integra según el plan inicial.

## 2. Decisiones

### Acordadas

| Tema | Decisión |
| --- | --- |
| On-premise simulado | El PC Windows del usuario. |
| Operación en AWS | Ciclos efímeros de unas 72 horas, dos o tres veces al mes: desplegar, operar, revisar y destruir. |
| Presupuesto | Objetivo de USD 100/mes. Las alertas avisan, pero no detienen el gasto. |
| Plan de la cuenta | La cuenta actual pasa a plan de pago. |
| Región | `us-east-1`, según el plan inicial. |
| ETL base | AWS Glue. EMR Serverless y Databricks entran como comparativa. |

### Propuestas pendientes de confirmar

| Tema | Propuesta |
| --- | --- |
| Estructura de cuentas | Organizations mínima: la cuenta actual como cuenta de administración y una cuenta miembro `hydrosim-lab`. |
| Landing zone | Propia y mínima, construida con Terraform. Sin Control Tower por ahora (sección 4.1). |
| Acceso de revisión | Perfil SSO de solo lectura para el asistente (Claude Code), según la sección 4.3. |
| Formato de tablas | Apache Iceberg en silver y gold. |
| CDC | Debezium → Kinesis por defecto. DMS por VPN como variante, si la red de casa lo permite. |

## 3. Arquitectura del laboratorio

### 3.1 On-premise simulado (PC Windows)

| Componente | Implementación | Papel en la simulación |
| --- | --- | --- |
| Base operacional | PostgreSQL en Docker Desktop (WSL2) | Guarda escenarios y telemetría. Es el origen de la migración de datos; AWS DMS no acepta SQLite como origen. |
| App de escenarios | `hydrosim.api` en Docker, migrada de SQLite a PostgreSQL | La aplicación antigua que se migra. |
| Carpeta compartida | Recurso SMB de Windows | Modelos de entrada y resultados. |
| Estación de modelado | HEC-RAS instalado en Windows | Representa la ejecución manual de modelos que se hace hoy. |
| Jobs programados | Programador de tareas de Windows | Cargas y reportes del sistema antiguo. |
| Generador de datos | Script en el repositorio | Telemetría sintética o pública, con volumen y tasa de cambio controlados. |

Reglas del on-prem:

- El PC queda encendido durante todo el ciclo. No se abren puertos entrantes.
- Los datos se envían a AWS por HTTPS con credenciales temporales. Al principio se usa la sesión SSO del operador. El objetivo es IAM Roles Anywhere con una CA propia; AWS Private CA tiene costo mensual y el laboratorio no la necesita.

### 3.2 Destino en AWS

```text
ON-PREM SIMULADO (PC Windows)
  app antigua · PostgreSQL (escenarios, telemetría) · carpeta SMB · tareas programadas
        │  histórico + incremental/CDC   (HTTPS; VPN solo en la variante DMS)
        ▼
AWS · cuenta hydrosim-lab
  S3 raw ──▶ silver ──▶ gold          silver/gold en Iceberg + Glue Data Catalog
        motor: Glue | EMR Serverless | Databricks
        ▼
  Redshift Serverless / Athena        capa curada
        ▼
  API GW + Lambda + Step Functions ──▶ Batch / EC2   (escenarios, plan inicial)
```

La capa gold produce las entradas de los escenarios; por ejemplo, los caudales por tramo que alimentan `flow_rate_cms`. Así queda cubierto el flujo de la vacante: de la capa curada de Redshift al software de simulación.

### 3.3 Movimiento de datos

| Flujo | En el laboratorio | Equivalente en un proyecto real |
| --- | --- | --- |
| Histórico | Exportar a Parquet y subir con `aws s3 cp` o `aws s3 sync` | DataSync o carga completa de DMS |
| Incremental | Extracción por marca de agua (`updated_at`), enviada por HTTPS | Lo mismo, orquestado y monitoreado |
| CDC | Debezium en el PC → Kinesis Data Streams → Firehose → S3 | DMS con CDC sobre VPN o Direct Connect |
| Archivos de modelos | Sincronización a S3 con manifiesto y checksums | DataSync |

La variante con DMS necesita una VPN Site-to-Site, y para eso el router de casa debe tener IP pública propia. Si el proveedor usa CGNAT, probablemente no funcione. Que la IP cambie no es problema: cada ciclo se despliega con la IP de ese momento.

### 3.4 Transformación y comparativa de motores

Se escribe un solo job de PySpark. De raw a silver ajusta tipos, elimina duplicados y aplica reglas de calidad; de silver a gold calcula agregados por estación y por tramo. Ese mismo job se ejecuta, con los mismos datos, en:

| Motor | Qué aporta | Qué cuesta |
| --- | --- | --- |
| AWS Glue | Spark serverless integrado con el Data Catalog. Es el que menos operación pide. | Se paga por DPU-hora. Da menos control sobre Spark. |
| EMR Serverless | Una "application" de Spark que recibe job runs. Permite controlar versiones y configuración, y Step Functions lo lanza con integración `.sync`. | Se paga por vCPU-hora y GB-hora. Pide más configuración. |
| Databricks | Notebooks, jobs, Unity Catalog y Delta: una plataforma completa de datos y ML. | Se pagan DBUs más la infraestructura de AWS. Suma otro proveedor y otro catálogo. |

Métricas de la comparación: duración, tiempo de arranque, costo por corrida, esfuerzo de configuración y operación, e integración con el catálogo y con Step Functions. La decisión queda registrada en un ADR.

## 4. Landing zone mínima

### 4.1 Por qué sin Control Tower por ahora

- Control Tower no cobra por sí mismo, pero activa servicios que sí cobran: AWS Config, CloudTrail, S3 y SNS. AWS advierte que las cargas efímeras en cuentas gobernadas suben el costo de AWS Config, y este laboratorio es efímero por diseño.
- En su configuración típica crea cuentas compartidas adicionales. Las cuentas no son desechables: cerrarlas tiene un cupo limitado y un periodo de 90 días.
- Si la cuenta está en el plan gratuito, configurar Control Tower la pasa a plan de pago y hace vencer los créditos.
- Los conceptos (OUs, SCPs, Identity Center, logs centralizados, presupuestos) se aprenden igual construyéndolos con Terraform. Control Tower se puede evaluar después como ejercicio aparte; desde la versión 4.0 de la landing zone, la integración con AWS Config es opcional.

### 4.2 Estructura

```text
Organización (todas las funciones)
├── Cuenta de administración (la actual)
│     Organizations · Identity Center · facturación consolidada · budgets
│     CloudTrail de organización · estado de Terraform (bootstrap)
└── OU Workloads
      └── hydrosim-lab        todo el laboratorio; se vacía al final de cada ciclo
```

- La cuenta de administración no ejecuta cargas nuevas, porque las SCP no se le aplican.
- Si más adelante hace falta ensayar la promoción entre ambientes, se agrega una segunda cuenta (`hydrosim-prod`).
- Organizations, Identity Center y las SCP no tienen costo. La primera copia de los eventos de administración de CloudTrail tampoco; solo se paga su almacenamiento en S3.

### 4.3 Accesos

Los accesos usan la instancia de organización de IAM Identity Center. La instancia de cuenta no permite dar acceso a cuentas AWS.

| Permission set | Para | Cuenta | Base |
| --- | --- | --- | --- |
| `OrgAdmin` | Usuario | Administración | `AdministratorAccess`, para uso puntual |
| `LabAdmin` | Usuario | `hydrosim-lab` | `AdministratorAccess` |
| `LabReadOnly` | Revisor (asistente) | `hydrosim-lab` | `ReadOnlyAccess` más deny explícito a `secretsmanager:GetSecretValue`, `ssm:GetParameter*` y `kms:Decrypt` |
| `BillingReadOnly` | Revisor (asistente) | Administración | `AWSBillingReadOnlyAccess` |

Reglas:

- El revisor es un usuario aparte en Identity Center y solo tiene los permission sets de lectura. Si se usara el mismo usuario del administrador, el token SSO guardado en la máquina también permitiría obtener el rol de administración.
- El usuario inicia la sesión del revisor (`aws sso login`) en el navegador. No se crean access keys ni se guardan credenciales, IDs de cuenta o URLs de SSO en el repositorio.
- Los permission sets del revisor usan sesiones cortas, de 1 a 4 horas.
- Mientras el asistente trabaja, la sesión de administración queda cerrada (`aws sso logout`). Además, la configuración de Claude Code bloquea `terraform apply` y `terraform destroy`.
- Con estos permisos, el revisor puede verificar la identidad, inventariar recursos por tag, correr `terraform plan -lock=false`, revisar logs y ejecuciones y consultar costos. Cada llamada a la API de Cost Explorer cuesta USD 0,01.
- `ReadOnlyAccess` permite leer contenido, por ejemplo objetos de S3 o ítems de DynamoDB. Es aceptable porque el laboratorio no tiene datos sensibles. Si eso cambia, se usa `ViewOnlyAccess`.

### 4.4 Guardrails (SCP en la OU Workloads)

| Control | Motivo |
| --- | --- |
| Solo `us-east-1`, salvo los servicios globales | Evitar recursos olvidados en otras regiones. |
| Impedir que la cuenta salga de la organización | Mantener los controles. |
| Impedir apagar o borrar CloudTrail | Conservar la auditoría. |
| Bloquear Redshift provisionado | El laboratorio usa Redshift Serverless. |
| Lista corta de tipos de instancia EC2 permitidos | Evitar instancias grandes por error. |
| Bloquear el usuario root de la cuenta miembro, o eliminar sus credenciales con la gestión centralizada de root | Buena práctica de seguridad. |

Los guardrails se prueban solo con operaciones que no crean recursos: `aws ec2 run-instances --dry-run` con un tipo prohibido y llamadas de lectura en otra región. Nunca se prueban creando recursos caros.

### 4.5 Costos y alertas

- AWS Budgets: un presupuesto mensual por cuenta con alertas al 50 %, 80 % y 100 %. Las alertas no tienen costo.
- Cost Anomaly Detection, que tampoco tiene costo.
- Redshift Serverless: capacidad base de 4 RPU y un límite de RPU-horas.
- EMR Serverless: capacidad máxima y apagado automático. Sin capacidad pre-inicializada, salvo para medir el tiempo de arranque.
- Glue: timeout y número máximo de workers en cada job.
- Todos los recursos llevan el tag `Project=hydrosim-cloud`, más un tag `Cycle` con el identificador del ciclo.

### 4.6 Puesta en marcha

1. **Usuario:** revisar en Billing and Cost Management el plan de la cuenta y el saldo de créditos. En el plan gratuito, crear o unirse a una organización hace vencer los créditos de inmediato. Pasar a plan de pago manualmente los conserva; la documentación no aclara qué pasa si después se crea la organización. Si queda un saldo relevante, conviene gastarlo antes.
2. **Usuario:** activar MFA en el usuario root y crear un budget con alertas en la cuenta actual.
3. **Asistente:** preparar `infra/organization/` y una guía de los pasos que no se hagan con Terraform.
4. **Usuario:** crear la organización, habilitar Identity Center (instancia de organización) y crear la OU y la cuenta `hydrosim-lab`, que necesita un correo único.
5. **Usuario:** crear los permission sets, el usuario revisor y las asignaciones. Después, configurar los perfiles locales con `aws configure sso`.
6. **Asistente, con el perfil de solo lectura:** verificar la identidad, la estructura, las asignaciones y las SCP.
7. **Usuario:** aplicar las SCP y probarlas con `--dry-run`.

## 5. Ciclos efímeros

### 5.1 Capas

| Capa | Contenido | Vida |
| --- | --- | --- |
| Landing zone | Organización, accesos, SCP y budgets | Permanente |
| Persistente | Bucket de estado (bootstrap) y, si se decide, datos semilla en S3 | Permanente; cuesta centavos al mes |
| Efímera | Red, buckets del ciclo, Glue, EMR Serverless, Redshift Serverless, DMS o Kinesis, API, Step Functions y EC2 | Se destruye al final de cada ciclo |

Hay un cambio pendiente. Hoy, [infra/environments/dev/main.tf](../infra/environments/dev/main.tf) declara `prevent_destroy` y `force_destroy = false` en el bucket de artefactos, y `prevent_destroy` en la tabla de DynamoDB. Con eso, `terraform destroy` falla. Los recursos efímeros tienen que poder destruirse, y lo que deba sobrevivir pasa a la capa persistente.

Estructura propuesta:

```text
infra/
  bootstrap/            existe: bucket de estado
  organization/         nuevo: organización, OU, cuenta, Identity Center, SCP, budgets
  environments/dev/
    persistent/         nuevo: lo que sobrevive entre ciclos
    ephemeral/          lo que hoy está en dev, más red, datos y motores
```

### 5.2 Guía de un ciclo

| Momento | Actividad |
| --- | --- |
| Antes, sin costo | Definir el objetivo, los criterios de éxito y el costo estimado del ciclo. Confirmar que el on-prem está listo. |
| Día 1 | El usuario revisa el `terraform plan` y aplica. Se verifica con el perfil de lectura y se hace la carga histórica. |
| Día 2 | Se trabaja en el objetivo del ciclo, se toman mediciones y se revisa el costo del día 1. |
| Día 3 | Validación, bitácora del ciclo, `terraform destroy` y búsqueda de residuos por tag. |
| Día siguiente | Comparar en Cost Explorer el costo real con el estimado; sus datos tardan hasta un día en aparecer. |

La bitácora de cada ciclo va en `docs/ciclos/`, con resultados agregados, costo real y lecciones aprendidas.

### 5.3 Hoja de ruta

| Etapa | Dónde | Contenido |
| --- | --- | --- |
| M0 | PC Windows, sin costo en AWS | Construir el on-prem: Docker Compose, carpeta SMB, HEC-RAS, tareas programadas y generador de datos. |
| M1 | Documento | Evaluación: inventario, dependencias, volúmenes, tasa de cambio, estrategia 7R y criterios de éxito. |
| M2 | Cuenta de administración | Landing zone mínima (sección 4). |
| Ciclo 1 | `hydrosim-lab` | Carga histórica, Glue de raw a silver y a gold, Athena y validación. |
| Ciclo 2 | `hydrosim-lab` | Redshift como capa curada, app en la nube y escenarios alimentados desde Redshift. |
| Ciclo 3 | `hydrosim-lab` | CDC y ensayo de corte con plan de vuelta atrás. |
| Ciclo 4 | `hydrosim-lab` | Comparación entre Glue, EMR Serverless y Databricks. |
| Ciclo 5 | `hydrosim-lab` | Ensayo completo desde cero, cronometrado. |

### 5.4 Costo estimado por ciclo

Precios públicos de AWS para `us-east-1`, bajo demanda, consultados el 2026-10-24. Son estimaciones y se recalculan antes de cada ciclo.

| Concepto | Supuesto | USD |
| --- | --- | --- |
| Redshift Serverless | 4 RPU × 6 h activas × 0,375 | ~9,0 |
| Glue | 2 DPU × 5 h × 0,44 (en Glue 6.0+ la DPU-hora cuesta 0,308) | ~4,4 |
| EMR Serverless | Unas 10 corridas pequeñas (0,052624 por vCPU-hora; 0,0057785 por GB-hora) | ~1–2 |
| EC2 Windows | t3.large × 8 h × 0,1108 | ~0,9 |
| Endpoints de VPC para SSM | 3 × 72 h × 0,01 | ~2,2 |
| Resto | S3, Lambda, Step Functions, DynamoDB y logs | ~1 |
| **Ciclo base** | | **~19** |
| Variante Debezium → Kinesis on-demand | 72 h × 0,04, más datos | +2,9 |
| Variante DMS por VPN | VPN: 72 h × 0,05. DMS t3.medium: 72 h × 0,0745 | +9,0 |

- Con dos o tres ciclos al mes, el gasto queda entre USD 40 y 85.
- Si la cuenta nunca ha usado Redshift Serverless, la prueba gratuita da USD 300 durante 90 días.
- El riesgo principal es que Redshift Serverless quede activo sin parar: 72 h a 4 RPU son unos USD 108. Por eso se fija el límite de RPU-horas.
- El NAT Gateway (unos 0,045 por hora más 0,045 por GB) solo se usa si un ciclo lo necesita.
- Databricks no está incluido; su costo se estima antes del ciclo 4.

## 6. Estrategia por componente (7R)

| Componente on-prem | Estrategia | Destino |
| --- | --- | --- |
| App de escenarios | Refactor | API Gateway, Lambda, Step Functions y DynamoDB, ya prototipados en `infra/environments/dev` |
| Escenarios en PostgreSQL | Refactor | DynamoDB |
| Telemetría e histórico | Replatform | S3, Iceberg y Redshift Serverless |
| Carpeta de modelos | Rehost de datos | S3 |
| Jobs programados | Refactor | EventBridge Scheduler, Step Functions y Glue |
| Estación HEC-RAS | Rehost | EC2 Windows con SSM, según el plan inicial |

## 7. Validación por ciclo

- Conteos de filas y checksums entre origen y destino, y cuadre de totales por estación y por día.
- Métricas por etapa: duración, volumen y costo.
- Desde el ciclo 2, el recorrido completo de un escenario con datos de la capa curada.
- Destrucción verificada: ningún recurso con el tag del proyecto en la cuenta del laboratorio, y el costo diario de vuelta a centavos.

## 8. Riesgos

| Riesgo | Mitigación |
| --- | --- |
| Recursos encendidos después del ciclo | Budgets, Cost Anomaly Detection, búsqueda por tag al cerrar y límites por servicio. |
| Perder los créditos del Free Tier | Revisar el saldo antes de crear la organización. |
| Acceso de revisión con más permisos de los previstos | Usuario aparte, deny explícitos, sesiones cortas y reglas en Claude Code. |
| VPN no viable desde casa | Debezium → Kinesis como camino por defecto. |
| Costo de Databricks | Estimarlo antes del ciclo 4 y usar cómputo acotado. |
| PC Windows sin recursos suficientes | Verificar RAM y disco, y reducir el volumen de datos si hace falta. |
| Recursos de otros proyectos en la cuenta actual, que pasa a ser la de administración | No desplegar nada nuevo ahí y moverlos a cuentas miembro cuando se pueda. |

## 9. Pendientes

- Saldo de créditos y momento de crear la organización.
- Correo para la cuenta `hydrosim-lab`.
- RAM y disco del PC Windows, y si el proveedor de internet usa CGNAT.
- Datos sintéticos o públicos para la telemetría.
- Tipo de acceso a Databricks (prueba, Free Edition o cuenta de pago) y su costo.
- ADRs: estructura de cuentas, landing zone sin Control Tower, formato de tablas y camino de CDC.

## 10. Siguiente paso

Preparar `infra/organization/` y la guía de puesta en marcha. No se ejecuta `apply` sin revisar el plan y confirmar el costo. Los pasos que crean o cambian recursos los ejecuta el usuario.

## Fuentes

- [Planes del AWS Free Tier](https://docs.aws.amazon.com/awsaccountbilling/latest/aboutv2/free-tier-plans.html), [términos](https://aws.amazon.com/free/terms/) y [preguntas frecuentes](https://aws.amazon.com/free/faqs/).
- [Acceso a cuentas AWS con IAM Identity Center](https://docs.aws.amazon.com/singlesignon/latest/userguide/manage-your-accounts.html) y [uso de varias instancias](https://aws.amazon.com/blogs/security/how-to-use-multiple-instances-of-aws-iam-identity-center/).
- [Precios de AWS Control Tower](https://docs.aws.amazon.com/controltower/latest/userguide/pricing.html) y [guía de la landing zone 4.0](https://docs.aws.amazon.com/controltower/latest/userguide/landing-zone-v4-migration-guide.html).
- [Precios de AWS Budgets](https://aws.amazon.com/aws-cost-management/aws-budgets/pricing/).
- [Facturación de Redshift Serverless](https://docs.aws.amazon.com/redshift/latest/mgmt/serverless-billing.html) y [prueba gratuita](https://aws.amazon.com/redshift/free-trial/).
- [Precios de Amazon VPC](https://aws.amazon.com/vpc/pricing/) y [archivos públicos de precios de AWS](https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/index.json) (Glue, Redshift, VPC, DMS, EMR, Kinesis y EC2 Windows).
