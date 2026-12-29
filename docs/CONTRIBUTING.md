# How we work

## Branches and pull requests

- `main` is protected: nobody pushes directly.
- Each task on its own branch: `d/dwis-discovery`, `c/stick-slip-control`, `e/csv-dashboard`
  (prefix = team letter).
- When done: a pull request with a short description of what changes and how it was tested.
- Reviewed by at least **one other person**. CI (GitHub Actions) must be green.

## Issues and board

- One issue per task, with a team label: `A-drilling`, `B-twin`,
  `C-control`, `D-software`, `E-hmi`. Useful extra labels: `safety`, `blocked`,
  `committee-question`.
- Board (GitHub Projects) with columns: To do · In progress · In review · Done.

## GitHub repository setup (one time only)

1. Create the organization (e.g. `drillbotics-uba`) and a **private** repo.
2. Settings → Branches → rule for `main`: require a pull request and 1 approval, and
   require the CI status checks to pass (they show up after the first CI run).
3. Create the labels above.
4. Invite the members.

## First push

```bash
git init
git add .
git commit -m "Initial structure: OPC UA interface, supervisor, logging and tests"
git branch -M main
git remote add origin https://github.com/<organization>/drillbotics-uba.git
git push -u origin main
```

## Before every commit

- `ruff check .` and `pytest` green.
- No keys, `.env` or run CSVs (already in `.gitignore`).
- If you changed limits or thresholds, say so in the PR: they affect safety.
