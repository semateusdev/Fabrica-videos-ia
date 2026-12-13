# Ejecutar la fabrica desde PowerShell

Abre PowerShell en la carpeta del proyecto:

```powershell
cd "$env:USERPROFILE\Comfy-auto"
.\fabrica.cmd --help
```

El lanzador usa el Python existente en `.venv-lora`. Ollama y ComfyUI deben estar disponibles para producción. El modelo remoto necesita `OPENROUTER_API_KEY`; la investigación externa es opcional. No descarga modelos ni inicia servicios automáticamente.

## Inicio de escritorio

Haz doble clic en `Fabrica de Videos.exe` en la raíz del proyecto. El lanzador reutiliza los servicios que ya estén activos o inicia el backend en `127.0.0.1:8765` y la interfaz Angular en `127.0.0.1:4200`; espera a que ambos respondan y abre el navegador. Si falla, muestra el motivo y la carpeta del registro.

Los servicios siguen activos si cierras la ventana del lanzador. Usa **Detener fábrica** para apagarlos. Los registros y scripts de arranque temporales están en `%TEMP%\FabricaVideos`. El lanzador reutiliza ComfyUI si ya responde; si no, inicia la instalación local de Comfy Desktop y espera hasta 180 segundos a que esté listo. Si no puede iniciarlo, abre igualmente la interfaz con una advertencia visible. No inicia Ollama, no descarga modelos y no modifica proyectos ni medios.

Para recompilarlo tras cambiar el lanzador:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\desktop\launcher\build.ps1
```

## Colombia de Antano

```powershell
.\fabrica.cmd --tema "Historia del tranvia de Bogota" --nombre tranvia --escenas 3 --duracion 5
```

`--tema` selecciona Colombia automáticamente; también puedes indicar `--flujo colombia`. El nombre es opcional; por defecto son tres escenas y 10 segundos solicitados por escena. El flujo planifica, genera con MiniMax H3 directo y monta el video con rótulo de reconstrucción con IA. La duración real puede superar ligeramente la solicitada por el ajuste de fotogramas: `--duracion 5` produce aproximadamente 5,17 segundos. Para solo planificar sin investigación externa añade `--plan-only --no-research`.

## Timo

```powershell
.\fabrica.cmd --flujo timo --nombre aventura --historia .\historia.txt --escenas 2 --duracion 10
```

La historia debe estar en un archivo UTF-8. La validacion de imagenes usa el comportamiento existente; para desactivarla expresamente, agrega `--no-validar-imagenes`.

## Reanudar un proyecto

```powershell
.\fabrica.cmd --reanudar ".\proyectos\colombia_antano\nombre_del_proyecto"
```

Se mantienen las banderas anteriores (`--channel`, `--topic`, `--name`, `--story-file`, `--scenes`, `--duration`, `--resume`, `--validate-images` y `--no-validate-images`). El lanzador cambia al directorio del proyecto; las rutas relativas se interpretan desde allí. Los proyectos existentes no se sobrescriben al crear otro con el mismo nombre.

## Acceso desde otro dispositivo por Tailscale

El uso local normal no cambia: `.\start-local.ps1` mantiene el frontend en `http://127.0.0.1:4200` y el backend en `127.0.0.1:8765`. Para abrir la misma aplicación desde un equipo, teléfono o tableta conectado a tu tailnet:

```powershell
.\start-tailscale.ps1
```

El lanzador detecta la IPv4 de Tailscale (`100.64.0.0/10`), inicia un gateway limitado a esa interfaz y levanta Angular en un puerto libre desde 4201. Mantiene el backend en loopback y no publica la aplicación en la red local. Si la detección automática falla, indica los datos explícitamente:

```powershell
.\start-tailscale.ps1 -TailscaleIp 100.x.y.z -TailscaleName equipo.tailnet.ts.net -FrontendPort 4201
```

Abre en el otro dispositivo la URL `Tailscale` o `MagicDNS` que imprime la consola. El gateway acepta solo ese host, la IP y el origen del frontend; el backend sigue rechazando clientes remotos directos. No añade autenticación propia ni TLS: el acceso queda limitado por la pertenencia al tailnet y sus ACL de Tailscale. No uses esta ruta para exponer la aplicación a Internet.
