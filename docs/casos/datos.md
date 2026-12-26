# Data Engineer – Associate · DEA-C01

Cuatro decisiones de HydroSim para practicar con la [guía oficial DEA-C01](https://docs.aws.amazon.com/aws-certification/latest/data-engineer-associate-01.html).
Los pesos corresponden al contenido puntuable. Los casos son originales y cubren tareas seleccionadas. Antes de leer cada decisión, identifica el requisito decisivo y la métrica que usarías para defender tu elección.

Ejecuta las prácticas desde la raíz, sin credenciales. [El laboratorio local](../../hydrosim/lab.py), [el job de Spark y el DAG](../spark.md) y [la variante Kafka](../kafka.md) tienen código. Athena, el catálogo, Redshift, MSK y Lake Formation se plantean como extensiones.

## 1. Ingesta y transformación · 34 % · Tareas 1.1 y 1.2

**¿Cómo migrar archivos de una estación que solo se conecta al cierre del día?** Se exige conservar los bytes originales, repetir un lote tras una caída y probar la misma transformación PySpark en dos plataformas. El informe puede esperar hasta la mañana siguiente.

**Decisión.** Subir el archivo por HTTPS a S3 con una clave derivada del contenido y [escritura condicional](https://docs.aws.amazon.com/AmazonS3/latest/userguide/conditional-writes.html). Si la respuesta se pierde, [el emisor](../../hydrosim/transfer.py) comprueba el tamaño y la suma de verificación del objeto existente. Ejecutar [AWS Glue](https://docs.aws.amazon.com/glue/latest/dg/what-is-glue.html) bajo demanda para separar rechazos, eliminar duplicados y generar Parquet. El mismo código permite contrastar EMR Serverless. Para las primeras 676 líneas basta el cálculo local si se retira el requisito de Spark.

**Cuándo cambiar.** Mantener un broker para recibir un único archivo diario añade operación y la desconexión del origen sigue limitando la frescura. Si las estaciones se conectan continuamente, varios consumidores necesitan reproducir eventos y ya existe un ecosistema Kafka, evaluaría [Amazon MSK](https://docs.aws.amazon.com/msk/latest/developerguide/what-is-msk.html) y procesamiento continuo. Mediría el retraso del consumidor y el percentil 95 del tiempo desde la lectura hasta el dato disponible. La práctica Kafka actual reproduce un lote finito.

**Prueba.** Ejecuta `python3 -m hydrosim.lab run --days 14` dos veces. Deben coincidir `batch_id` y `gold_sha256`, con dos directorios de ejecución diferentes. Comprueba que las 676 líneas se distribuyen en 672 aceptadas, un duplicado y tres rechazos. La deduplicación se limita al lote.

## 2. Gestión de almacenes de datos · 26 % · Tareas 2.1 y 2.2

**¿Dónde consultar una vez por semana los máximos diarios de un tramo?** El analista quiere SQL sobre un lote conciliado, con libertad para elegir columnas. La API sigue consultando por `scenario_id`.

**Decisión.** Registrar en Glue Data Catalog una tabla externa para la ruta Parquet de gold del lote aprobado y consultarla con [Athena](https://docs.aws.amazon.com/athena/latest/ug/performance-tuning-data-optimization-techniques.html). Mantener los estados operativos en DynamoDB. Un escaneo de la tabla de escenarios no aporta las lecturas de las estaciones. Apuntar la tabla a todos los lotes juntos mezclaría periodos que pueden solaparse. Antes de consolidar el histórico habría que decidir cómo resolver esos solapamientos.

**Cuándo cambiar.** Cargar cada lote a un almacén adicional complica una consulta esporádica. Si decenas de paneles repiten las mismas uniones entre escenarios, estaciones y caudales, compararía [vistas materializadas de Redshift](https://docs.aws.amazon.com/redshift/latest/dg/materialized-view-overview.html). Mediría la latencia de consulta bajo concurrencia, el costo por consulta y la antigüedad del último refresco.

**Prueba.** Reproduce localmente la selección de columnas y filas. Para `rio-01` el 1 de enero se esperan 24 muestras y un máximo de 27,75 m³/s. En Athena, compara los bytes leídos para esa consulta y para la selección de todas las columnas.

```sh
python3 -c 'from hydrosim.analytics import synthetic, transform
for row in transform(synthetic()).gold:
    if row["reach"] == "rio-01" and row["day"] == "2026-01-01":
        print(row["samples"], row["max_flow_cms"])'
```

## 3. Operaciones y soporte · 22 % · Tareas 3.1, 3.3 y 3.4

**¿Puede publicarse un informe si Glue terminó en éxito pero el archivo corresponde a un intento anterior?** Un equipo que ya opera Airflow necesita bloquear la promoción del lote cuando cambia la referencia local o desaparece una parte de los datos.

**Decisión.** Usar el [DAG de MWAA](../../dags/hydrosim_glue.py). El sensor espera el estado de Glue y la última tarea comprueba lote, identificador del intento, conteos y huella de gold. Un estado `SUCCEEDED` solo cubre la ejecución de Glue. Si falla la conciliación, retener la publicación, revisar el informe y correlacionar el ID del job con [los logs de Glue](https://docs.aws.amazon.com/glue/latest/dg/monitor-continuous-logging.html). Evitar relanzamientos mientras exista un escritor activo.

**Cuándo cambiar.** Una instalación nueva de Airflow para una sola cadena breve añade operación. Si todo ocurre en AWS y el equipo ya usa Step Functions Standard, ampliaría el flujo con [Glue mediante `startJobRun.sync`](https://docs.aws.amazon.com/step-functions/latest/dg/connect-glue.html) y una tarea posterior de validación. El prototipo de escenarios aún no conecta estas dos etapas.

**Prueba.** Ejecuta `python3 -m unittest discover -s tests -p test_spark.py -k PublicationTests -v`. Deben pasar tres pruebas, incluida la ausencia de publicación si falla Parquet o cambia el origen. En el [entorno opcional Airflow](../spark.md) comprueba que un informe antiguo y otro con una huella distinta producen dos bloqueos. El objetivo es cero lotes incorrectos promovidos.

## 4. Seguridad y gobierno · 18 % · Tareas 4.2 y 4.3

**¿Qué acceso necesita cada participante para verificar la migración?** El operador local envía raw, el motor genera derivados y el orquestador valida informes. Una credencial compartida permitiría que un error del DAG modificara los originales.

**Decisión.** Separar identidades temporales y restringir los permisos por operación y prefijo. El emisor necesita escribir y verificar sus objetos. [El rol de Glue](../../infra/environments/dev/analytics.tf) puede leer el código y los originales, y reemplazar resultados en prefijos concretos. Para esta integración el orquestador solo necesita iniciar y consultar el job autorizado y leer informes. El [bucket de dev](../../infra/environments/dev/main.tf) exige transporte seguro y cifra los objetos. El cifrado por sí solo deja intactos los permisos de lectura.

**Cuándo cambiar.** IAM por prefijo basta si todos los lectores autorizados de un objeto pueden ver su contenido completo. Si dos instituciones deben consultar filas distintas del mismo Parquet a través de Athena, registraría la ubicación y usaría [filtros de Lake Formation](https://docs.aws.amazon.com/lake-formation/latest/dg/data-filtering.html). Antes habría que modelar la pertenencia de cada estación, retirar la lectura directa en S3 a esos consumidores y aislar sus resultados de consulta.

**Prueba.** En una copia limpia, ejecuta los planes de [Terraform con proveedor simulado](https://developer.hashicorp.com/terraform/language/tests/mocking). Revisa la política y predice dos resultados para el rol de Glue. Leer `analytics/raw/<batch_id>/events.jsonl` debe estar permitido y borrar ese original debe quedar denegado. Las pruebas de plan verifican los recursos y límites. La comprobación de permisos efectivos en una cuenta queda pendiente.

```sh
terraform -chdir=infra/environments/dev init -backend=false
terraform -chdir=infra/environments/dev test -filter=tests/analytics.tftest.hcl
```
