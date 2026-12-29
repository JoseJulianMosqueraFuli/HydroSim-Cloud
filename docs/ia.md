# Revisar la telemetría con y sin IA generativa

La práctica parte de una pregunta de operación. Si faltan filas al pasar de la fuente a la capa curada, ¿se perdieron durante el traslado o las descartó el proceso de calidad? El informe local calcula los hechos. Al activar Amazon Bedrock, el modelo redacta una explicación y dos preguntas para guiar la revisión. El texto nunca modifica el lote, dispara acciones ni sirve para decisiones de ingeniería.

## Ejercicio local

Desde la raíz del proyecto, con Python 3.11 o posterior, ejecuta estas variantes. La salida `output` indica el directorio de cada corrida bajo `data/lab/runs/`. Abre allí `insights.json` para verificar las cifras y `index.html` para verlas en contexto.

```sh
python3 -m hydrosim.lab run --days 14 --task quality
python3 -m hydrosim.lab run --days 14 --task summary
python3 -m hydrosim.lab run --days 14 --task change
python3 -m hydrosim.lab run --days 1 --task change
python3 -m unittest discover -s tests -p 'test_insights.py' -v
```

| Prueba | Qué comprobar en `facts` |
| --- | --- |
| Calidad | 676 entradas = 672 aceptadas + 1 duplicada + 3 rechazadas. Dos filas comparten un identificador con valores incompatibles y una tiene un caudal inválido. Contrasta los motivos con la cuarentena. |
| Resumen | El mínimo es 22 y el máximo es 54,55 m³/s. La media aproximada es 38,213 m³/s. Cada media diaria de la capa gold se pondera por su número de muestras. |
| Cambio | El 13 y el 14 de enero de 2026 coinciden dos series de estación y tramo. La media aumenta 0,575 m³/s. Cada serie compartida aporta el mismo peso. `interval_days` permite detectar días omitidos. |
| Un día | `skipped_reason` vale `insufficient_data`. Se omite la inferencia incluso si se indica un modelo. Lo mismo sucede al comparar dos días sin series comunes. |

Estos resultados usan el generador sintético del laboratorio. La conciliación demuestra qué ocurrió **dentro del lote recibido**. Para descartar pérdida antes de la recepción también hace falta comparar el lote de origen con el de destino.

## Activar una inferencia de forma explícita

