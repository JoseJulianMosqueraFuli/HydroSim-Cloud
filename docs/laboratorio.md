# Cinco prácticas de HydroSim Cloud

El objetivo es poder defender una decisión de arquitectura con un requisito, un resultado medido y una condición que la haría cambiar. El mismo lote se usa en todas las rutas. Se puede trabajar sin una cuenta de AWS. Para estudiar los cinco perfiles con preguntas y respuestas separadas, ejecuta `python3 scripts/estudio.py` desde la raíz y abre `data/lab/estudio.html`.

## Ruta de una semana

Cada práctica cabe en una jornada de estudio propuesta. Aprovisiona solo lo que quieras medir durante esa jornada. La práctica local y el tiempo de estudio pueden durar más que el tiempo de los recursos de pago.

| Día y foco | Trabajo de laboratorio | Evidencia que debes conservar | Casos y guía de AWS |
| --- | --- | --- | --- |
| 1 · Arquitectura híbrida | Simular la entrega diaria y un reenvío. Trazar rutas, DNS, permisos y punto de retorno. Justificar cuándo se necesita una VPN. | Diagrama, verificación del objeto repetido y tiempo de recuperación | [5 casos](casos/arquitectura.md) · [SAP-C03](https://docs.aws.amazon.com/aws-certification/latest/solutions-architect-professional-03/solutions-architect-professional-03.html) |
| 2 · Ingeniería de datos | Procesar el lote local. Comparar con Spark y pasar el mismo archivo por Kafka. Si se habilita AWS, comenzar con Glue directo. | Conteos, huella de gold, errores de contrato, tiempo y costo por lote conciliado | [4 casos](casos/datos.md) · [DEA-C01](https://docs.aws.amazon.com/aws-certification/latest/data-engineer-associate-01.html) |
| 3 · DevOps | Revisar CI y planes simulados. Interrumpir una publicación en pruebas. [Probar MWAA Small, retirarlo y migrar a Serverless](airflow.md). | Ejecución fallida, evidencia de recuperación y criterio de reversión | [6 casos](casos/devops.md) · [DOP-C02](https://docs.aws.amazon.com/aws-certification/latest/devops-engineer-professional-02/devops-engineer-professional-02.html) |
| 4 · Ingeniería de ML | Cambiar entre 7, 14, 28 y 365 días. Comparar por estación y explicar cuándo se omite el ajuste. | Error fuera de muestra, ventanas, sesgos y decisión de promoción | [4 casos](casos/ml.md) · [MLA-C02](https://docs.aws.amazon.com/aws-certification/latest/machine-learning-engineer-associate-02/machine-learning-engineer-associate-02.html) |
| 5 · IA generativa | Comparar resumen, calidad y cambio. Provocar un rechazo por evidencia inválida. Evaluar una inferencia opcional con Bedrock. | Hechos, versión del prompt, fidelidad, utilidad, latencia y tokens por informe útil | [5 casos](casos/genai.md) · [AIP-C01](https://docs.aws.amazon.com/aws-certification/latest/ai-professional-01/ai-professional-01.html) |

Son **24 casos originales**, uno por dominio. Los pesos de cada guía orientan el estudio. Las prácticas trabajan tareas seleccionadas y dejan fuera otros contenidos de los exámenes. Para cada decisión escribe el requisito que manda, una alternativa que descartas, el motivo y la evidencia que te haría cambiar de opinión.

## Arquitectura y rutas

```mermaid
flowchart LR
    PC[PC · telemetría sintética] --> R[Archivo JSONL]
    PC --> DB[PostgreSQL local]
    DB -->|Extracción completa o incremental| R
    R --> L[Transformación local]
    R --> K[Kafka local]
    K -->|Repetición verificada| L
    L --> Q[Cuarentena]
    L --> G[Gold diario]
    L --> SQL[Control con SQLite]
    L --> H[24 lecturas horarias]
    H --> E[Balance de agua]
    E -->|Cliente de escenarios| API[API local o API Gateway con IAM]
    G --> M[Evaluación temporal]
    G --> I[Resumen de métricas]
    G --> D[Escenario demo]
    I -. Solo cifras permitidas .-> B[Bedrock opcional]
    R -. HTTPS firmado .-> S[S3 privado]
    S --> J[Spark en Glue o EMR]
    A[MWAA Small o MWAA Serverless] -. Coordina Glue por turnos .-> J
    J --> P[Parquet e informe de control]
    P -. Comparar con referencia .-> L
```

El origen puede ser la muestra generada en memoria o una [extracción desde PostgreSQL](onprem.md). La [consola local](../README.md#empezar-en-local) permite procesar el archivo, contrastar Python con SQLite, comparar dos balances y buscar decisiones de los cinco exámenes. En AWS, `upload` envía el lote a S3 y [la CLI de Glue y Serverless](cloud-run.md) ejecuta y concilia el trabajo al indicar `--execute`. El [cliente de escenarios](../hydrosim/bridge.py) puede comprobar la API protegida con IAM. Estas rutas requieren recursos autorizados. Quedan fuera la réplica continua de PostgreSQL, el túnel IPsec, la federación entre instituciones y el cálculo HEC-RAS.

### Qué escoger y cuándo

| Requisito dominante | Primera decisión | Cuándo elegir otra opción |
| --- | --- | --- |
| Centenares de registros, desarrollo y pruebas frecuentes | Python local con referencia determinista | Pasar a Spark si el volumen, el paralelismo o la práctica de servicios gestionados lo justifican. |
| Archivos históricos y transformaciones PySpark periódicas | S3 y Glue bajo demanda | Comparar EMR Serverless si la configuración del motor o las dependencias justifican operarlo. Considerar Databricks si ya hay plataforma y gobierno corporativo allí. |
| Una cadena breve en AWS | Job manual o Step Functions para integraciones con estados y reintentos | MWAA para el equipo que reutiliza DAG de Airflow, calendarios y reprocesos entre sistemas. El orquestador inicia la transformación y comprueba su resultado. |
| Eventos continuos con consumidores independientes y repetición | Kafka si se necesita su protocolo y ecosistema. MSK sería la opción gestionada. | Para una única entrega amortiguada a S3 evaluar Firehose. Para consumidores nativos de AWS sin exigencia de protocolo Kafka comparar Kinesis Data Streams. |
| SQL ocasional sobre Parquet | Athena con catálogo, limitado a un lote aprobado | Redshift si la concurrencia y las uniones repetidas justifican otro almacén. Evitar combinar lotes solapados sin una regla de consolidación. |
| Explicar un cambio y cuantificarlo | Código para las cifras y Bedrock opcional para redactar | Para preguntas sobre manuales, recuperar documentos autorizados con citas. Para predecir un número futuro, entrenar y evaluar ML contra una referencia. |

Guías complementarias de AWS sobre [ingesta de streaming](https://docs.aws.amazon.com/streams/latest/dev/introduction.html), [entrega con Firehose](https://docs.aws.amazon.com/firehose/latest/dev/what-is-this-service.html), [consultas en Athena](https://docs.aws.amazon.com/athena/latest/ug/what-is.html) y [orquestación en MWAA](https://docs.aws.amazon.com/mwaa/latest/userguide/what-is-mwaa.html).

## Contrato reproducible y control de fallos

```sh
python3 -m hydrosim.lab run --days 14 --task quality
python3 -m hydrosim.lab run --days 14 --task change
python3 -m hydrosim.lab run --days 365
```

Las salidas de terminal son JSON. Sustituye `LOTE` por el valor de `batch_id` y `EJECUCION` por el último componente de `output` en los comandos siguientes. También se puede fijar otra raíz con `--root`. Los comandos funcionan sin instalar paquetes.

```sh
python3 -m hydrosim.lab run --input data/lab/raw/LOTE/events.jsonl
python3 -m hydrosim.lab compare --input data/lab/raw/LOTE/events.jsonl \
  --report data/lab/runs/EJECUCION/report.json
```

La primera comparación es un control local. Para AWS sustituye el informe por el que descargues de S3 siguiendo [la práctica de Spark](spark.md). `compare` comprueba el origen, las cantidades de cada clase y la huella de los agregados. Usa `--expected-run-id` para exigir el intento correcto y `--previous-report` para comprobar dos ejecuciones distintas contra el mismo lote. Registra también la procedencia de cada informe.

### Formato de entrada

Un objeto JSON por línea, UTF-8 sin BOM, finales LF o CRLF. Límite del laboratorio local de 16 MiB y 50 000 líneas por archivo. Una línea superior a 2 KiB se rechaza durante la transformación. Para experimentar usa exclusivamente datos sintéticos.

```json
{"schema_version":1,"event_id":"e-000001","station_id":"st-01","reach":"rio-01","observed_at":"2026-01-01T00:00:00Z","flow_rate_cms":42.5}
```

- El [contrato compartido](../hydrosim/telemetry.py) exige esos seis campos y claves únicas. Los identificadores usan letras minúsculas ASCII, números y guiones, de 1 a 64 caracteres y sin guion inicial. La fecha debe ser válida en UTC con precisión de segundos. El caudal de prueba admite valores numéricos finitos entre 0 y 1 000 000 m³/s, con precisión de milésimas. Son límites del ejercicio.
- Se valida antes de deduplicar. Una repetición idéntica de un evento válido cuenta como duplicado. Si dos versiones válidas difieren, todas las filas de ese identificador pasan a cuarentena. La regla se aplica dentro de cada lote. Los días sintéticos siempre empiezan el 1 de enero de 2026. No sumes varios ensayos como si fuesen días nuevos.
- `data/lab/raw/<batch_id>/events.jsonl` conserva los bytes originales y su SHA-256 define el identificador. Reordenar cambia esa huella aunque no cambie el resultado diario. `data/lab/runs/<run_id>/` se publica al completar cada intento. Si falla Bedrock, el origen ya archivado permite repetir sin modelo.
- `silver.jsonl` contiene los eventos aceptados. `quarantine.jsonl` conserva número de línea y motivo. `quality.json` cuadra las entradas con aceptados, rechazos y duplicados. `gold.jsonl` agrega por estación, tramo y día UTC. La media se redondea a tres decimales con empates hacia arriba. Se calcula la huella sobre las filas ordenadas, independientes del formato físico de Parquet.
- `report.json` registra huellas, duración local y volumen. `ml.json` conserva ajustes y errores. `insights.json` contiene el informe y hechos. `index.html` visualiza hasta 1 000 agregados y permite explorar arquitectura y costos. Consulta los archivos para revisar el lote completo.
- Con datos válidos, `scenario.json` usa la media del último día observado, con desempate por estación y tramo en orden alfabético. `result.json` marca la salida sintética. Si todo se rechaza, se conserva el diagnóstico sin escenario. La práctica de MWAA exige gold no vacío.
- Si existe un día UTC con 24 lecturas distintas en punto para una misma estación y tramo, `reservoir.json` incluye las del último día completo en orden horario. `balance.json` registra la simulación. Cada lectura equivale al caudal medio de la hora siguiente. Del volumen disponible se retira hasta la salida solicitada. El exceso sobre la capacidad se vierte. El déficit mide la salida solicitada que no se pudo entregar. El residuo en litros debe ser cero. El ejercicio omite pérdidas, propagación y calibración.
- Para contrastar la agregación diaria, ejecuta `python3 -m hydrosim.sql_analytics --input RUTA_JSONL`. SQLite parte de los registros aceptados por el contrato común y calcula de forma independiente mínimos, máximos, medias y cobertura. `elapsed_ms` incluye crear la base en memoria, cargar y agrupar. El tiempo de Python incluye validar y depurar la entrada, por lo que los tiempos miden tareas diferentes.

### Simulacros sin AWS

| Incidente | Ensayo | Resultado esperado |
| --- | --- | --- |
| Se perdió la confirmación de carga | `python3 -m unittest discover -s tests -p test_transfer.py -v` | El mismo destino solo pasa con longitud y checksum exactos. No se sobrescribe. |
| El consumidor perdió parte del registro | [Repetición con Kafka](kafka.md) | El archivo anterior sigue intacto. Se puede releer el intervalo conservado. |
| La salida está incompleta o cambió el origen | [Publicación y validación de Spark](spark.md) | Se bloquea el consumo. Repetir con un escritor por lote y comprobar el intento. |
| El modelo devuelve una métrica ajena al contrato | [Práctica de IA](ia.md) | Se rechaza la respuesta. La consulta local sigue disponible sin modelo. |
| Falló la automatización del motor | `python3 -m unittest discover -s tests -p test_service.py -k hecras -v` | Consultar el estado terminal. Un HTTP 202 solo indica aceptación. |

## Presupuesto y cierre de la jornada

**Objetivo mensual de 200 USD.** La asignación de 10 a 20 USD por jornada deja un presupuesto de 50 a 100 USD para cinco prácticas. Dos vueltas a 20 USD agotarían los 200 USD antes de otros gastos. Las jornadas locales no consumen servicios de AWS. Las cifras siguientes son subtotales ilustrativos basados en ejemplos públicos consultados el 25 de diciembre de 2026. Comprueba los precios de tu región, versión y modalidad en la [calculadora de AWS](https://calculator.aws/) antes de iniciar un entorno.

| Escenario de comparación | Jornada de 4 h | Jornada de 24 h | Supuesto |
| --- | ---: | ---: | --- |
| [Glue](https://aws.amazon.com/glue/pricing/) directo | 0,22 USD | 0,22 USD | Una ejecución de 15 min con 2 DPU a 0,44 USD por DPU-hora |
| [MWAA](https://aws.amazon.com/managed-workflows-for-apache-airflow/pricing/) Small y el mismo Glue | 2,18 USD | 11,98 USD | 0,49 USD por hora del entorno aprovisionado |
| [MWAA Serverless](https://aws.amazon.com/managed-workflows-for-apache-airflow/pricing/) y el mismo Glue | 0,24 USD | 0,24 USD | Una tarea gestionada de 900 s a 0,08 USD por hora. Mínimo de 60 s por tarea |
| **Total del ensayo de Airflow en dos fases** | **2,42 USD** | **12,22 USD** | Small, retirada y luego Serverless. Una ejecución de Glue por fase |
| [MSK Serverless](https://aws.amazon.com/msk/pricing/) en otra práctica | 3,01 USD | 18,04 USD | Solo clúster y una partición, a 0,75 y 0,0015 USD por hora, respectivamente |

El tiempo de estudio y el de cómputo son diferentes. Las columnas comparan dos alternativas para la duración del entorno Small. Si la tarea espera a Glue, cuenta todo el tiempo que permanezca activa. Para Kafka empieza en local, por separado. Faltan consumo de datos, transferencia, conectividad, trabajadores adicionales, almacenamiento, logs, API, operaciones S3, inferencia e impuestos. Bedrock depende del modelo y tokens. La base, el transporte y los secretos también tienen costos propios si los incorporas. La vista Presupuesto no consulta facturas ni activa servicios. Un entorno MWAA aprovisionado y MWAA Serverless tienen modelos de ejecución y cobro distintos. Sigue [el ejercicio de transición](airflow.md) para pasar del DAG Python al flujo YAML con el entorno anterior ya retirado.

1. **Antes.** Fija un objetivo y hora de cierre. Comprueba cuenta de laboratorio, región, etiquetas, costo ya acumulado y planes de Terraform. Verifica que haya margen para reintentos y retirada de recursos.
2. **Durante.** Mantén una variante de pago a la vez. Controla trabajos activos, horas y tokens. No esperes a que llegue una alerta para detener una prueba. Las métricas de [AWS Budgets pueden demorarse](https://docs.aws.amazon.com/cost-management/latest/userguide/budgets-managing-costs.html).
3. **Al cerrar.** Guarda evidencias. Detén trabajos y productores, desactiva disparadores y verifica que hayan terminado. Retira por su mecanismo de aprovisionamiento los entornos temporales que hayas creado. Comprueba MWAA, MSK, EMR, endpoints, NAT, logs, almacenamiento y versiones de objetos. Un DAG en pausa no apaga el entorno. En dev revisa el plan con Glue desactivado y conserva la protección de buckets y DynamoDB. No uses una destrucción global para limpiar la práctica.
4. **Después.** Contrasta con facturación cuando esté disponible. Anota el gasto residual. No atribuyas el costo completo de una cuenta compartida al laboratorio.

## Evidencia para Well-Architected

Los [seis pilares](https://docs.aws.amazon.com/wellarchitected/latest/framework/definitions.html) sirven como preguntas de diseño para cada ensayo. La tabla distingue comprobaciones locales de trabajo pendiente en una cuenta.

| Pilar | Qué se puede comprobar hoy | Evidencia adicional en AWS |
| --- | --- | --- |
| Excelencia operativa | CI, identificación de cada intento y prueba de fallo | Trazabilidad de punta a punta y alarma ante una ejecución estancada |
| Seguridad | Credenciales fuera del código, checksum, verificación de propietario, parámetros acotados para IA | Probar denegaciones por rol, trazas de acceso y retención, cifrado y acceso restringido a logs. Si se incorpora VPN, registrar salud y cambios de túnel. |
| Fiabilidad | Reenvío y repetición, rechazo de datos corruptos | Medir tiempo de recuperación y pérdida de datos tras caída del enlace o del escritor |
| Eficiencia del rendimiento | Duración local, volumen y exactitud de salida | Separar tiempo de transferencia, cola, arranque y proceso. Comparar con la misma concurrencia y estado frío o caliente. |
| Optimización de costos | Límites del job, presupuesto opcional y calculadora | Dividir gasto completo entre lotes conciliados e incluir fallos y recursos inactivos |
| Sostenibilidad | Reusar el mismo histórico y omitir inferencias innecesarias | Medir DPU-minutos, horas ociosas y tokens por resultado útil. Son indicadores de consumo, no una medición de emisiones. |

### Bitácora de decisión

Copia la plantilla en tus apuntes por cada ensayo. Registra la distribución de tiempos si hay suficientes repeticiones. Para pocas muestras conserva los tiempos individuales. No atribuyas a Glue o MSK la velocidad de Python o Kafka local.

```text
Fecha, revisión, perfil, requisito y ventana de estudio
Lote, tamaño, región, variante, intentos y estado inicial
Entradas, válidos, duplicados, rechazos, agregados y huella
Transferencia, cola, arranque, procesamiento y tiempo de recuperación
Presupuesto, horas aprovisionadas, costo observado y residuos
Elección, alternativa descartada, motivo y cambio que invertiría la decisión
Control que falló, responsable y próxima prueba
```
