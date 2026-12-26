# DevOps Engineer – Professional · DOP-C02

Seis decisiones de HydroSim para practicar con la [guía oficial DOP-C02](https://docs.aws.amazon.com/aws-certification/latest/devops-engineer-professional-02/devops-engineer-professional-02.html). Los porcentajes corresponden al contenido puntuado de cada dominio. Los casos son originales y cubren una selección de tareas. Antes de leer la respuesta, elige una opción, define cómo comprobarías su eficacia y piensa qué cambio de requisito invertiría tu decisión.

Ejecuta los ejercicios desde la raíz. La [integración continua](../../.github/workflows/ci.yml) y el [prototipo de desarrollo](../../infra/environments/dev/main.tf) están en el repositorio. Las ampliaciones descritas en los casos requieren diseño y validación antes de desplegarse.

## 1. Automatización del ciclo de desarrollo · 22 % · Tareas 1.2 y 1.4

**¿Cómo publicar un cambio de Lambda que podría romper la recepción de escenarios?** La API tiene tráfico suficiente para observar fallos en unos minutos. Se exige limitar la exposición de una versión defectuosa y revertir automáticamente.

**Decisión.** Mantener las pruebas de contrato en cada cambio y añadir una fase de entrega independiente. Publicar una versión inmutable, dirigir la integración de API Gateway al alias de Lambda y usar [CodeDeploy Canary 10 % durante cinco minutos](https://docs.aws.amazon.com/codedeploy/latest/userguide/deployment-configurations.html). Asociar una alarma de errores de la versión nueva y configurar [reversión automática](https://docs.aws.amazon.com/codedeploy/latest/userguide/deployments-rollback-and-redeploy.html). Hoy la CI termina en la validación.

**Cuándo cambiar.** Actualizar todo el tráfico a la vez expone a todos los clientes al primer error. En un entorno desechable con una solicitud al día, preferiría probar explícitamente la versión candidata con escenarios sintéticos y cambiar el alias de una sola vez. Cinco minutos podrían transcurrir sin muestras.

**Ejercicio.** Ejecuta `python3 -m unittest discover -s tests -p 'test_aws_handler.py' -v`. Identifica las pruebas que impiden iniciar un flujo inválido o propagar parámetros al historial. En la futura entrega mide el total de invocaciones de la candidata, su proporción de errores y el tiempo hasta restaurar la versión sana.

## 2. Configuración e infraestructura como código · 17 % · Tarea 2.1

**¿Cómo revisar Glue y las alertas de costos sin crear recursos durante una solicitud de cambios?** El equipo ya administra el laboratorio con Terraform y quiere mantener sus opciones de pago desactivadas inicialmente.

**Decisión.** Conservar un único propietario de cada recurso. Combinar validación de sintaxis y esquema con [pruebas de plan con proveedores simulados](https://developer.hashicorp.com/terraform/language/tests/mocking). Contrastar la configuración predeterminada con la variante que activa Glue y define el correo. El proveedor simulado permite revisar el diseño sin credenciales. No prueba cuotas, permisos efectivos ni disponibilidad regional.

**Cuándo cambiar.** Añadir una segunda plantilla para administrar los mismos recursos crearía conflictos. Si una organización estandarizada en CloudFormation debe distribuir controles comunes a muchas cuentas y regiones, usaría [StackSets](https://docs.aws.amazon.com/AWSCloudFormation/latest/UserGuide/what-is-cfnstacksets.html) para esos controles con una frontera de propiedad explícita.

**Ejercicio.** En una copia limpia ejecuta estas comprobaciones. La inicialización descarga proveedores y deja desactivado el backend remoto.

```sh
terraform fmt -check -recursive infra
terraform -chdir=infra/environments/dev init -backend=false
terraform -chdir=infra/environments/dev validate
terraform -chdir=infra/environments/dev test
```

Comprueba que el plan base contiene cero trabajos Glue y cero presupuestos opcionales. Revisa por separado qué recursos añade cada opción.

## 3. Soluciones resilientes · 15 % · Tarea 3.3

**¿Cómo recuperar estados de escenarios sobrescritos por un error de aplicación?** Las escrituras erróneas comenzaron hace una hora. Los archivos originales siguen disponibles, pero los estados y marcas de tiempo son únicos.

**Decisión.** Antes de admitir datos irremplazables habilitaría [recuperación a un momento dado en DynamoDB](https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/Point-in-time-recovery.html). En el incidente aislaría al escritor defectuoso, restauraría en una tabla independiente al instante anterior al fallo y reconciliaría los cambios válidos posteriores por `scenario_id`. Verificaría índices, permisos y lectura de muestra antes de redirigir tráfico. El prototipo parte con recuperación desactivada. Activarla después del incidente no recupera el pasado.

**Cuándo cambiar.** [DynamoDB Global Tables](https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/GlobalTables.html) también replicaría escrituras erróneas. La elegiría como complemento si el riesgo prioritario fuese perder una región y hubiera que seguir escribiendo en otra.

**Ejercicio.** `python3 -m unittest discover -s tests -p 'test_service.py' -k survives -v` verifica persistencia al reabrir SQLite. En un ensayo de restauración real registra por separado la pérdida máxima de cambios válidos y el tiempo hasta que la API vuelve a funcionar. Compáralos con los objetivos de pérdida de datos y recuperación, RPO y RTO.

## 4. Monitorización y registros · 15 % · Tarea 4.2

**¿Por qué los clientes reciben HTTP 202 aunque fallan las ejecuciones?** La API acepta escenarios de HEC-RAS y el motor aún carece de configuración.

**Decisión.** Añadir una alarma en [CloudWatch para Step Functions](https://docs.aws.amazon.com/step-functions/latest/dg/procedure-cw-metrics.html) con la suma de `ExecutionsFailed` por máquina de estados. Para esta prueba, investigar cualquier fallo en cinco minutos. Correlacionar el historial con los registros del worker y DynamoDB por `scenario_id`. Las métricas pueden omitir o duplicar eventos. Para un conteo exacto, reconciliar estados terminales por identificador.

**Cuándo cambiar.** Medir solo errores HTTP oculta los fallos posteriores a la aceptación. Si se investiga quién modificó el flujo justo antes del incidente, consultaría [CloudTrail](https://docs.aws.amazon.com/step-functions/latest/dg/procedure-cloud-trail.html) para identificar el actor y la llamada de administración.

**Ejercicio.** `python3 -m unittest discover -s tests -p 'test_service.py' -k hecras -v` debe pasar precisamente porque observa un escenario en estado `FAILED`. Comprueba la causa en [el adaptador del motor](../../hydrosim/engine.py).

## 5. Respuesta a incidentes y eventos · 14 % · Tareas 5.1 y 5.3

**¿Cómo evitar que una ejecución agotada por falta de capacidad permanezca en cola indefinidamente?** El flujo Standard ya agotó los reintentos y la Lambda del worker nunca actualizó el escenario.

**Decisión.** Añadir una regla de [EventBridge para cambios de estado de Step Functions](https://docs.aws.amazon.com/step-functions/latest/dg/eventbridge-integration.html) filtrada por máquina y estados `FAILED`, `TIMED_OUT` o `ABORTED`. Un reconciliador comprobaría el estado actual de la ejecución y actualizaría DynamoDB de forma condicional, sin sobrescribir un éxito. Deduplicaría por ejecución e intento y revisaría periódicamente escenarios estancados porque los eventos pueden perderse o llegar fuera de orden.

**Cuándo cambiar.** Relanzar todo puede duplicar efectos. Tras corregir la capacidad, usaría [redrive](https://docs.aws.amazon.com/step-functions/latest/dg/redrive-executions.html) para una ejecución elegible si las tareas permiten repetición segura. Si el problema es una entrada inválida, corresponde corregirla y enviar una solicitud nueva. El worker actual carece de garantías de idempotencia para un motor externo.

**Ejercicio.** Inspecciona `RunWorker.Retry` en [Terraform](../../infra/environments/dev/main.tf). Clasifica una limitación de concurrencia y un error de configuración del motor. Solo la primera coincide con `Lambda.TooManyRequestsException`. En el diseño ampliado simula dos avisos idénticos y uno tardío tras un éxito. Espera una transición de fallo como máximo y cero éxitos sobrescritos.

## 6. Seguridad y cumplimiento · 17 % · Tareas 6.1 y 6.2

**¿Cómo permitir que un proceso local registre escenarios sin darle acceso directo a la tabla?** El cliente automatizado puede obtener credenciales temporales y firmar solicitudes.

**Decisión.** Mantener [autorización IAM en la HTTP API](https://docs.aws.amazon.com/apigateway/latest/developerguide/http-api-access-control-iam.html), firmar con SigV4 y limitar `execute-api:Invoke` al método y ruta necesarios. Separar el rol del cliente de los de API, worker y Step Functions. Un permiso de ruta por sí solo tampoco asegura que una institución únicamente lea sus propios escenarios. Para múltiples instituciones habría que verificar la pertenencia de cada recurso en la aplicación.

**Cuándo cambiar.** Un autorizador personalizado añade código para una identidad que IAM ya reconoce. Para un portal humano con un proveedor OIDC y permisos por ámbito, preferiría [autorización JWT](https://docs.aws.amazon.com/apigateway/latest/developerguide/http-api-jwt-authorizer.html) con emisor, audiencia y ámbitos por ruta.

**Ejercicio.** Revisa `authorization_type` y los permisos de ambos roles Lambda en Terraform. Propón tres pruebas para un entorno autorizado. Un POST firmado por el rol permitido debería iniciar un escenario, un POST sin firma debería quedar bloqueado y una lectura directa de DynamoDB con el rol del cliente también debería denegarse. La API local carece de autenticación y queda fuera de esa prueba.
