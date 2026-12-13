# Guía de publicaciones y autorización por Telegram

Esta guía explica cómo preparar, autorizar, programar y verificar la publicación de un video ya generado. No se regenera ningún video y no se publica nada sin una autorización explícita.

## 1. Preparar un video existente

1. Abre **Biblioteca** o **Publicaciones**.
2. En una tarjeta con estado **Completado** pulsa **Preparar publicación**, o en el centro abre la pestaña **Listos para preparar** y pulsa **Preparar publicación**.
3. Selecciona las plataformas disponibles y confirma. Se crea un registro independiente por plataforma; todos quedan en **Falta autorización** (o **Acción manual** en TikTok).
4. Revisa y edita título, descripción y hashtags. El agente local de Ollama propone un título y una descripción adaptados a cada plataforma, con hashtags, tanto al terminar una producción como al preparar videos históricos; si no hay analíticas almacenadas, el horario recomendado es una heurística documentada y no una predicción de audiencia.

Si el video se generó antes de conectar las cuentas, abre la publicación en **Publicaciones**, usa **Cuenta de destino** para vincular una cuenta ya conectada y pulsa **Vincular cuenta**. Cambiar la cuenta invalida la autorización anterior; revisa el texto y vuelve a autorizar. No es necesario regenerar el video. La lista solo muestra cuentas conectadas con permiso suficiente para esa plataforma y explica el motivo cuando una no está disponible.

Los videos se descubren desde el registro de proyectos: deben tener `proyecto.json` con estado completado y una exportación final legible. No se vuelve a ejecutar producción. Las plataformas sin cuenta conectada o sin permiso suficiente aparecen deshabilitadas con su motivo.

## 2. Modos por canal

- **MANUAL**: solo se publica cuando envías la orden explícita.
- **APPROVAL_REQUIRED** (predeterminado en canales nuevos): prepara propuestas y espera tu autorización.
- **AUTOMATIC**: solo YouTube y Facebook, y solo si el canal ya tenía consentimiento automático explícito. No se activa solo.

Cada plataforma se configura por separado. Si cambias cuenta, visibilidad o texto, la autorización anterior deja de ser válida y debes autorizar de nuevo.

## 3. Autorizar y ejecutar

En el detalle de una publicación:

1. Define visibilidad y, si deseas, una hora personalizada en la zona horaria del canal.
2. Pulsa **Autorizar**. La autorización fija el video, la cuenta, el texto, la visibilidad y la intención de programación.
3. Elige **Publicar ahora**, **Programar** o, en TikTok, **Enviar borrador a TikTok**.
4. Las publicaciones programadas usan el planificador persistente y sobreviven a reinicios. Puedes reprogramar, cancelar o reintentar fallos recuperables. Un resultado incierto debe revisarse en la plataforma antes de reintentar.

**TikTok:** la carga envía un borrador a la bandeja de TikTok. La publicación final se realiza dentro de TikTok. Una carga correcta nunca se muestra como publicación confirmada.

## 4. Autorizar desde Telegram

1. Verifica el bot y el destinatario en **Configuración → Integración de Telegram** y activa las notificaciones.
2. Al preparar un video se envía una propuesta con título, canales, destinos, textos, horarios y estado.
3. Usa los botones **Autorizar y programar**, **Publicar ahora**, **Seleccionar plataformas**, **Ver video**, **Posponer** o **Rechazar**.
4. Antes de publicar, el bot muestra una confirmación con el video, las cuentas, la visibilidad y el horario exactos.
5. Solo el destinatario verificado puede actuar. Los botones caducan, los clics repetidos no duplican publicaciones y la propuesta se actualiza con el resultado.

El bot funciona con sondeo local de la API oficial de Telegram; no necesita hosting público. **Ver video** solo se envía si lo solicitas y si el archivo respeta el límite de Telegram.

## 5. Notificaciones

La aplicación y Telegram informan sobre video listo, autorización aceptada, programación, inicio, confirmación, fallo, autorización de cuenta vencida y finalización pendiente en TikTok. Los eventos se deduplican para evitar avisos repetidos.

## 6. Límites y seguridad

- No se publica contenido real durante las pruebas automáticas.
- No se exponen rutas locales, credenciales ni tokens.
- Los permisos faltantes deshabilitan las acciones incompatibles con un mensaje claro.
- Si una carga o publicación queda ambigua, no se reintenta automáticamente.


## 7. Diagnóstico de errores recientes

- **YouTube indica que la cuenta, el video o la configuración requiere revisión.** La configuración del canal cambió después de preparar el video. Pulsa **Autorizar** y luego **Programar** o **Publicar ahora**. La nueva autorización se vincula automáticamente a la revisión actual; no necesitas regenerar el video.
- **YouTube indica permiso de carga.** Vuelve a conectar YouTube con el permiso de carga de videos.
- **YouTube indica clasificación de audiencia.** Define la clasificación en **Canales - Publicación** antes de autorizar.
- **Telegram no envía el video.** El mensaje ahora indica la causa real: archivo mayor a 50 MB, formato no compatible, chat no disponible o token inválido. **Ver video** solo funciona si el video respeta el límite de Telegram.
- **Telegram no envía el texto.** Usa **Enviar texto y hashtags por Telegram**; se envía como mensaje independiente para copiar y pegar sin mezclarlo con el video.
- La autorización anterior deja de ser válida cuando cambia el texto, la cuenta o la configuración del canal. Vuelve a autorizar antes de ejecutar.
