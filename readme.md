# WHISPER_UTIL

Transcribe audio y vídeo en tu computadora. Puedes obtener texto, subtítulos y datos con tiempos por palabra, distinguir turnos de conversación y procesar carpetas completas. Funciona sin suscripción. Los motores trabajan en local.

## Primera transcripción

1. [Descarga el ZIP](https://github.com/Dante-Guerrero/whisper_util/archive/refs/heads/main.zip) y **extrae todo** en una carpeta local donde puedas escribir. Si ya tienes el repositorio, consulta [Cómo actualizar](#cómo-actualizar).
2. Copia una grabación a `input`. Para la primera prueba, elige un archivo corto.
3. En Windows abre **`main.cmd`**. En Mac abre **`main.command`**. Acepta la preparación del entorno cuando se ofrezca. La primera instalación y la descarga del modelo necesitan internet y pueden demorar varios minutos.
4. Pulsa **Enter** para usar la sugerencia o elige **2** para usar `base`. La aplicación detecta el idioma.
5. Busca el archivo de texto en **`output`**. Para continuar un lote interrumpido, vuelve a abrir el mismo lanzador con las mismas opciones.

> **Si usabas la versión anterior**, los TXT antiguos se conservan. Como carecen de información para verificar el audio y el modelo originales, el primer lote puede crear versiones nuevas. Usa `--simular` para revisar qué se procesaría.

### Windows

El lanzador busca Python de 64 bits y, para OpenAI, FFmpeg. Puede instalar las herramientas que falten con [WinGet](https://learn.microsoft.com/windows/package-manager/winget/) para el usuario actual. En Windows 10/11 x64 utiliza OpenAI Whisper con Enter o pulsa **F** en la primera instalación para usar faster-whisper. Se crea `.venv` junto al lanzador. No necesitas activar el entorno.

Si falta WinGet, instala [Python 3.12 de 64 bits](https://www.python.org/downloads/windows/) con el lanzador `py`. Para OpenAI también necesitas un [binario de FFmpeg](https://ffmpeg.org/download.html#build-windows). Añade su carpeta `bin` al PATH del usuario y vuelve a abrir la terminal. Si `python` abre Microsoft Store, prueba `py -3.12 --version`. El lanzador evita el alias conocido de Store.

### macOS

El lanzador reutiliza Python 3.11 o 3.12 y FFmpeg si ya están instalados. [Homebrew](https://brew.sh/es/) permite instalar lo que falte. En Apple Silicon puedes pulsar **F** para elegir faster-whisper. Los Mac Intel usan faster-whisper en CPU y pueden prescindir de Homebrew si ya tienen Python. Esta ruta evita las [compilaciones desde fuente en Intel](https://docs.brew.sh/Support-Tiers). Si macOS solicita autorización, comprueba la procedencia del código y sigue las [indicaciones de Apple](https://support.apple.com/es-es/102445). No desactives Gatekeeper.

Si el ZIP perdió los permisos de ejecución, abre Terminal en la carpeta extraída y ejecuta una vez lo siguiente.

```bash
chmod +x main.command scripts/install_whisper.sh
./main.command install
```

## Elección del modelo

El menú muestra la configuración activa. **M** abre el catálogo por motor, muestra las descargas locales y estima el tamaño de los pesos y la memoria de vídeo. **P** muestra los trabajos previstos sin cargar el modelo ni guardar resultados. **D** revisa el entorno, **5** permite personalizarlo y **Q** sale. Puedes guardar tus preferencias al terminar la selección personalizada.

| Opción | Modelo | Cuándo usarla |
| --- | --- | --- |
| Enter | Preferencias guardadas o sugerencia local | Empieza con `base`, prioriza `tiny` con poca RAM o si ya lo tienes sin `base`, o `small` si ya está disponible y hay memoria. |
| 1 · Rápido | `tiny` | Borradores y máquinas con recursos limitados. |
| 2 · Equilibrado | `base` | Punto de partida para uso cotidiano. |
| 3 · Máxima calidad | `large-v3` | Grabaciones difíciles, con unos 3,1 GB de pesos y tiempo suficiente. Puede ser lento en CPU. |
| 4 · Reunión | `small` + WeSpeaker | Conversaciones con pausas. Produce TXT y JSON con tiempos y etiquetas experimentales. |
| 5 · Personalizado | A elección | Idioma, modelo, motor instalado, formatos, voces, archivo o carpeta y reprocesamiento. |

Los tamaños y la VRAM son **referencias aproximadas** de [Whisper](https://github.com/openai/whisper#available-models-and-languages). La RAM real depende del motor, el dispositivo y la duración. En equipos modestos empieza con `tiny` o `base`. Puedes probar `small` si hay margen. `turbo` es una alternativa para transcribir, incompatible con la traducción al inglés.

## Terminal y automatización

Abre la terminal en el proyecto. Los ejemplos usan `./main.command` en Mac. En Windows reemplázalo por `.\main.cmd` en PowerShell o `main.cmd` en CMD.

```bash
./main.command --help
./main.command doctor
./main.command modelos
./main.command --no-interactivo
./main.command --perfil equilibrado --idioma es --formatos txt,md,srt,vtt,csv,json --palabras --tiempos
./main.command "Entrevista 1.m4a" "Sesión 2.mp4" --modelo small --idioma auto
./main.command --input "grabaciones" --recursivo --output "output/curso" --simular
```

- Sin argumentos y con terminal interactiva se abre el menú. Los argumentos evitan preguntas y pausas, salvo que solicites `--menu`. Puedes arrastrar archivos al lanzador de Windows o a una terminal después del nombre del lanzador.
- `--input` y `--output` conservan las rutas relativas a la raíz del proyecto. Las rutas posicionales, `--config` y `--prompt-archivo` parten de la carpeta actual. También se admiten rutas absolutas. No mezcles `--input` con rutas posicionales.
- `--modelo` admite `tiny`, `base`, `small`, `medium`, `large-v1`, `large-v2`, `large-v3`, `large`, `turbo` y `large-v3-turbo`, según el motor. La CLI sin preferencias usa `base` e idioma automático. `--idioma Spanish` y `--idioma English` siguen funcionando.
- `--tarea translate` produce una traducción al inglés. Usa `--tarea transcribe` en otro lote para obtener el texto original. `--prompt-archivo vocabulario.txt` proporciona contexto inicial en UTF-8. `--prompt` también acepta texto directo.
- Para grabaciones largas usa `--bloque-minutos 15`. Se procesa la señal por partes, conservando tiempos globales. Revisa las palabras en los cortes. Este modo es incompatible con las opciones de voces. El modo continuo tiene un límite preventivo de 240 minutos, modificable mediante `WHISPER_UTIL_MAX_MINUTES` si dispones de suficiente RAM.
- `--reintentos 1` vuelve a intentar cada archivo que falla. Se permiten de 0 a 3 reintentos. `--abrir` muestra el destino tras un lote correcto.
- La CLI devuelve `0` cuando el lote termina bien o está vacío, `1` indica fallo operativo o parcial, `2` indica opciones inválidas y `130` indica interrupción desde Python.

### Motores y dispositivos

```bash
./main.command install faster
./main.command descargar --motor faster --modelo tiny
./main.command --motor faster --modelo tiny --sin-red --vad
./main.command --motor faster --modelo tiny --dispositivo mps --sin-red
./main.command install openai
./main.command --motor openai --modelo small --dispositivo cpu
```

Instala solo el motor que necesitas. `install` conserva los paquetes ya presentes. `--motor auto` elige entre los instalados, con preferencia por OpenAI donde está soportado. `--dispositivo auto` intenta CUDA si está disponible y usa CPU en los demás casos. Ante un fallo de aceleración previsto se avisa y se reintenta en CPU. El JSON registra el dispositivo efectivo. `--vad` filtra silencios con faster-whisper.

| Equipo | Ruta recomendada |
| --- | --- |
| Windows x64, CPU Intel o AMD | OpenAI en CPU o faster-whisper en INT8. |
| Windows con NVIDIA | `--dispositivo cuda` requiere controladores y bibliotecas compatibles con el motor. El instalador no modifica controladores. Consulta [PyTorch](https://pytorch.org/get-started/locally/) o [CTranslate2](https://opennmt.net/CTranslate2/installation.html). |
| Mac Apple Silicon, macOS 14 o posterior | CPU con cualquiera de los motores. [MPS experimental](https://opennmt.net/CTranslate2/hardware_support.html) con `--motor faster --dispositivo mps`. |
| Mac Intel, macOS 13 o posterior | faster-whisper en CPU. El instalador evita paquetes antiguos de PyTorch. |
| Windows ARM64 nativo | Ruta experimental con faster-whisper. Se verificó la disponibilidad de paquetes binarios, queda pendiente probar en hardware ARM64. |

El instalador admite CPython 3.11 y 3.12 de 64 bits. Los dos motores usan FFmpeg para leer pistas locales. Si falta el ejecutable, faster-whisper utiliza las [bibliotecas incluidas en PyAV](https://pyav.org/docs/stable/overview/installation.html) en un proceso aislado. OpenAI y la instalación de pyannote requieren FFmpeg externo. `descargar` prepara la caché sin transcribir. Cada motor tiene sus propios pesos. `--sin-red` exige que los modelos necesarios estén en caché y `--con-red` permite prepararlos de nuevo. Las ubicaciones habituales son `~/.cache/whisper` y `~/.cache/huggingface/hub`. Se respetan `XDG_CACHE_HOME`, `HF_HOME` y `HF_HUB_CACHE` según corresponda.

### Varios interlocutores

Elige **un modo**. Ninguno reconoce la identidad de una persona. Las etiquetas comienzan de nuevo en cada archivo.

**Turnos de voz sin cuenta.** El perfil Reunión ofrece instalar el complemento desde el menú al encontrar trabajo pendiente. En terminal puedes prepararlo por separado.

```bash
./main.command install faster --turnos
./main.command descargar --motor faster --modelo small --turnos
./main.command --perfil reunion --motor faster --sin-red --min-voces 2 --max-voces 2
```

`--turnos` agrupa fragmentos de voz con [WeSpeaker ResNet34-LM](https://huggingface.co/wespeaker/wespeaker-voxceleb-resnet34-LM) del proyecto WeSpeaker, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/), exportación ONNX sin modificar de unos 27 MB. Usa las pausas y los tiempos de Whisper. Los vectores solo se usan en memoria durante el archivo. Si desconoces el número de voces, omite los límites. El modo es experimental. Voces parecidas, interrupciones breves, ruido y habla simultánea pueden confundirlo.

**Diarización con pyannote.audio.** Requiere una plataforma compatible con PyTorch. Acepta las condiciones de [Community-1](https://huggingface.co/pyannote/speaker-diarization-community-1) y facilita un token de lectura mediante la variable de entorno `HF_TOKEN` solo durante la descarga inicial. No lo incluyas en archivos del proyecto. El procesamiento se ejecuta localmente en CPU.

```bash
./main.command install openai --diarizacion
./main.command descargar --modelo small --motor openai --diarizacion
./main.command --perfil reunion --motor openai --diarizacion --sin-red
```

Se asigna la voz con mayor coincidencia temporal. Se advierte si hay solapamientos o atribuciones inciertas. Revisa las etiquetas antes de usar `--nombre "1=Moderación" --nombre "2=Invitado"`. Los nombres son asignaciones manuales. La transcripción convencional funciona sin estos complementos.

**Una voz por canal.** Si una pista estéreo tiene una voz a la izquierda y otra a la derecha, usa `--canales --tiempos`. Cada canal se transcribe por separado y las intervenciones se ordenan por tiempo. No lo uses para una mezcla estéreo de las mismas voces.

## Resultados y privacidad

Se admiten MP3, WAV, M4A, AAC, OGG, Opus, FLAC, WMA, MP4, MOV, MKV, AVI, WebM, AIFF, M4B, M4V, OGA, OGV, MPEG, AMR y CAF con una pista de audio decodificable. Se toma la primera pista de audio.

| Formato | Contenido |
| --- | --- |
| `txt` | Texto UTF-8. Añade `--tiempos` para ver los intervalos por segmento. |
| `md` | Párrafos y etiquetas para lectura. |
| `json` | Texto del motor, idioma, segmentos, voces, dispositivo y avisos. Añade `--palabras` para conservar tiempos por palabra. |
| `srt` y `vtt` | Subtítulos con los intervalos por segmento. |
| `csv` | Una fila por segmento. Se antepone un apóstrofo a celdas que podrían activar fórmulas. El JSON conserva el contenido original. |

Cada resultado tiene un archivo `*.whisper.json` que permite comprobar la ruta de origen, el contenido, la configuración y las salidas mediante huellas SHA-256. Mantenlo junto a los resultados. El programa escribe cada archivo de forma atómica y publica este manifiesto al final. Un fallo puede dejar formatos ya publicados, pero el lote siguiente detecta que falta el conjunto completo.

Si cambias de modelo, modificas el audio, editas el TXT o utilizas `--reprocesar`, se conservan las versiones previas. Por ejemplo, `clase.txt` puede convivir con `clase.mp3.txt` y `clase.mp3.2.txt`. La salida es plana incluso con `--recursivo`. Solo un proceso puede escribir en la misma carpeta a la vez. En Mac el destino debe admitir enlaces físicos, como ocurre en APFS.

El programa no sube audios ni transcripciones. Las descargas de paquetes y pesos contactan a sus proveedores. Se desactiva la telemetría del Hub y de pyannote. Los resultados son archivos locales sin cifrado propio. Para material sensible, evita carpetas sincronizadas, comparte únicamente lo necesario y revisa los nombres y subtítulos. El historial de la terminal puede conservar argumentos como `--nombre` y `--prompt`. Git ignora `input/`, `output/` y las preferencias locales. Si usas otro destino, verifica qué archivos publicarías. Mantén FFmpeg actualizado y procesa únicamente medios de confianza.

## Preferencias, diagnóstico y actualización

```bash
./main.command --perfil equilibrado --idioma es --formatos txt,json --guardar
./main.command --config "preferencias.json" --no-interactivo
./main.command --sin-config --simular
```

`--guardar` también ejecuta el lote y escribe `.whisper-util.json` en el proyecto. Para usar un perfil propio, copia ese archivo fuera del repositorio y pásalo con `--config`. Los parámetros explícitos prevalecen sobre el perfil y el perfil sobre las preferencias. No se guardan rutas, nombres, contexto, tokens ni la orden de reprocesar.

| Síntoma | Acción |
| --- | --- |
| El programa no arranca o falla una importación | Ejecuta `doctor`. Repite `install` con el motor elegido. Si persiste, cierra otras ejecuciones y usa `repair faster` o `repair openai`. |
| Entorno dañado | `repair` crea un entorno limpio y conserva el anterior en `.venv.backup-…`. Si falla, intenta restaurarlo. Vuelve a indicar los complementos que necesites. |
| Sin audio o archivo dañado | Comprueba que el vídeo tenga sonido. Revisa el resumen del lote. Los demás archivos pueden terminar igualmente. |
| Falta un modelo o no coincide su SHA-256 | Comprueba si está conectado el disco de caché. Aparta la copia dañada solo tras identificarla y vuelve a usar `descargar` con conexión. |
| Preferencias incompatibles | Abre `--sin-config --menu` o corrige el JSON. |
| Conflicto de escritura | Espera a que termine el otro proceso o usa un destino distinto. El archivo `.whisper.lock` puede permanecer vacío después de terminar. |

### Cómo actualizar

Si utilizas Git, guarda antes tus modificaciones, ejecuta `git pull --ff-only` y repite `install` con el motor y los complementos deseados. Si usas un ZIP, extrae la nueva versión en otra carpeta y conserva los originales y resultados. Mantener las rutas del audio permite reconocer el trabajo anterior. No copies `.venv` entre carpetas.

Consulta los [cambios de esta versión](CHANGELOG.md) y las [decisiones técnicas, pruebas y mediciones](docs/validacion.md).
