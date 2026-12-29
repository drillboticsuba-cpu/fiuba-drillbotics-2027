# HMI · Operator interface (Team E)

Team E's workspace. Suggested starting point:

1. A first dashboard that **reads the CSV** of a run (`runs/drilling_timeseries.csv`)
   and shows parameters, trajectory and alarms.
2. Then, connect it live to the loop (decision D-009: same process, WebSocket or REST).

References: sketches of the 7 screens in Figma and Team E's doc in the Drive.
Available CSV columns: see `logging_csv/writer.py` (`COLUMNS`). Besides the
measurements, each row has the formation layer at the bit, CCS, surface MSE, SSI,
the supervisor state (`AUTO` / `SAFE`) and the events of that cycle.
`docs/figures/make_figures.py` already plots a run CSV, as a starting point.
