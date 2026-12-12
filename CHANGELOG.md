# Cambios

## 12 de diciembre de 2026

- El doble clic ofrece preparar o reparar el entorno y abre un menú. Los argumentos de terminal se transmiten sin pausas.
- La CLI parte de `base` con detección del idioma. Antes seleccionaba `large` y español. Para conservar esos parámetros usa `--modelo large --idioma Spanish`.
- Se puede elegir entre OpenAI Whisper y faster-whisper. Cuando falta el ejecutable FFmpeg, faster-whisper utiliza su propia distribución de las bibliotecas de decodificación. Se añadieron diagnóstico, preparación de modelos, modo sin red y preferencias locales.
- Se incorporaron turnos experimentales con WeSpeaker, diarización opcional con pyannote y separación por canal estéreo.
- Los lotes admiten rutas individuales, subcarpetas, simulación y bloques de audio. Se añadieron Markdown, JSON, SRT, VTT y CSV, además del TXT.
- La omisión de trabajos completos usa un manifiesto. Un TXT antiguo queda intacto y puede aparecer una versión nueva. `--reprocesar` conserva las versiones anteriores.
- Se añadieron pruebas y verificación continua para Windows y macOS. Consulta la [guía de uso](readme.md) y las [mediciones](docs/validacion.md).
