# PostgreSQL como origen local

Con Docker Compose y un entorno virtual, define `HYDROSIM_PG_PASSWORD` con una contraseña exclusiva del laboratorio. El [contenedor](../compose.onprem.yaml) publica PostgreSQL en `127.0.0.1:55432` y guarda los datos en un volumen. Conserva la contraseña para las siguientes sesiones. Usa solo datos sintéticos.

## Carga completa

```sh
python3 -m pip install '.[onprem]'
docker compose -f compose.onprem.yaml up -d --wait
python3 -m hydrosim.onprem seed --days 14
python3 -m hydrosim.onprem export --full
python3 -m hydrosim.lab run --input data/lab/onprem/events.jsonl
```

En un volumen nuevo se insertan 676 líneas. El `batch_id` debe coincidir con el de `python3 -m hydrosim.lab run --days 14`. La carga completa conserva los bytes y el orden de la muestra, incluidos sus defectos de calidad. Puedes usar el archivo como entrada del [productor Kafka](kafka.md) o subir el lote archivado del laboratorio a [S3](spark.md#glue-directo-en-dev).

## Incrementales y recuperación

```sh
python3 -m hydrosim.onprem export --chunk-size 250
python3 -m hydrosim.onprem seed --days 15
python3 -m hydrosim.onprem export
python3 -m hydrosim.onprem export
```

La primera extracción incremental es independiente de la completa. Produce tres archivos de 250, 250 y 176 líneas. El horizonte de 15 días agrega 48 lecturas. La segunda extracción recupera esas 48 y la última devuelve `rows: 0`. Repetir `seed` con los mismos días conserva el origen. Reducir el horizonte se rechaza para proteger el histórico.

Los bloques de `data/lab/onprem/chunks/<origin>/` siguen el orden de inserción. Sus nombres guardan el intervalo de secuencias y el SHA-256. Si se interrumpe la extracción, repítela con la misma carpeta. El comando valida los archivos completos y reanuda desde el último intervalo contiguo. `outputs` enumera solo archivos recién publicados. Ante un hueco o corrupción usa `--root data/lab/recuperacion` para reconstruir desde el origen. El bloqueo de PostgreSQL coordina a las instancias de esta CLI.

Este ejercicio cubre inserciones. Las correcciones y bajas externas requieren otro mecanismo de captura. No sumes los resultados de procesar cada fragmento por separado, porque un duplicado o conflicto puede atravesar dos bloques. Para comparar todo el histórico vuelve a ejecutar `export --full` y procesa ese archivo.

Las pruebas locales se ejecutan con `python3 -m unittest discover -s tests -p test_onprem.py -v`. Con el contenedor activo define también `HYDROSIM_TEST_POSTGRES=1` para incluir la integración sobre una tabla temporal. Al terminar ejecuta `docker compose -f compose.onprem.yaml down` para cerrar el servicio y conservar el volumen.
