# Cómo trabajamos

## Ramas y pull requests

- `main` está protegida: nadie sube directo.
- Cada tarea en una rama: `d/descubrimiento-dwis`, `c/control-stick-slip`, `e/dashboard-csv`
  (prefijo = letra del equipo).
- Al terminar: pull request con descripción corta de qué cambia y cómo se probó.
- Lo revisa al menos **otra persona**. Las pruebas (`pytest`) tienen que pasar.

## Issues y tablero

- Una issue por tarea, con etiqueta de equipo: `A-perforacion`, `B-gemelo`,
  `C-control`, `D-software`, `E-hmi`. Etiquetas extra útiles: `seguridad`, `bloqueado`,
  `pregunta-comite`.
- Tablero (GitHub Projects) con columnas: Por hacer · En curso · En revisión · Hecho.

## Configuración del repositorio en GitHub (una sola vez)

1. Crear la organización (p. ej. `drillbotics-uba`) y el repo **privado**.
2. Settings → Branches → regla para `main`: exigir pull request y 1 aprobación.
3. Crear las etiquetas de arriba.
4. Invitar a los integrantes.

## Primer push

```bash
git init
git add .
git commit -m "Estructura inicial: interfaz OPC UA, supervisor, registro y pruebas"
git branch -M main
git remote add origin https://github.com/<organizacion>/drillbotics-uba.git
git push -u origin main
```

## Antes de cada commit

- `pytest` en verde.
- Nada de claves, `.env` ni CSV de corridas (ya están en `.gitignore`).
- Si cambiaste límites o umbrales, decilo en el PR: afectan la seguridad.