1. Comprueba el precio del [modelo y la región](https://aws.amazon.com/bedrock/pricing/), la cuenta y la sesión temporal. Selecciona un modelo de texto o perfil compatible con [Converse](https://docs.aws.amazon.com/bedrock/latest/APIReference/API_runtime_Converse.html), mensajes de sistema y respuesta de texto simple. Limita `bedrock:InvokeModel` al destino y proyecto autorizados, con los permisos adicionales que requiera el perfil. El cliente usa el proyecto predeterminado. La región indicada es la de entrada. Un [perfil de inferencia entre regiones](https://docs.aws.amazon.com/bedrock/latest/userguide/cross-region-inference.html) puede procesar la solicitud fuera de ella.
2. En un entorno virtual instala el extra de AWS. Define `HYDROSIM_MODEL_ID` en tu terminal con el ID aprobado. En una shell POSIX el último comando falla antes de arrancar si falta la variable.

```sh
python3 -m pip install '.[aws]'
python3 -m hydrosim.lab run --days 14 --task quality \
  --model-id "${HYDROSIM_MODEL_ID:?Define el ID autorizado}" --region us-east-1
```

Cada ejecución con `--model-id` y datos suficientes puede generar cargos. Se solicita una respuesta de hasta 384 tokens y el SDK tiene dos intentos totales como máximo. Con credenciales inválidas, bloqueo del proveedor, truncamiento o formato incompatible se informa del error. Para recuperar el informe local repite el comando sin `--model-id`.

La aplicación envía instrucciones fijas y el mapa numérico de `facts`. Excluye identificadores, fechas, filas, motivos de rechazo libres y parámetros de escenarios. No envíes información sensible. Revisa las políticas de retención del modelo y el [registro de invocaciones](https://docs.aws.amazon.com/bedrock/latest/userguide/model-invocation-logging.html) de la cuenta, que puede guardar entradas y respuestas.

El modelo devuelve JSON. Cada frase referencia al menos una métrica existente. La explicación debe citar `{rejected}` para calidad, `{mean_flow_cms}` para resumen o `{change_cms}` para cambio. La aplicación inserta localmente las cifras y unidades, y rechaza claves desconocidas, dígitos literales, campos inesperados y preguntas repetidas. `evidence` conserva las referencias usadas. **La validez del formato no garantiza la veracidad del texto.** El modelo aún podría invertir una tendencia, confundir métricas o inventar una causa. Una persona debe revisar `explanation` y `checklist` contra `facts`.

## Práctica de evaluación para AIP-C01

Los [cinco casos por dominio](casos/genai.md) explican cuándo elegir recuperación documental, invocación directa, controles de contenido o evaluación con otro modelo.

Conserva la versión del código, el identificador del lote y cada informe en una carpeta local distinta. Usa los resultados anteriores como referencia. Las pruebas emulan el SDK y verifican el contrato sin consumir AWS. Para comparar modelos, si el presupuesto lo permite, ejecuta las mismas tres tareas de 14 días con cada candidato. Son tres solicitudes por candidato antes de posibles reintentos.

| Criterio | Cómo medirlo |
| --- | --- |
| Fidelidad | Contrasta valores, unidades y sentido del cambio. Descarta cualquier informe con una afirmación sin sustento, un pronóstico o una recomendación hidráulica. |
| Utilidad | Puntúa de 0 a 2 según cuántas preguntas permitan revisar un artefacto concreto del lote. Registra un ejemplo de pregunta que mejore el informe local. |
| Fiabilidad | Divide respuestas válidas por solicitudes iniciadas. Incluye errores y respuestas bloqueadas en el denominador. Excluye los casos que debían omitir la inferencia. |
| Desempeño y gasto | Compara `latency_ms` del servicio, `usage.inputTokens` y `usage.outputTokens` según `model_id`, `region` y `prompt_version`. Multiplica los tokens por las respectivas tarifas y contrasta con el consumo facturado. Los informes válidos no contabilizan todos los intentos fallidos. |

Si la IA no aporta una comprobación útil, mantén el informe local. Una muestra de tres tareas sirve para detectar fallos, pero resulta insuficiente para estimar percentiles de producción. Ante un cambio de prompt, incrementa su versión y repite las pruebas. Documenta la elección y el criterio de reversión. La práctica cubre parte de [integración y gestión de prompts](https://docs.aws.amazon.com/aws-certification/latest/ai-professional-01/ai-professional-01-domain1.html) y [evaluación de soluciones generativas](https://docs.aws.amazon.com/aws-certification/latest/ai-professional-01/ai-professional-01-domain5.html).

En una revisión de [AWS Well-Architected para IA generativa](https://docs.aws.amazon.com/wellarchitected/latest/generative-ai-lens/generative-ai-lens.html), justifica los compromisos entre los seis pilares. Para excelencia operativa conserva versión y métricas. Para seguridad reduce el contexto y valida la respuesta. Para fiabilidad prueba el retorno al modo local. Para rendimiento y costo compara latencia y tokens por revisión útil. Para sostenibilidad omite la inferencia cuando no hay evidencia suficiente.

## Buscar evidencia para una decisión de arquitectura

El [buscador](../hydrosim/advisor.py) indexa los párrafos de decisión y alternativas de los 24 casos. Busca términos mediante BM25, limita la respuesta a un fragmento por dominio y puede abstenerse. La puntuación sirve para ordenar resultados de la misma consulta. La consola usa siempre la búsqueda local.

```sh
python3 -m hydrosim.advisor 'MWAA Small o Serverless' --exam SAP-C03
python3 -m hydrosim.advisor 'Kafka' --limit 2
python3 -m unittest discover -s tests -p test_advisor.py -v
```

Para evaluar recuperación, contrasta el primer resultado de cada pregunta con el dominio esperado y revisa también las consultas sin evidencia. Prueba después sin filtro de examen. Si modificas los casos, reinicia la consola para reconstruir el índice.

La opción de pago `--model-id` de esta CLI envía a Bedrock términos coincidentes y fragmentos recuperados. La aplicación comprueba que las citas sean literales y correspondan a fuentes recuperadas. Abre la guía en la línea indicada y revisa si el borrador preserva las condiciones originales de la decisión. Una cita válida puede acompañar una conclusión equivocada.
