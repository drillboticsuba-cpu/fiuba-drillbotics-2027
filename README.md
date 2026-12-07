# Drillbotics UBA · Sistema de perforación autónoma

Equipo de la **Facultad de Ingeniería de la Universidad de Buenos Aires (FIUBA)** en
**Drillbotics 2027**, modalidad virtual (Mode V).

Nuestro sistema se conecta como **cliente OPC UA** al servidor que Drillbotics entrega
en **Docker** junto al simulador **OpenLab**, encuentra las señales por su significado
**D-WIS** (nunca por identificadores fijos) y no envía ninguna orden sin pasar por un
**supervisor de seguridad**.

![Arquitectura](docs/img/arquitectura.jpg)

## Estructura

```
config/        configuración sin secretos (endpoint, señales, límites, alarmas)
interface/     cliente OPC UA + descubrimiento de señales D-WIS          (Equipo D)
data/          conversiones de unidades                                  (Equipo D)
safety/        supervisor de seguridad y detectores de alarmas           (D + C)
logging_csv/   registro de la corrida en CSV, hora UTC                   (Equipo D)
control/       lógica de control; hay un ejemplo simple                  (Equipo C)
hmi/           interfaz del operador                                     (Equipo E)
sandbox/       pruebas con la API directa de OpenLab (NO es el sistema real)
tests/         servidor OPC UA de práctica y pruebas automáticas
docs/          arquitectura, decisiones y cómo contribuir
main.py        lazo principal
```

## Instalación

Requisitos: **Git**, **Python 3.11 o superior**, **Docker Desktop** (para el servidor
oficial cuando se publique) y VS Code con la extensión de Python.

```bash
git clone <url-del-repo>
cd drillbotics-uba
python -m venv .venv
# Windows: .venv\Scripts\activate     ·     Linux/Mac: source .venv/bin/activate
pip install -r requirements.txt
```

## Primeros pasos

**1. Correr las pruebas** (no necesitan nada más):

```bash
pytest
```

**2. Probar el lazo completo contra el servidor de práctica** (dos terminales):

```bash
python -m tests.servidor_practica          # terminal 1: servidor OPC UA de práctica
python main.py --segundos 60               # terminal 2: nuestro sistema
```

Se genera `corridas/drilling_timeseries.csv` y al final se imprimen los eventos del
supervisor.

**3. Probar OpenLab (sandbox)**: ver [`sandbox/openlab/README.md`](sandbox/openlab/README.md).

## Reglas importantes

- **Nada de secretos en el repo.** Credenciales en `.env` o en el llavero del sistema.
  `.env`, `config.local.yaml` y los CSV de corridas están en `.gitignore`.
- **Nada del sistema real sobre la API de OpenLab.** Eso queda en `sandbox/`: la
  competencia evalúa la conexión por OPC UA + D-WIS (guía 2027, §7.2).
- **Toda orden pasa por `safety/supervisor.py`.**
- Límites, umbrales y estado seguro en `config/config.yaml` son **provisorios** hasta
  que los definan los equipos A, B y C.

## Estado

- [x] Arquitectura por capas y decisiones (ver `docs/`)
- [x] Cliente OPC UA con descubrimiento D-WIS, probado contra el servidor de práctica
- [x] Supervisor de seguridad, alarmas de caudal y torque, registro CSV, con pruebas
- [ ] Probar contra la imagen Docker oficial (pendiente de publicación)
- [ ] Límites y estado seguro definitivos (A, B, C)
- [ ] Suscripciones OPC UA a 5–10 Hz (hoy: lectura directa en cada ciclo)
- [ ] Plantilla oficial de columnas del CSV
- [ ] Dashboard (Equipo E)

## Referencias

- [Drillbotics 2027 Competition Guidelines v1.2](https://drillbotics.com/wp-content/uploads/2026/10/Drillbotics_2027_Competition_Guidelines_v1.2.pdf)
- [OpenLab · tutoriales](https://openlab.app/tutorials/)
- [D-WIS · Semantic of Drilling Real-time Signals](https://d-wis.github.io/SemanticDrillingRTSignalsWeb.htm)
- [asyncua](https://opcua-asyncio.readthedocs.io/)
- [Open Source Drilling Community](https://github.com/Open-Source-Drilling-Community)
