# Machine Learning Engineer – Associate · MLA-C02

Los pesos y las tareas siguen la [guía de AWS MLA-C02](https://docs.aws.amazon.com/aws-certification/latest/machine-learning-engineer-associate-02/machine-learning-engineer-associate-02.html). La [comparación con MLA-C01](https://docs.aws.amazon.com/aws-certification/latest/machine-learning-engineer-associate-02/mla-02-comparison.html) sitúa el cambio el 29 de septiembre de 2026 e incluye el ciclo de modelos fundacionales. Los cuatro casos son originales. El [experimento de referencia](../../hydrosim/forecast.py) se ejecuta en Python local. SageMaker AI es una ruta de ampliación.

## 1. Preparación de datos para ML e IA · 28 % · Tareas 1.1 a 1.3

**Caso.** Dos estaciones registran una lectura por hora. Se quiere estimar la media de mañana a partir de los días pasados. Un compañero mezcla las lecturas de todas las fechas, incluye el máximo del día objetivo como variable y reserva filas al azar para evaluar. Obtiene un error minúsculo. ¿Confiarías en la prueba?

**Decisión.** Rechazar la prueba. El máximo de mañana estaría disponible después de predecir. Mezclar días permite conocer el futuro y puede dejar lecturas de una misma fecha en ambos conjuntos. Construir una fila por estación, tramo y día UTC. Verificar cobertura y diferencias de muestreo por serie. Ordenar por día y reservar el tramo final. Ajustar cualquier imputación o normalización solo con entrenamiento. En el laboratorio cada serie requiere al menos ocho días consecutivos. Este umbral es didáctico. El código no comprueba que cada día tenga 24 horas diferentes.

**Cuándo cambiar.** Para estudiar generalización a estaciones nuevas, reservar también estaciones enteras. Para medir estabilidad estacional, repetir con varios cortes temporales. Si hubiera que ofrecer las mismas variables a entrenamiento e inferencia en línea, evaluaría Feature Store. Un archivo gold versionado basta para reproducir el experimento diario.

**Prueba.** Ejecuta `python3 -m unittest discover -s tests -p test_lab.py -k time_split -v`. Alterar un valor reservado afecta al error de prueba y mantiene intacta la pendiente ajustada. Con `python3 -m hydrosim.lab run --days 7`, ambas series quedan en `skipped.too_short` de ml.json. Un día ausente en una serie larga se contabiliza en `skipped.gaps`. Explica qué sesgo introduciría excluir siempre las estaciones que más fallan.

## 2. Desarrollo de modelos de ML y fundacionales · 24 % · Tareas 2.1 a 2.3

**Caso.** El equipo propone sustituir el valor de ayer por una recta ajustada a las fechas. Otro grupo sugiere que un modelo generativo produzca el número y explique el resultado. ¿Qué evidencia permitiría elegir?

**Decisión.** Comparar errores con la misma información disponible al cierre de cada día. Se ajusta una recta una sola vez sobre los primeros diez de catorce días. En los cuatro restantes, la referencia de persistencia usa cada vez el último día ya observado. Es una evaluación a un día, con parámetros de la recta fijos. La métrica es el error absoluto medio (MAE) en m³/s. Calcular en código los valores auditables y reservar la redacción opcional para Bedrock. Generar una cifra con texto libre dificultaría exigir que se reproduzca exactamente.

**Prueba.** Ejecuta `python3 -m hydrosim.lab run --days 14` y abre el panel. En st-01 la tendencia obtiene MAE 0 frente a 0,35 de persistencia porque el generador construye una señal lineal. En st-02 pierde con 1,069091 frente a 0,8. El efecto semanal no queda recogido por la recta. La etiqueta `beats_baseline` compara a seis decimales, sin afirmar significación estadística. Cuatro días de prueba no justifican una promoción.

**Cuándo cambiar.** Repite con 365 días y comprueba si cambia el ganador. Ante estacionalidad, probaría también el valor de hace siete días en las mismas ventanas. Ante errores extremos costosos, reportaría además RMSE y error por segmento. Para un resumen escrito, usaría una evaluación separada de fidelidad y utilidad como en [la práctica de IA generativa](../ia.md). Un buen texto no mejora el MAE.

## 3. Despliegue y orquestación de ML e IA · 24 % · Tareas 3.1 a 3.3

**Caso.** Cada madrugada llega todo el histórico y los resultados deben estar en S3 antes del turno siguiente. El resto del día no hay predicciones. ¿Mantener un endpoint con instancias activas?

**Decisión.** Para 28 filas conservaría el proceso local. A escala, con un modelo entrenado y entradas preparadas, evaluaría [SageMaker Batch Transform](https://docs.aws.amazon.com/sagemaker/latest/dg/deploy-model-options.html) para inferencia offline. Separaría el ajuste de la inferencia. Un endpoint permanente supondría capacidad sin solicitudes durante gran parte del ciclo. Para una promoción repetible, [SageMaker Pipelines](https://docs.aws.amazon.com/sagemaker/latest/dg/pipelines.html) puede encadenar preparación, entrenamiento y evaluación. Registraría versiones candidatas, métricas y aprobaciones en [Model Registry](https://docs.aws.amazon.com/sagemaker/latest/dg/model-registry.html).

**Cuándo cambiar.** Si una API exige respuestas inmediatas y carga sostenida, evaluaría inferencia en tiempo real con escalado. Con solicitudes esporádicas y tolerancia al arranque, estudiaría inferencia serverless. Con entradas grandes y respuesta diferida por solicitud, compararía inferencia asíncrona. Un modelo fundacional gestionado vía Converse tiene otro ciclo de despliegue y permisos.

**Prueba.** Compara dos ejecuciones con el mismo lote. Vincula `report.json`, `ml.json`, la revisión del código y las fechas de evaluación. Define la regla de promoción antes de evaluar. Para este ejercicio exige menor MAE en ambas estaciones y cero series omitidas. El lote de 14 días debe quedar bloqueado. Para estimar el rendimiento final, reserva otra ventana que no se haya utilizado para elegir modelos.

## 4. Operación, monitoreo y seguridad · 24 % · Tareas 4.1 a 4.3

**Caso.** La media de los días recientes subió y las predicciones tardan más. Las observaciones completas llegan al día siguiente. ¿Reentrenar inmediatamente?

**Decisión.** Separar salud de infraestructura, calidad de entrada y error del modelo. Revisar latencia, errores y costo por predicción. Comprobar huecos, duplicados y cambios de unidad. El cambio de media es una señal descriptiva. Solo cuando llegue el valor observado, unir predicción y observación por estación, tramo, fecha objetivo y versión. Comparar MAE frente a la referencia y la versión anterior. Si se confirma una regresión, volver a una versión aprobada y evaluar un reentrenamiento. Para una operación gestionada estudiaría [SageMaker Model Monitor](https://docs.aws.amazon.com/sagemaker/latest/dg/model-monitor.html), manteniendo acceso restringido y retención definida para las capturas.

**Cuándo cambiar.** Si el problema es saturación con calidad estable, primero ajustar capacidad o tamaño del lote. Si se cambió de unidades, corregir el contrato y reprocesar antes de entrenar. Para errores de seguridad, aislar al emisor, revisar identidad y acceso a los artefactos y conservar evidencia. Ninguna de esas incidencias se resuelve aprendiendo sobre datos contaminados.

**Prueba.** Ejecuta `python3 -m hydrosim.lab run --days 28`. En st-01 la media se desplaza 4,9 m³/s y el error de la recta sigue en cero. En st-02 el desplazamiento es prácticamente cero, pero la recta pierde frente a persistencia. Compara `mean_shift_cms` con ambos MAE en ml.json. Este contraejemplo explica por qué una sola alarma de cambio de media sería insuficiente.
