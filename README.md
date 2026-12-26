# HydroSim Cloud

Laboratorio de migración híbrida, analítica, ML e IA generativa en AWS. Un PC simula el origen de telemetría. Las mismas lecturas se procesan con Python o Spark, se pueden repetir con Kafka y alimentan un escenario de prueba. **Los datos y los resultados son sintéticos.** El motor `demo` verifica el flujo de datos. HEC-RAS sigue sin configurar.

## Empezar en local

Con Python 3.11 o superior, desde la raíz y sin dependencias externas, ejecuta ambos comandos. En Windows puedes usar `py -3.11` en lugar de `python3`.

```sh
python3 -m hydrosim.lab run
python3 scripts/estudio.py
```

- Abre el archivo que indica `dashboard` en la primera salida. Cambia de estación para comparar el error de dos modelos. Explora las decisiones de arquitectura y el efecto de mantener los servicios encendidos.
- Abre `data/lab/estudio.html` para practicar con **24 casos originales**. Escribe tu decisión, revela la explicación y marca qué repasar. Las notas de estudio duran hasta recargar o cerrar la página.
- La muestra de 14 días contiene 676 entradas, 672 eventos válidos únicos, un duplicado, tres rechazos y 28 agregados diarios. `raw` apunta al archivo de origen. `output` contiene los datos procesados, el escenario, el informe y las métricas de esa ejecución. Repetir genera otra carpeta y reutiliza el mismo origen.

La [guía del laboratorio](docs/laboratorio.md) reúne el contrato de datos, las cinco jornadas de práctica, el diagrama, la comparación de costos, los ensayos de fallos y las preguntas de los seis pilares de Well-Architected.

## Elegir una ruta

| Quiero practicar | Punto de entrada | Alcance |
| --- | --- | --- |
| Conectividad y migración | [Arquitectura](docs/casos/arquitectura.md) y [transferencia a S3](docs/spark.md) | Archivo local, envío HTTPS explícito, comprobación de propietario, integridad y reintentos. VPN y Direct Connect son variantes de diseño. |
| Ingeniería de datos | [Casos de datos](docs/casos/datos.md), [Spark](docs/spark.md) y [Kafka](docs/kafka.md) | Job PySpark reutilizable, Glue opcional, reproducción local y conciliación. EMR Serverless requiere una aplicación existente. |
| Automatización y operación | [Casos de DevOps](docs/casos/devops.md), [Terraform](infra/README.md) y [DAG de Airflow](dags/hydrosim_glue.py) | CI sin despliegue y validación del job en un entorno de Airflow compatible. |
| Aprendizaje automático | [Casos de ML](docs/casos/ml.md) | Regresión frente a persistencia, separación temporal, error por estación y cambios de distribución. |
| IA generativa | [Casos de GenAI](docs/casos/genai.md) y [evaluación de Bedrock](docs/ia.md) | Informes locales de resumen, calidad o cambio. Solo `--model-id` solicita inferencia, con métricas agregadas. |

Para empezar en AWS elegiría **S3 y Glue bajo demanda**. Añade MWAA si necesitas coordinar DAG, y Kafka si necesitas consumidores independientes con repetición. Son decisiones distintas. Para [practicar con Airflow](docs/airflow.md), levanta MWAA Small en su configuración aislada, guarda la evidencia y retira el entorno antes de pasar a MWAA Serverless. Kafka se prueba por separado. El proyecto no crea MSK.

## Enviar un escenario a la API

El laboratorio ejecuta directamente el motor de prueba. Para probar además el servicio asíncrono, inicia la API y envíale el archivo generado. La API escucha en `127.0.0.1:8080` y guarda estado en `data/scenarios.sqlite3`. Carece de autenticación local. Mantenla en loopback y usa solo datos sintéticos.

```sh
python3 -m hydrosim.api
```

Desde otra terminal sustituye `EJECUCION` por el último componente de `output` y `ID` por el `scenario_id` devuelto. También puedes enviar [el ejemplo mínimo](examples/scenario.json).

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

La suite base funciona sin cuenta ni paquetes externos. Las integraciones de [Spark y Airflow](docs/spark.md), [Kafka](docs/kafka.md) y [DAG Factory para MWAA Serverless](docs/mwaa-serverless.md) se activan por separado. Para las integraciones de pago instala el extra `python3 -m pip install '.[aws]'` en un entorno virtual y revisa cuenta, región, permisos y gasto antes de utilizarlas.

El [prototipo en Terraform](infra/README.md) declara API Gateway HTTP con IAM, Lambda, Step Functions, DynamoDB y S3. Glue y las alertas de presupuesto se habilitan por separado. No hay despliegue automático. Trabajamos con un objetivo de **200 USD al mes** y 10 a 20 USD por práctica de un día. El gasto depende del uso y de lo que siga aprovisionado al terminar.

El [plan inicial](docs/plan-inicial.md) conserva el contexto del motor hidráulico, Redshift y los futuros workers. La guía del laboratorio recoge el alcance y el presupuesto actuales.
