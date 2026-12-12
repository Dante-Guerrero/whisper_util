# Decisiones técnicas y validación

## Auditoría del 12 de diciembre de 2026

El punto de partida fue [435cdcf](https://github.com/Dante-Guerrero/whisper_util/commit/435cdcf1a725f285bbd28f7d65479754df7b9a86). Había dos commits, sin incidencias ni solicitudes de cambio previas. El programa enumeraba una carpeta, reconocía únicamente un TXT por nombre y cargaba OpenAI Whisper con el modelo `large` por defecto. El instalador elegía entre Python 3.9 y 3.13 sin comprobar las ruedas de cada arquitectura. No había una batería automatizada.

| Prioridad y hallazgo | Cambio y comprobación | Impacto | Esfuerzo | Riesgo que queda |
| --- | --- | --- | --- | --- |
| P0 · Entornos incompletos y diagnósticos tardíos | Instalación por motor, verificación de importaciones y `pip check`, reparación con respaldo. Pruebas de reinstalación, interrupción y reversión. | Alto | Medio | Medio. WinGet, Homebrew y las políticas del equipo varían. |
| P0 · Los lanzadores perdían argumentos y pausaban tareas automáticas | Lanzadores comunes, ayuda, menú, `doctor` y códigos de salida. Pruebas de procesos en rutas con espacios, Unicode y símbolos. | Alto | Medio | Bajo. Los intérpretes de comandos siguen requiriendo comillas. |
| P0 · Descarga grande por defecto | Sugerencia según RAM y caché, perfiles y preferencias validadas. Pruebas de precedencia y de recuperación de configuración dañada. | Alto | Bajo | Bajo. La sugerencia no mide la calidad del audio. |
| P1 · Colisiones y TXT incompletos | Huellas SHA-256, nuevas versiones, bloqueo del sistema y manifiesto final. Pruebas de carreras, ediciones, lotes interrumpidos y reintentos. | Alto | Medio | Medio. Verificar el contenido requiere leerlo de nuevo. |
| P1 · Un solo motor | Dos implementaciones tras una interfaz común. Audio sintético, modo sin red, recuperación en CPU y comparación en M4. | Alto | Medio | Medio. CUDA requiere un sistema NVIDIA compatible. |
| P1 · Conversaciones sin etiquetas | Turnos locales, canales separados y pyannote opcional. Ensayos de dos voces sintéticas y pruebas deterministas de solapamientos. | Alto | Alto | Alto. Se requiere revisión humana. Community-1 necesita acceso. |
| P1 · Texto sin tiempos ni estructura | Seis formatos, tiempos por palabra, traducción al inglés y VAD opcional. Pruebas de subtítulos, caracteres, intervalos y fórmulas en CSV. | Alto | Medio | Medio. La alineación por palabra es aproximada. |
| P1 · Memoria en sesiones largas | FFmpeg por bloques con desplazamiento de los tiempos. Prueba de 70 s y dos bloques con inferencia real. | Alto | Medio | Medio. Las fronteras de bloque pueden cortar frases. |
| P2 · Preparación para viajar sin conexión | Inventario y carga anticipada de los pesos, verificación de integridad y simulación. | Medio | Bajo | Bajo. Cada motor usa una caché específica. |

## Por qué estos motores

- [OpenAI Whisper](https://github.com/openai/whisper) conserva el motor original con PyTorch, sus modelos multilingües, traducción y alineación. Código y pesos MIT. En CPU utiliza FP32. Los tamaños grandes aumentan la RAM y la latencia.
- [faster-whisper](https://github.com/SYSTRAN/faster-whisper) usa CTranslate2. Permite CPU con INT8, tiempos por palabra y detección de voz sin instalar PyTorch. Tanto el motor como [CTranslate2](https://github.com/OpenNMT/CTranslate2) usan licencia MIT. Hay que preparar pesos distintos. En NVIDIA la [compatibilidad de CUDA y cuDNN](https://opennmt.net/CTranslate2/installation.html) depende de la versión. [MPS en CTranslate2](https://opennmt.net/CTranslate2/hardware_support.html) se solicita expresamente y es experimental.
- [whisper.cpp](https://github.com/ggml-org/whisper.cpp) (MIT) ofrece cuantización, Metal y Core ML. Su distribución nativa y formato de modelos añadirían otra cadena de instalación. [MLX Whisper](https://pypi.org/project/mlx-whisper/) (MIT) ofrece otra ruta local en Apple Silicon, pero no cubre Windows ni Mac Intel. Se priorizó medir MPS con el motor ya incorporado.
- [WhisperX](https://github.com/m-bain/whisperX) (BSD de dos cláusulas) combina transcripción, alineación fonética y diarización. Añade modelos de alineación dependientes del idioma. No se exige esa descarga para generar subtítulos. Las licencias de los pesos son independientes de la del código.
- [pyannote.audio](https://github.com/pyannote/pyannote-audio) (MIT) permite atribuir palabras a turnos exclusivos y señalar solapamientos. [Community-1](https://huggingface.co/pyannote/speaker-diarization-community-1) (CC BY 4.0) requiere aceptación y acceso. Para intervenciones separadas sin cuenta, [WeSpeaker](https://github.com/wenet-e2e/wespeaker) permite calcular vectores temporales sobre fragmentos de habla. Se usa el [modelo oficial de WeSpeaker](https://huggingface.co/wespeaker/wespeaker-voxceleb-resnet34-LM) con atribución [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). La agrupación local utiliza una heurística de similitud y medias esféricas. No entrena perfiles de identidad ni conserva los vectores.

Se mantienen archivos de dependencias por capacidad y `venv` con `pip` para aprovechar el Python del sistema. El instalador solicita paquetes binarios para las bibliotecas nativas principales. Se eligió CPython 3.11/3.12 de 64 bits por la disponibilidad de paquetes de [PyTorch](https://pypi.org/project/torch/), [CTranslate2](https://pypi.org/project/ctranslate2/4.9.3/), [ONNX Runtime](https://pypi.org/project/onnxruntime/1.23.2/) y [pyannote.audio](https://pypi.org/project/pyannote-audio/4.2.0/). Los paquetes transitivos pueden variar entre plataformas. El mínimo de Torch evita las versiones afectadas por [GHSA-rrmf-rvhw-rf47](https://github.com/advisories/GHSA-rrmf-rvhw-rf47). No se fuerza una versión antigua para equipos sin ruedas actuales. En Mac Intel se evita compilar FFmpeg desde fuente empleando PyAV con faster-whisper cuando el ejecutable no está disponible.

## Reproducción y límites de las pruebas

La [matriz rápida](../.github/workflows/ci.yml) corre en Windows x64 y macOS Apple Silicon con 3.11 y 3.12, y macOS Intel con 3.12. Prueba el lanzador sin motor, un entorno temporal con requisitos vacíos, los ciclos de error y las pruebas unitarias. Los casos con el ejecutable FFmpeg requieren que esté instalado. Las pruebas del decodificador alternativo se ejecutan con PyAV instalado en el entorno del ensayo con modelo real. Para probar también una instalación con paquetes reales y voz sintética, ejecuta **Verificación** en Actions con `real` activado. Se usa `tiny` con el complemento de turnos, se repite el lote sin conexión y no se publican los resultados de audio.

Desde la raíz del repositorio en macOS, con Python 3.12 disponible, ejecuta la batería sin descargar modelos.

```bash
PYTHONPATH=src python3.12 -B -m unittest discover -s tests -v
ruff check src tests scripts
ruff format --check src tests scripts
```

En Windows PowerShell usa `$env:PYTHONPATH = "src"` y `py -3.12 -B -m unittest discover -s tests -v`. El workflow especifica la versión de Ruff.

### Mediciones locales

Apple M4, 24 GiB de memoria unificada, macOS 27.0.1, Python 3.12.16, FFmpeg 9.0.2. OpenAI Whisper 20250625 con Torch 2.15.0 y faster-whisper 1.2.1 con CTranslate2 4.9.3. El [ensayo reproducible](../tests/benchmark_macos.py) genera una frase de 6,440 s en español con la voz Mónica de macOS, a 16 kHz mono. Usa pesos locales, solicita tiempos por palabra y mide con `perf_counter`. La carga incluye importaciones y verificación de pesos. Cada pasada incluye decodificación e inferencia sin exportar a disco.

| Motor y modelo | Dispositivo efectivo | Carga | Primera pasada | Mediana de las tres siguientes |
| --- | --- | ---: | ---: | ---: |
| OpenAI tiny | CPU | 0,800 s | 0,838 s | 0,281 s |
| faster tiny | CPU | 0,265 s | 0,327 s | 0,369 s |
| faster tiny | MPS | 0,275 s | 0,342 s | 0,305 s |
| OpenAI small | CPU | 3,277 s | 2,037 s | 1,413 s |

En esta muestra corta, OpenAI tiny tuvo la menor mediana y faster tiny cargó más rápido. Los parámetros de búsqueda y la precisión numérica de los motores difieren. Una frase sintética no mide la tasa de error en reuniones, el rendimiento sostenido ni la calidad en otros idiomas. La caché del sistema y la compilación inicial de MPS pueden cambiar el resultado.

Con el motor y los pesos correspondientes ya instalados se puede repetir cada medición por separado.

```bash
PYTHONPATH=src .venv/bin/python tests/benchmark_macos.py --motor openai --modelo tiny
PYTHONPATH=src .venv/bin/python tests/benchmark_macos.py --motor openai --modelo small
PYTHONPATH=src .venv/bin/python tests/benchmark_macos.py --motor faster --modelo tiny
PYTHONPATH=src .venv/bin/python tests/benchmark_macos.py --motor faster --modelo tiny --dispositivo mps
```

También se probó una conversación sintética de 14 s con una voz por canal y después mezclada en mono. WeSpeaker distinguió las dos voces en cuatro segmentos, tanto en automático como con dos voces indicadas. Es un ejemplo de funcionamiento con pausas claras. No determina la precisión en condiciones reales. Se verificó la instalación de pyannote.audio, la importación de `Pipeline`, el manejo de pesos ausentes y la atribución sobre turnos simulados. La inferencia con los pesos restringidos de Community-1 y las pruebas con NVIDIA quedan sin ejecutar.
