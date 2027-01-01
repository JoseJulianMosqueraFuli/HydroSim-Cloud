# HydroSim Cloud

Laboratorio de migración híbrida, analítica, ML e IA generativa en AWS. Un PC simula el origen de telemetría. Las mismas lecturas pasan por Python, SQLite o Spark, se pueden repetir con Kafka y alimentan una simulación horaria. **Usa solo datos sintéticos.** El balance de agua es un ejercicio didáctico. HEC-RAS sigue sin configurar.

## Empezar en local

Con Python 3.11 o superior, desde la raíz y sin dependencias externas, inicia la consola. En Windows puedes usar `py -3.11` en lugar de `python3`.

```sh
python3 -m hydrosim.api
```

Abre [la consola local](http://127.0.0.1:8080). No necesita credenciales ni llama a AWS.

1. Pulsa **Crear muestra** o importa un JSONL de [PostgreSQL](docs/onprem.md) o [Kafka](docs/kafka.md). Comprueba cuántas lecturas se aceptan, cuántas se rechazan y si SQLite y Python coinciden en cada agregado diario.
2. En la muestra de 14 días selecciona `st-01` y el 14 de enero. Pulsa **Comparar 24 horas**. Con las salidas iniciales de 24 y 32 m³/s, los volúmenes finales son 600.000 y 17.520 m³. Cambia la capacidad o la salida y revisa el vertido, el déficit y el error de balance. Los enlaces JSON incluyen el detalle horario.
3. Abre **Datos, ML y presupuesto** para comparar modelos y explorar costos. En **Casos AWS** busca, por ejemplo, «MWAA Small o Serverless». La búsqueda local devuelve fragmentos de las guías y su ubicación.

La [API](hydrosim/api.py) escucha por defecto en `127.0.0.1:8080`, sin autenticación local. Mantenla en loopback. El [laboratorio](hydrosim/workspace.py) muestra las últimas 25 ejecuciones de `data/lab` y guarda los escenarios en `data/scenarios.sqlite3`. Puedes cambiar las rutas con `HYDROSIM_LAB_ROOT` y `HYDROSIM_DB_PATH`. Para detener el servidor pulsa Ctrl+C.

### Trabajar desde la terminal

```sh
python3 -m hydrosim.lab run
python3 -m hydrosim.advisor 'MWAA Small o Serverless' --exam SAP-C03
python3 scripts/estudio.py
```

- Abre el archivo que indica `dashboard` en la primera salida. Cambia de estación para comparar el error de dos modelos. Explora las decisiones de arquitectura y el efecto de mantener los servicios encendidos.
- Abre `data/lab/estudio.html` para practicar con **24 casos originales**. Escribe tu decisión, revela la explicación y marca qué repasar. Las notas de estudio duran hasta recargar o cerrar la página.
- La muestra de 14 días contiene 676 entradas, 672 eventos válidos únicos, un duplicado, tres rechazos y 28 agregados diarios. `raw` apunta al archivo de origen. `output` contiene los datos procesados, el escenario, el informe y las métricas de esa ejecución. Repetir genera otra carpeta y reutiliza el mismo origen.

La [guía del laboratorio](docs/laboratorio.md) reúne el contrato de datos, las cinco jornadas de práctica, el diagrama, la comparación de costos, los ensayos de fallos y las preguntas de los seis pilares de Well-Architected.

## Elegir una ruta

| Quiero practicar | Punto de entrada | Alcance |
| --- | --- | --- |
| Conectividad y migración | [Arquitectura](docs/casos/arquitectura.md), [PostgreSQL](docs/onprem.md) y [transferencia a S3](docs/spark.md) | Extracción completa e incremental, cliente de API con IAM, envío HTTPS explícito e integridad. VPN y Direct Connect son variantes de diseño. |
| Ingeniería de datos | [Casos de datos](docs/casos/datos.md), [Spark](docs/spark.md), [Glue y MWAA Serverless](docs/cloud-run.md) y [Kafka](docs/kafka.md) | SQL local, job PySpark reutilizable, ejecución opcional y conciliación. EMR Serverless requiere una aplicación existente. |
| Automatización y operación | [Casos de DevOps](docs/casos/devops.md), [Terraform](infra/README.md) y [GitHub Actions con OIDC](docs/despliegue.md) | CI de integraciones, plan de infraestructura y aprobación manual de altas y retiradas. |
| Aprendizaje automático | [Casos de ML](docs/casos/ml.md) | Regresión frente a persistencia, separación temporal, error por estación y cambios de distribución. |
| IA generativa | [Casos de GenAI](docs/casos/genai.md), [buscador](hydrosim/advisor.py) y [evaluación de Bedrock](docs/ia.md) | Solo `--model-id` solicita inferencia. El informe usa métricas agregadas y el buscador usa términos y extractos de los casos. |

Para empezar en AWS elegiría **S3 y Glue bajo demanda**. Añade MWAA si necesitas coordinar DAG, y Kafka si necesitas consumidores independientes con repetición. Son decisiones distintas. Para [practicar con Airflow](docs/airflow.md), levanta MWAA Small en su configuración aislada, guarda la evidencia y retira el entorno antes de pasar a MWAA Serverless. Kafka se prueba por separado. El proyecto no crea MSK.

## Enviar un escenario a la API

Desde otra terminal prueba el [cliente](hydrosim/bridge.py) con el [ejemplo de cuatro horas](examples/reservoir.json). También acepta el archivo `reservoir.json` generado por el laboratorio. Sin `--execute` calcula la referencia sin hacer peticiones. Al ejecutar envía una vez, consulta el estado y compara entrada y resultado con la referencia.

```sh
python3 -m hydrosim.bridge --input examples/reservoir.json --local-port 8080 --execute
```

Para preparar la variante de AWS, toma el identificador de `api_base_url` del Terraform de dev. Usa una sesión temporal de la cuenta prevista con permisos para consultar la identidad, leer esa HTTP API e invocar sus rutas POST y GET de escenarios. Con los valores reales, revisa el plan antes de agregar `--execute`, que puede generar cargos. El cliente valida cuenta y endpoint y firma con SigV4.

```sh
python3 -m hydrosim.bridge --input examples/reservoir.json \
  --api-id "$API_ID" --region "$AWS_REGION" --expected-owner "$OWNER"
```

Para probar el motor de transporte `demo` con curl, sustituye `EJECUCION` por el último componente de `output` e `ID` por el `scenario_id` devuelto.

```sh
curl http://127.0.0.1:8080/health
curl -X POST http://127.0.0.1:8080/scenarios \
  -H 'Content-Type: application/json' \
  --data @data/lab/runs/EJECUCION/scenario.json
curl http://127.0.0.1:8080/scenarios/ID
```

## Pruebas y AWS

```sh
python3 -m unittest discover -s tests -v
```

La suite base funciona sin cuenta ni paquetes externos. En cada pull request y push a `main`, [GitHub Actions](.github/workflows/ci.yml) ejecuta también las pruebas de PostgreSQL, los planes simulados de Terraform y cuatro integraciones aisladas. Las pruebas opcionales de la suite base son obligatorias en su trabajo de integración correspondiente. El [ejecutor](scripts/integration.py) falla si la selección está vacía o si alguna prueba se omite.

| Trabajo | Entorno | Qué verifica |
| --- | --- | --- |
| [Kafka](docs/kafka.md) | Python 3.11 y un broker efímero con Docker Compose | Publicación y dos lecturas del mismo lote. Compara los bytes y el informe con la ruta directa. |
| [Spark](docs/spark.md) | Python 3.11 y Java 17 | Escritura y lectura de Parquet con PySpark local. Contrasta los registros, la cuarentena y los agregados con Python. |
| [Airflow](docs/spark.md) | Python 3.12 y Airflow 3.2.1 | Carga del DAG, control de destino, espera y verificación del informe con clientes S3 y Glue simulados. |
| [Serverless](docs/mwaa-serverless.md) | Python 3.12 y Airflow 3.0.6 | Carga del YAML con DAG Factory e invocación del operador de Glue con un cliente simulado. |

Cada guía muestra cómo reproducir el trabajo localmente. Las dos variantes de Airflow usan dependencias separadas. La CI funciona sin credenciales de AWS y sin aprovisionar MWAA. Para las integraciones de pago instala el extra `python3 -m pip install '.[aws]'` en un entorno virtual y revisa cuenta, región, permisos y gasto antes de utilizarlas.

## Despliegue manual en AWS

Tras la [configuración inicial de OIDC y del estado](docs/despliegue.md), abre [AWS · Terraform](https://github.com/JoseJulianMosqueraFuli/HydroSim-Cloud/actions/workflows/deploy.yml) en `main` y empieza por `plan`. Para `apply` y `destroy` con cambios, revisa el resumen y aprueba el ambiente en GitHub. Un push nunca despliega.

El [entorno dev](infra/README.md) incluye API Gateway HTTP con IAM, Lambda, Step Functions, DynamoDB y S3. Glue y las alertas de presupuesto son opcionales. Retira `mwaa-lab` antes de cerrar `dev`. El cierre de `dev` conserva el bucket, la tabla y el presupuesto configurado. Trabajamos con un objetivo de **200 USD al mes** y 10 a 20 USD por práctica de un día. El gasto depende del uso y de lo que siga aprovisionado al terminar.

El [plan inicial](docs/plan-inicial.md) conserva el contexto del motor hidráulico, Redshift y los futuros workers. La guía del laboratorio recoge el alcance y el presupuesto actuales.
