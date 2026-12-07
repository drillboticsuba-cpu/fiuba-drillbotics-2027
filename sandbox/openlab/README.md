# Sandbox OpenLab

Pruebas con la **API directa de OpenLab** para aprender cómo responde el simulador.
**No es el sistema real**: la competencia evalúa la conexión por OPC UA + D-WIS.

## Preparar

1. Crear una cuenta de prueba en OpenLab (tutorial "Create an Account").
2. En live.openlab.app → User settings → **Generate Python login script**
   (crea una API key nueva y reemplaza la anterior).
3. Elegir una opción para las credenciales:
   - **Llavero del sistema (recomendado):** la primera vez que corras un script, te
     las pide y las guarda.
   - **Archivo `.env`** en la raíz del repo (copiá `.env.example`). Está en
     `.gitignore`: nunca se sube.

## Scripts

| Script | Qué hace |
|---|---|
| `01_conectar.py` | Se conecta y confirma que las credenciales funcionan |
| `02_tocar_fondo_y_perforar.py` | Baja la sarta hasta el fondo, perfora con el controlador de ejemplo y el supervisor, y guarda `corridas/openlab_sandbox.csv` |

```bash
python sandbox/openlab/01_conectar.py
python sandbox/openlab/02_tocar_fondo_y_perforar.py
```

## Lo que aprendimos del primer prototipo (notebook de Colab)

- **Tocar fondo primero.** La simulación arranca con el trépano 50 m arriba del
  fondo; sin bajar la sarta, el torque y el ROP dan 0.
- **Nombres de set-points.** Escribir `setpoints.RPM` no se reflejó en
  `current_setpoints()` (SurfaceRPM quedó en 0), y `DesiredWOB` necesita
  `WOBAutoDriller = True`. Usamos los nombres del tutorial oficial "WOB Auto Driller".
  **Verificar siempre con `sim.current_setpoints()`.**
- **Unidades SI:** caudal en m³/s, rotación en rev/s, fuerza en N, presión en Pa.
  Todas las conversiones están en `data/units.py`.
- **Alarma de caudal:** al arrancar las bombas el retorno tarda; comparar el valor
  instantáneo da falsas alarmas de kick.
- **Límites de la cuenta de prueba:** 1 simulación simultánea, 108.000 pasos,
  10 simulaciones guardadas. Siempre cerrar con `sim.stop()` (los scripts lo hacen
  en un `finally`).
- **Instalación:** `openlab` usa `pkg_resources`; si aparece `No module named 'pkg_resources'`,
  instalar `setuptools<81` (ya está en `requirements.txt`).
- Condiciones de uso: solo simulación y pruebas; citar a OpenLab si se publican resultados.

> `02_tocar_fondo_y_perforar.py` todavía **no se corrió contra OpenLab**: la primera
> persona que lo pruebe, que revise la salida de `current_setpoints()` y actualice
> este README con lo que encuentre.
