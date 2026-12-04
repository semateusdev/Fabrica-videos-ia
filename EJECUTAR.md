# Ejecutar la fabrica desde PowerShell

Abre PowerShell en la carpeta del proyecto:

```powershell
cd "$env:USERPROFILE\Comfy-auto"
.\fabrica.cmd --help
```

El lanzador usa el Python existente en `.venv-lora`. Ollama y ComfyUI deben estar disponibles para producción. El modelo remoto necesita `OPENROUTER_API_KEY`; la investigación externa es opcional. No descarga modelos ni inicia servicios automáticamente.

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
