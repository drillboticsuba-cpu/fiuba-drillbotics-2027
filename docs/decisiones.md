# Registro de decisiones (Equipo D)

| ID | Decisión | Alternativas | Criterio | Estado |
|---|---|---|---|---|
| D-003 | Python 3.11+ con `asyncua` | C#/.NET (OPC Foundation), MATLAB | Código abierto, costo cero, fácil para otras carreras | Propuesta |
| D-006 | Suscripciones OPC UA a 5–10 Hz, lectura directa de respaldo | Solo lectura periódica | Latencia y carga | Propuesta (hoy: lectura directa) |
| D-007 | Estado seguro: perforación OFF, WOB 0, RPM 0, circulación mínima | Detener rotación / mantener circulación / levantar del fondo | Seguridad del pozo | **Pendiente con Equipo C** |
| D-008 | Despliegue: entorno virtual de Python | Contenedor Docker propio | Reproducibilidad el día de la prueba | Pendiente |
| D-009 | Comunicación hacia el dashboard | Mismo proceso / WebSocket / REST | Latencia y simplicidad para E | Pendiente con Equipo E |
| D-010 | Repositorio privado en GitHub | GitLab FIUBA | Privacidad (§3) | Adoptada |
| D-011 | Carpeta `logging_csv` (no `logging`) | — | No tapar el módulo `logging` de Python | Adoptada |
| D-012 | Alarma de caudal con estabilización y persistencia | Diferencia instantánea | El primer prototipo dio falsa alarma al arrancar bombas | Adoptada |

Para agregar una decisión: nueva fila con el siguiente ID, en un pull request.
