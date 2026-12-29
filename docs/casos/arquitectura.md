# Solutions Architect – Professional · SAP-C03

Practica con un único origen simulado. Dos estaciones son series de telemetría, sin separación por institución. Los pesos son los de la [guía de AWS SAP-C03](https://docs.aws.amazon.com/aws-certification/latest/solutions-architect-professional-03/solutions-architect-professional-03.html). AWS [cambió la estructura de SAP-C02 a SAP-C03](https://docs.aws.amazon.com/aws-certification/latest/solutions-architect-professional-03/sap-03-comparison.html) el 17 de noviembre de 2026. Estos casos son ejercicios originales sobre tareas seleccionadas.

## 1. Diseño e implementación en la nube · 25 % · Tareas 1.3, 1.4 y 1.5

**Caso.** Un PC doméstico entrega un histórico diario. Puede iniciar tráfico HTTPS saliente, pero no aceptar conexiones. La API y el motor de escenarios pueden estar apagados durante el envío. ¿Necesita una VPC y una VPN para el primer experimento?

**Elegiría S3 por HTTPS con una sesión temporal.** El archivo local sobrevive al corte de red. El cliente verifica el propietario, condiciona la escritura a que no exista el objeto y coteja longitud y SHA-256. El bucket es privado, aunque se alcance el servicio por su dirección pública. La API recibe después parámetros pequeños. Enviar el histórico en el cuerpo de una solicitud de escenario acoplaría el traslado al estado de la API y a sus límites de tamaño.

**Qué cambia la decisión.** Si un proceso de AWS debe leer directamente PostgreSQL local por IP privada, evaluaría Site-to-Site VPN. Si el tráfico estable exige capacidad predecible y hay presupuesto para circuitos redundantes, compararía Direct Connect y cifrado adicional. Para muchas redes y aislamiento por dominio, estudiaría Transit Gateway con tablas de rutas separadas. Esta ampliación requiere comprobar el equipo local, CIDR sin solapes, rutas de vuelta, redundancia, DNS y reglas de acceso. Para llegar a S3 por direcciones privadas desde on-prem se puede usar un endpoint de interfaz sobre VPN o Direct Connect. Un endpoint gateway de S3 por sí solo no extiende la red hasta el PC.

**Prueba.** Ejecuta `python3 -m unittest discover -s tests -p test_transfer.py -v`. Explica por qué un HTTP 412 solo se acepta al verificar el objeto y un 403 exige revisar acceso. Traza el recorrido y sus puntos de fallo. En la variante privada verifica también la resolución DNS desde ambos lados y el cambio de túnel. El prototipo no configura esos túneles.

Consulta las [opciones híbridas de VPC](https://docs.aws.amazon.com/whitepapers/latest/aws-vpc-connectivity-options/network-to-amazon-vpc-connectivity-options.html), [PrivateLink para S3](https://docs.aws.amazon.com/AmazonS3/latest/userguide/privatelink-interface-endpoints.html) y las [escrituras condicionales de S3](https://docs.aws.amazon.com/AmazonS3/latest/userguide/conditional-writes.html).

## 2. Seguridad, cumplimiento y gobierno · 25 % · Tareas 2.1 a 2.5

**Caso.** El operador entrega archivos. El equipo de analítica necesita leer el histórico y sobrescribir agregados. Un modelo explica hallazgos. ¿Deberían compartir una clave que permita modificar todo el bucket?

**Elegiría identidades separadas.** El operador obtiene credenciales temporales. Para el prefijo de origen necesita `s3:PutObject` y `s3:GetObject` para comprobar metadatos. El permiso de lectura también permite descargar el contenido. Glue lee la entrada y escribe bajo sus prefijos de salida. El rol de inferencia solo debe invocar el modelo autorizado. El programa filtra las métricas antes de transmitir. Una política de solo lectura global abriría demasiados datos y tampoco permitiría las escrituras necesarias.

**Qué cambia la decisión.** Si la separación entre instituciones vuelve a ser contractual, evaluar cuentas y claves distintas, acceso entre cuentas con políticas explícitas, comprobación de pertenencia en cada escenario y gobierno de tablas con Lake Formation. El campo `station_id` jamás es prueba de identidad. Adoptaría SSE-KMS con claves administradas por el cliente ante exigencias de control, revocación o auditoría de claves. Haría falta revisar permisos KMS para leer los checksums. El bucket actual usa SSE-S3. Antes de permitir documentos en el modelo revisaría residencia, clasificación y trazabilidad.

**Prueba.** En [el rol del job](../../infra/environments/dev/analytics.tf), encuentra qué impide borrar el origen. Compara el alcance con [el cliente de transferencia](../../hydrosim/transfer.py). Escribe una matriz con tres acciones que deben fallar para cada identidad y comprueba por separado cualquier permiso adicional concedido fuera del proyecto. Revisa las [prácticas de IAM](https://docs.aws.amazon.com/IAM/latest/UserGuide/best-practices.html) y los requisitos de [HeadObject](https://docs.aws.amazon.com/AmazonS3/latest/API/API_HeadObject.html).

## 3. Optimización de costos · 15 % · Tareas 3.1 a 3.4

**Caso.** Quieres dominar Airflow, pero el laboratorio solo procesa un lote cada varios días. Primero dispones de cuatro horas para observar el entorno Small. ¿Lo dejarías activo hasta el siguiente ensayo o pasarías a una ejecución bajo demanda? ¿Qué debe permanecer idéntico para que la comparación sea justa?

**Elegiría probar Small, retirarlo y después evaluar MWAA Serverless.** El DAG de Python muestra las dependencias y la verificación en Airflow. Tras guardar el informe y confirmar la retirada, un flujo YAML inicia el mismo job de Glue sobre los mismos bytes. En Serverless la verificación se realiza fuera del flujo. Hay que medir también ese trabajo. Con las [tarifas y supuestos del ejercicio](../laboratorio.md), la primera fase cuesta unos 2,18 USD y la segunda 0,24 USD antes de red y almacenamiento. Conservar el entorno entre jornadas implica pagar tiempo ocioso.

**Qué cambia la decisión.** Si necesitas operadores, código Python o conectividad que no puedas reproducir en la modalidad gestionada por tarea, valora el costo de adaptar esas dependencias antes de migrar. Si compartes un entorno existente entre muchos DAG, calcula el costo marginal y el costo asignado por carga. Si solo necesitas un job manual, Glue directo evita las dos capas de orquestación.

**Prueba.** En Presupuesto cambia las horas de Small de 4 a 24 sin tocar la duración de la tarea. Explica por qué cambia solo la primera fase. Reduce la tarea de 60 a 10 segundos y verifica el mínimo de facturación. Sigue el [ensayo de migración](../airflow.md). Una alerta de [AWS Budgets](https://docs.aws.amazon.com/cost-management/latest/userguide/budgets-managing-costs.html) puede llegar después de la jornada.

## 4. Resiliencia, migración y continuidad · 15 % · Tareas 4.1 a 4.3

**Caso.** El proceso se interrumpe después de escribir silver. El PC conserva el histórico. Se puede tolerar una hora sin informe y no se admite publicar un lote incompleto. ¿Reprocesar o replicar a otra región?

**Elegiría reprocesar el lote inmutable.** Suspender consumidores, recuperar el archivo correcto, comprobar su huella y volver a ejecutar un único escritor. Publicar solo tras éxito, informe del intento y conciliación. Mantener el origen como referencia hasta verificar el corte. Copiar un conjunto incompleto a otra región no arregla el error lógico. Este diseño presupone que el archivo sigue disponible y la repetición cabe en la ventana.

**Qué cambia la decisión.** Si una caída regional debe resolverse en minutos o se perderían escrituras únicas, modelaría replicación, copias restaurables y espera en caliente con pruebas de conmutación. Para lectores concurrentes, escribir prefijos por intento y cambiar un puntero de publicación de forma condicional. Para una base en mutación durante la migración evaluaría carga completa más CDC, ensayando el retraso, la congelación de escrituras y la reconciliación antes de cambiar el origen de verdad.

**Prueba.** Ejecuta `python3 -m unittest discover -s tests -p test_spark.py -k unstable -v`. Identifica por qué no se publica un informe tras el fallo. Cronometra la repetición de un lote de 365 días y compara la duración total con el objetivo de recuperación. El tiempo del cálculo local por sí solo no prueba el RTO de AWS. Consulta las [estrategias de recuperación](https://docs.aws.amazon.com/whitepapers/latest/disaster-recovery-workloads-on-aws/disaster-recovery-options-in-the-cloud.html).

## 5. Excelencia operativa y automatización · 20 % · Tareas 5.1 a 5.4

**Caso.** Se desea repetir exactamente el mismo análisis tras cada cambio. El equipo usa Terraform y tiene dos tipos de procesos, escenarios individuales y cargas con calendarios. ¿Conviene unificar todo en Airflow?

**Elegiría dos contratos y un único job de datos.** Dejaría en Step Functions el flujo corto por `scenario_id`. Iniciaría Glue de forma manual para el laboratorio. Para automatizar una secuencia pequeña dentro de AWS evaluaría [Step Functions con Glue](https://docs.aws.amazon.com/step-functions/latest/dg/connect-glue.html). La automatización de pruebas puede validar planes simulados y paridad sin crear entornos. Ejecutar Airflow para cada solicitud incorporaría un entorno adicional sin aprovechar sus dependencias por fecha.

**Qué cambia la decisión.** Si el mismo equipo ya opera DAG, dependencias externas, ventanas de tiempo y reprocesos, añadiría MWAA para coordinar el trabajo analítico y verificar su salida. El [DAG incluido](../../dags/hydrosim_glue.py) parte de un lanzamiento manual. Una ejecución de Glue exitosa con agregados distintos aún debe fallar la conciliación.

**Prueba.** Ejecuta el [ejercicio de Airflow](../spark.md). Cambia la huella esperada en una prueba aislada. Comprueba que no se promueve el lote. Con los resultados de la [CI](../../.github/workflows/ci.yml), documenta qué problemas solo se verán en una prueba de integración en cuenta, como permisos efectivos y cuotas.
