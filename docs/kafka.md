# Telemetría con Apache Kafka local

Usa esta variante para ensayar una caída del consumidor y repetir el mismo lote. La aplicación de origen publica una línea por mensaje. Un consumidor reconstruye el archivo para que el laboratorio calcule exactamente los mismos agregados que con la entrada directa. Si solo necesitas un lote diario con un lector, el envío de un archivo a S3 elimina la operación del broker y el control de offsets.

## Ejecución

Desde la raíz, con Docker Compose y un entorno virtual activo, instala el cliente y genera la entrada sintética.

```sh
python -m pip install '.[kafka]'
python -m hydrosim.lab run
docker compose -f compose.kafka.yaml up -d --wait
```

Sustituye `BATCH_ID` por el identificador que devolvió el laboratorio. Continúa cada paso solo si terminó bien el anterior.

```sh
python -m hydrosim.kafka_lab publish --input data/lab/raw/BATCH_ID/events.jsonl
python -m hydrosim.kafka_lab consume
python -m hydrosim.lab run --input data/lab/kafka/events.jsonl
```

Repite `consume` sin volver a publicar. Comprueba que `batch_id` coincide en el origen, en el recibo y en la salida. El flujo conserva los duplicados, las líneas mal formadas y los finales de línea. El mismo transformador aplica las reglas de calidad en ambas rutas. Al terminar, elimina el contenedor con `docker compose -f compose.kafka.yaml down`. Trata su registro como efímero. Conserva la fuente para volver a publicar.

## Qué sucede si hay un corte

- **Publicación.** El [productor](https://kafka-python.readthedocs.io/en/master/apidoc/KafkaProducer.html) utiliza idempotencia de sesión y `acks=all`. La clave `run_id` identifica un envío. Tras recibir todas las confirmaciones escribe `data/lab/kafka/receipt.json` con los offsets inicial y final, número de líneas y SHA-256. Ante un fallo pueden quedar mensajes parciales en el broker. Vuelve a publicar con un nuevo identificador. El recibo anterior, si existía, sigue describiendo la entrega anterior.
- **Lectura.** El [consumidor](https://kafka-python.readthedocs.io/en/master/apidoc/KafkaConsumer.html) busca el primer offset del recibo, omite otros envíos y verifica cantidad, último offset y SHA-256 antes de sustituir la salida de forma atómica. El recibo permite repetir la lectura mientras Kafka conserve el intervalo. Si vence la espera o falla la integridad, la salida anterior sigue intacta. Si el broker ya perdió los datos, publica otra vez.
- **Pruebas paralelas.** Asigna un archivo distinto por ejecución con `--receipt RUTA` en ambos comandos y `--output RUTA` en la lectura. Los valores predeterminados se reutilizan con cada éxito.
- **Límites.** Se usan una sola partición del tema `hydrosim.telemetry.v1` y un solo broker. El programa admite 16 MiB y 50 000 líneas por lote, hasta 512 KiB por mensaje incluido el salto de línea. Las líneas que exceden el contrato de telemetría de 2 KiB van a cuarentena durante la transformación. La espera de procesamiento tiene un límite de 60 segundos, con tiempos adicionales de conexión y cierre del cliente.

Prueba local sin servidor con `python -m unittest discover -s tests -p 'test_kafka*.py' -v`. Simula pérdida de confirmación, entregas intercaladas, recepción incompleta y corrupción de datos.

Con el broker en marcha, reproduce la integración de CI. Publica una muestra sintética, la recupera dos veces y compara sus resultados con la ruta directa. Desde la raíz y en una terminal POSIX ejecuta

```sh
python -m pip install -r requirements/ci/kafka.txt
docker compose -f compose.kafka.yaml exec -T kafka /opt/kafka/bin/kafka-topics.sh \
  --bootstrap-server localhost:9092 --create --if-not-exists \
  --topic hydrosim.telemetry.v1 --partitions 1 --replication-factor 1
python -m scripts.integration kafka
```

## Paso propuesto a Amazon MSK

[Compose](../compose.kafka.yaml) usa la [imagen oficial de Apache Kafka](https://kafka.apache.org/41/getting-started/docker/) con su configuración local y publica el puerto solo en `127.0.0.1`. El tráfico del laboratorio carece de cifrado y autenticación. Usa únicamente datos sintéticos en una máquina confiable. No expongas el puerto ni apuntes este cliente directamente a MSK.

En AWS diseñaría una [ruta privada a la VPC](https://docs.aws.amazon.com/msk/latest/developerguide/aws-access.html) por VPN o Direct Connect con resolución DNS de todos los brokers y reglas de red para clientes autorizados. Configuraría [IAM para MSK](https://docs.aws.amazon.com/msk/latest/developerguide/configure-clients-for-iam-access-control.html) con TLS, `SASL_SSL`, `OAUTHBEARER` y firma con credenciales temporales, roles independientes para publicación y lectura, y acceso limitado a temas y grupos concretos.

Para consumo continuo, particionaría por estación y mantendría un grupo por aplicación. Confirmaría offsets por partición tras persistir el lote en S3, con escrituras idempotentes y deduplicación entre lotes. Mediría retraso del consumidor, segundos hasta la persistencia y eventos reprocesados tras reiniciar. Esta ampliación requiere infraestructura y pruebas adicionales. La CLI actual realiza una reproducción finita y deduplica únicamente en la transformación de cada lote.
