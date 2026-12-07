# HMI · Interfaz del operador (Equipo E)

Lugar de trabajo del Equipo E. Punto de partida sugerido:

1. Un primer dashboard que **lea el CSV** de una corrida (`corridas/drilling_timeseries.csv`)
   y muestre parámetros, trayectoria y alarmas.
2. Después, conectarlo en vivo al lazo (decisión D-009: mismo proceso, WebSocket o REST).

Referencias: bocetos de las 7 pantallas en Figma y el doc del Equipo E en el Drive.
Columnas disponibles del CSV: ver `logging_csv/writer.py` (`COLUMNAS`).
