# Arquitectura

![Arquitectura](img/arquitectura.jpg)

## Dos mundos separados

- **Lo que nos dan:** un contenedor Docker con el simulador OpenLab y un servidor
  OPC UA cuyas señales tienen nombres y unidades D-WIS.
- **Lo que hacemos:** una aplicación que se conecta como cliente OPC UA, en la misma
  computadora, sin exponer nada a internet.

## Capas de nuestra aplicación

| Capa | Carpeta | Responsabilidad | Equipo |
|---|---|---|---|
| 1. Interfaz OPC UA + D-WIS | `interface/` | Conectar, descubrir señales, leer y escribir | D |
| 2. Datos | `data/` | Unidades, hora UTC, calidad | D |
| 3. Estimación y control | `control/` | Proponer set-points | C (+A) |
| 4. Supervisor de seguridad | `safety/` | Límites, tasa de cambio, watchdog, estado seguro | D + C |
| 5. Registro | `logging_csv/` | CSV ≥ 1 Hz, UTC con milisegundos | D |
| 6. HMI | `hmi/` | Lo que ve y decide el operador | E |

Regla central: **el control propone, el supervisor autoriza.** Ninguna orden llega
al simulador sin pasar por `SafetySupervisor.authorize()`.

## Secuencia de arranque (`main.py`)

1. Conectar al endpoint (desde `config/config.yaml`).
2. Recorrer el servidor y emparejar cada señal por nombre, unidad y permisos.
   Si falta una obligatoria, **no se arranca** y se informa cuál.
3. Escribir valores seguros (perforación apagada).
4. Liberar el estado seguro (en competencia: confirmación del operador).
5. Lazo: leer → detectar alarmas → proponer → autorizar → escribir → registrar.
6. Al terminar, por fin, Ctrl+C o error: volver a escribir el estado seguro.

## Qué pide la guía 2027 (v1.2, 23/10/2026) y dónde está cubierto

| Requisito | Sección | Dónde |
|---|---|---|
| Cliente del servidor OPC UA dockerizado con D-WIS | §7.2 | `interface/client.py` |
| Prohibido fijar IDs de nodo; verificar lectura/escritura al iniciar | §7.2 | `interface/discovery.py` |
| CSV ≥ 1 Hz, UTC ISO-8601 con ms | §7.2 | `logging_csv/writer.py` |
| Documentar período del lazo y latencias | §7.2 | `PlantInterface.measure_latency()` (falta usarlo con el servidor oficial) |
| Diseño modular con APIs | §7.6 | estructura de carpetas |
| Sin secretos en repos, IA offline | §3 | `.gitignore`, `.env` |

## Señales de seguridad que vigila el supervisor

- **Caudal de entrada vs. salida:** kick (sale más) o pérdida (sale menos). Con
  período de estabilización al cambiar las bombas y persistencia de varios segundos,
  para no dar falsas alarmas.
- **Torque:** oscilación pico a pico en una ventana → posible stick-slip.
- A sumar: volumen de piletas, SPP, hookload.
