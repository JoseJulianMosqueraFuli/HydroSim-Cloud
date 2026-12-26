# Generative AI Developer – Professional · AIP-C01

Los cinco casos son originales de HydroSim. Las ponderaciones corresponden al contenido puntuable de la [guía oficial de AWS, sección Content outline](https://docs.aws.amazon.com/pdfs/aws-certification/latest/ai-professional-01/ai-professional-01.pdf#page=9). Cada caso practica una decisión del dominio. Para estudiar, intenta justificar una opción y descartar otra antes de leer la respuesta.

Las pruebas se ejecutan en la raíz del repositorio con Python 3.11 o superior, sin credenciales ni cargos. [El módulo de informes](../../hydrosim/insights.py) ya admite una invocación opcional de Bedrock. Las extensiones de arquitectura descritas en los casos son propuestas.

## 1. Integración de modelos, datos y cumplimiento · 31 % · Tareas 1.3 y 1.5

**Caso.** La carga de 14 días recibió 676 registros y dejó 672 válidos. El analista pide justificar cada diferencia con cifras exactas. ¿Conviene recuperar los eventos más similares por búsqueda vectorial, enviar el lote al modelo o conciliarlo antes de invocar?

**Decisión.** Conciliar el lote completo en [la transformación](../../hydrosim/analytics.py) y enviar solo métricas verificadas a un modelo si se necesita redactar la revisión. Una búsqueda por similitud puede omitir filas relevantes para un conteo exhaustivo. Pedir al modelo que cuente registros aumenta el contexto e introduce errores evitables. El identificador del lote permite repetir la comprobación.

**Si cambia el requisito.** Para explicar qué apartado del manual vigente ordena descartar un conflicto, incorporaría generación aumentada por recuperación (RAG) con [Amazon Bedrock Managed Knowledge Base](https://docs.aws.amazon.com/bedrock/latest/userguide/knowledge-base.html). Restringiría el corpus por permisos y vigencia, exigiría una cita verificable y mantendría los conteos en código. Mediría en cuántas consultas aparece el apartado correcto entre los primeros tres resultados. Esta variante incorporaría documentos a la inferencia y exigiría revisar el límite actual de datos numéricos.

**Prueba.** Ejecuta `python3 -m hydrosim.lab run --days 14 --task quality`. En `facts` deben cuadrar 672 aceptados, un duplicado y tres rechazos. Dos filas en conflicto cuentan como dos rechazos, aunque compartan identificador.

## 2. Implementación e integración · 26 % · Tareas 2.1 y 2.4

**Caso.** Se quieren probar dos proveedores de modelos con una misma interfaz. El informe se guarda después de validar el JSON completo. El proceso tiene todos los datos y carece de autorización para ejecutar acciones. ¿Hace falta un agente?

**Decisión.** Usar [Converse de Amazon Bedrock](https://docs.aws.amazon.com/bedrock/latest/userguide/conversation-inference.html) con un modelo compatible, una solicitud por tarea y un contrato de salida común. El agente añadiría decisiones y permisos de herramientas que la tarea no necesita. Mostrar fragmentos con `ConverseStream` adelantaría texto sin validar. Mantener cargas específicas por proveedor con `InvokeModel` complica esta comparación.

**Si cambia el requisito.** Para un asistente interactivo donde importe el tiempo hasta la primera frase y sea admisible validar por fragmentos, evaluaría `ConverseStream`. Si además necesita consultar el estado actualizado de un escenario, añadiría una herramienta de solo lectura con autorización por escenario en la aplicación y validación de argumentos.

**Prueba.** Ejecuta `python3 -m unittest discover -s tests -p 'test_insights.py' -k bedrock_receives -v`. El cliente simulado verifica el contenido enviado. Comprueba que el informe contiene dos verificaciones, las referencias usadas y la latencia devuelta por el servicio simulado.

## 3. Seguridad, protección y gobernanza de la IA · 20 % · Tareas 3.1 y 3.2

**Caso.** Un sistema de origen añade campos libres con nombres, correos y notas de operación. La política solo permite enviar cifras agregadas. ¿Basta con cifrar el tráfico y pedir al modelo que ignore las notas?

**Decisión.** Seleccionar claves permitidas y validar tipos, rangos y sumas antes de transmitir. Mantener las instrucciones en código y limitar IAM al destino aprobado. El cifrado protege el transporte, pero el destinatario seguiría recibiendo las notas. Ocultar información en la respuesta tampoco impide que aparezca en los [registros de invocación](https://docs.aws.amazon.com/bedrock/latest/userguide/model-invocation-logging.html).

**Si cambia el requisito.** Si se autoriza procesar notas depuradas, agregaría filtros de datos personales, ataques al prompt y temas prohibidos. Usaría [Bedrock Guardrails](https://docs.aws.amazon.com/bedrock/latest/userguide/guardrails-use-converse-api.html) con versión fija y trazas desactivadas. `guardrailConfig` integra la política en Converse. Para selección explícita cubriría todo texto no confiable con `guardContent`. Para revisar texto antes de invocar el modelo usaría [ApplyGuardrail](https://docs.aws.amazon.com/bedrock/latest/userguide/guardrails-use-independent-api.html), que también transmite el texto evaluado a AWS.

**Prueba.** Ejecuta `python3 -m unittest discover -s tests -p 'test_insights.py' -k bad_metrics -v`. El número esperado de invocaciones ante entradas inválidas es cero. Revisa además que la prueba del caso 2 excluya del prompt los identificadores privados de prueba.

## 4. Eficiencia operativa y optimización · 12 % · Tareas 4.1 y 4.3

**Caso.** Hay cinco prácticas al mes. Cada una requiere tres informes breves del lote de 14 días y el operador espera el resultado en la terminal. Alguien propone invocar un modelo por cada fila aceptada y tarea. ¿Qué unidad de trabajo conviene?

**Decisión.** Agrupar por lote y tarea, con inferencia bajo demanda solo donde aporte valor. Con los datos del caso serían 15 solicitudes al mes frente a 10 080 por fila y tarea, antes de reintentos. Limitar la salida a 384 tokens acota la generación. La proporción entre solicitudes no equivale a la proporción entre costos. Compara tokens de entrada y salida, precio del modelo, latencia y costo por informe útil mediante la [práctica de evaluación](../ia.md).

**Si cambia el requisito.** Para miles de informes históricos independientes que pueden esperar hasta el día siguiente, compararía [inferencia por lotes en Bedrock](https://docs.aws.amazon.com/bedrock/latest/userguide/batch-inference.html), con entradas y salidas en S3, verificando compatibilidad, cuotas y tarifas. El trabajo de Glue que agrega telemetría seguiría siendo una etapa separada.

**Prueba.** Ejecuta `python3 -m unittest discover -s tests -p 'test_insights.py' -k insufficient_evidence -v`. El modelo se omite si falta evidencia para la comparación. Registra estas omisiones aparte de los fallos.

## 5. Pruebas, validación y resolución de problemas · 11 % · Tareas 5.1 y 5.2

**Caso.** Tras cambiar de modelo, el JSON es válido y las referencias existen. Un borrador afirma que el caudal medio disminuyó del 13 al 14 de enero. ¿Autorizarías el cambio si la latencia mejoró?

**Decisión.** Detener la promoción. Comparar el signo del cambio con la referencia local y revisar la interpretación. Validar el esquema detecta errores de formato, pero una frase puede invertir la relación entre dos cifras correctas. Evitar también la igualdad literal entre textos porque penaliza paráfrasis válidas. Volver al informe local hasta corregir y repetir la prueba.

**Si cambia el requisito.** Para miles de borradores abiertos incorporaría [evaluaciones de Bedrock con un modelo juez](https://docs.aws.amazon.com/bedrock/latest/userguide/evaluation-judge.html), calibradas con ejemplos revisados por personas. Mantendría la comprobación directa de las cifras y una muestra de revisión humana para detectar desacuerdos.

**Prueba.** Ejecuta `python3 -m hydrosim.lab run --days 14 --task change`. Las medias de las dos series comunes pasan de 39,975 a 40,55 m³/s. El cambio es positivo, de 0,575 m³/s. El borrador falla por interpretación. Contrasta ese fallo con `python3 -m unittest discover -s tests -p 'test_insights.py' -k rejects_hallucinated -v`, donde se rechazan respuestas truncadas y referencias inexistentes antes de mostrar texto.

**Entrega de la práctica.** Registra por caso el requisito decisivo, la opción descartada, la evidencia observada y la condición para reconsiderar la elección. Contrasta tu respuesta con las tareas de la [guía AIP-C01](https://docs.aws.amazon.com/aws-certification/latest/ai-professional-01/ai-professional-01.html).
