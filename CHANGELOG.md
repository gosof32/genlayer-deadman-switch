# Changelog

All notable changes to this project will be documented in this file.

## Unreleased

## v0.1.0 — 2026-11-30

Initial build (local only — not deployed, not submitted anywhere).

- `contracts/deadman_switch.py`: `DeadmanSwitch` — deposit GEN, name a beneficiary and a
  public activity source (`atom` feed or `text` page). `create_switch` (payable),
  `ping`, `check` (consensus read, 1/hour), `release` (anyone, `TRIGGERED` only),
  `cancel` (owner, `ARMED` only), views `get_switch`, `list_switches`, `switches_of`,
  `get_check_history`, `check_source_url`, `is_active`, `get_stats`, `get_config`.
- Consensus: leader reads the source; validators must agree on strict equality of
  `(status, source_kind, last_activity, body_sha256)`; text readings additionally require
  the leader's quote verbatim on the validator's own page. `UNREADABLE` never triggers.
- `tests/direct/`: direct-mode suite (create validation, ping, check ACTIVE/INACTIVE/
  UNREADABLE on both kinds, saved-by-ping, release/cancel, consensus unit tests, views).
  Fixtures: verbatim real GitHub Atom feed (`github_gosof32_atom.xml`, fetched 2026-11-30)
  plus synthetic edge-case feeds and profile pages.
- `scripts/deploy-seed-studionet.mjs`: deploy + seed a demo switch on Studionet (dry-run
  plan mode, throwaway-key funding, state in `deployments/studionet.json`).

Verification done in this environment (2026-11-30):

- `python3 -m py_compile contracts/deadman_switch.py` — passed.
- `node --check scripts/deploy-seed-studionet.mjs` — passed.
- The direct-mode test suite could NOT be run here: `pytest`, `genlayer-test` and the
  GenVM are not installed, and the npm/pip registries are unreachable from this VM, so
  nothing was installed. Run `pip install -r requirements-dev.txt && pytest -q` on a
  machine with registry access before trusting the suite. No test results are claimed.
