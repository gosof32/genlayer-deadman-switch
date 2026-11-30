# Dead Man's Switch — a GenLayer Intelligent Contract

A wallet owner deposits GEN, names a beneficiary and a public activity source. If the
owner goes quiet — no activity on the source **and** no on-chain ping — for longer than
`inactivity_days`, anyone may trigger a check. Validators fetch the source and must
agree on the last-activity date; if the owner is inactive, the switch becomes
`TRIGGERED` and anyone may call `release` to send the full deposit to the beneficiary.
The owner may `ping` (reset the timer) or `cancel` (reclaim the deposit) while the
switch is `ARMED`.

No admin keys, no upgrade hooks, no fees. The only money moves are: deposit in (on
`create_switch`), release to the beneficiary, cancel refund to the owner.

## How consensus is used

* **Leader** (`check`): fetches the switch's `source_url`.
  - kind `"atom"`: GET the feed (e.g. a GitHub public Atom feed). Contract code parses it
    deterministically — the newest `<updated>` timestamp across all entries is the last
    activity. No model is involved.
  - kind `"text"`: render the page as text and ask an LLM for
    `{"last_activity": "YYYY-MM-DD", "quote": "..."}`. Contract code accepts the answer
    only if the quote occurs **verbatim** in the rendered page text (after
    whitespace/quote normalization), is at most 300 characters, and contains the reported
    date (ISO, or month name + day + year). The model's date is never trusted on its own.
* **Validator**: repeats the read on its own and votes yes only if the leader's result
  is well formed and its canonical tuple is **strictly equal** to its own:
  `(status, source_kind, last_activity, body_sha256)` — where `body_sha256` is the sha256
  of the normalized page/feed text. For text sources the leader's quote must also occur
  on the validator's own copy of the page. A leader that forges a date, a quote, or the
  hash is rejected. `UNREADABLE` results agree regardless of reason, so two validators
  that both fail (one gets a 503, the other a timeout) do not block each other.
* **After consensus**, the outcome is deterministic:
  - reading `ACTIVE` → switch stays `ARMED`, last activity recorded.
  - reading `INACTIVE` + ping within `inactivity_days` → stays `ARMED` (the ping saves it).
  - reading `INACTIVE` + ping stale → switch `TRIGGERED`.
  - reading `UNREADABLE` → recorded only. **An outage never triggers the switch.**

## Contract API

| Method | Who | Notes |
| --- | --- | --- |
| `create_switch(beneficiary, source_url, source_kind, inactivity_days)` payable | anyone | Validates beneficiary (address, not zero), `source_url` (plain https, public host, ≤300 chars), `source_kind` (`atom`/`text`), `inactivity_days` (1–365), deposit > 0. Returns the switch id. Max 10 switches per owner, 1 create/minute/owner, 500 switches total. |
| `ping(switch_id)` | owner, `ARMED` only | Sets `last_ping_at = now`. |
| `check(switch_id)` | anyone, `ARMED` only | At most once per hour per switch. Runs the consensus read; returns the outcome (`ACTIVE` / `INACTIVE` / `UNREADABLE`, `saved_by_ping`, `last_activity`, state before/after). |
| `release(switch_id)` | anyone, `TRIGGERED` only | Sends the full deposit to the beneficiary. Returns `{switch_id, status, beneficiary, amount}`. |
| `cancel(switch_id)` | owner, `ARMED` only | Refunds the full deposit to the owner. Returns `{switch_id, status, refunded}`. |
| `get_switch(switch_id)` | view | Full switch record, incl. computed `ping_fresh` / `activity_fresh`. |
| `list_switches(offset, limit)` | view | All switches, paged (limit capped at 50). |
| `switches_of(owner)` | view | Open (`ARMED` or `TRIGGERED`) switches of an owner. |
| `get_check_history(switch_id)` | view | Check entries, newest first (bounded to 20). |
| `check_source_url(source_url, source_kind)` | view | Dry-run the source validation before creating a switch. |
| `is_active(owner)` | view | True iff the owner has an `ARMED` switch with a fresh liveness signal (recent ping, or recent activity date from its last check). Before the first check only the ping counts. |
| `get_stats()` | view | Switch count, per-status counts, check counts, locked deposit. |
| `get_config()` | view | All limits and accepted values. |

## Repo layout

```
contracts/deadman_switch.py     # the contract (no-arg constructor)
tests/direct/                   # direct-mode tests (genlayer-test + pytest)
tests/fixtures/                 # real GitHub Atom feed (verbatim) + synthetic edge cases
scripts/deploy-seed-studionet.mjs   # deploy + seed a demo switch on Studionet
docs/sources.md                 # activity sources, fixture provenance, the fake-feed limitation
deployments/                    # studionet.json is written here by the deploy script
```

## Tests

```sh
pip install -r requirements-dev.txt   # genlayer-test==0.29.2, pytest>=8
pytest -q
```

The suite covers create validation (bad address / URL / kind / inactivity range / zero
deposit, per-owner limit, create interval), ping (owner only, resets timer), check
(`ACTIVE` / `INACTIVE` / `UNREADABLE` on both source kinds, saved-by-ping, check
interval, `UNREADABLE` never triggers), release (anyone, exact amount, double-release
rejected), cancel (owner only, exact refund, `ARMED` only), strict-equality consensus
helpers (unit-tested directly), and all views.

**Environment note:** the direct-mode suite needs `genlayer-test` (which pulls the
GenVM). It cannot run in an offline sandbox without the package installed; see
`CHANGELOG.md` for what was actually verified in this environment.

## Deploy (Studionet)

```sh
npm install
DRY_RUN=1 node scripts/deploy-seed-studionet.mjs   # print the plan, touch nothing
node scripts/deploy-seed-studionet.mjs             # deploy + seed a demo switch
CHECK=1 node scripts/deploy-seed-studionet.mjs     # also run check() once
```

The demo switch uses your public GitHub Atom feed by default
(`SOURCE_URL=https://github.com/<user>.atom`), `SOURCE_KIND=atom`,
`INACTIVITY_DAYS=30`, and a dust deposit (`DEPOSIT_GEN=0.000001`) on a throwaway key
funded by the Studionet faucet. For a real deposit, run with `PRIVATE_KEY` set to an
account holding test GEN and a larger `DEPOSIT_GEN`. State is saved to
`deployments/studionet.json`; re-running reuses the saved contract and switch.

You can also deploy from GenLayer Studio: upload `contracts/deadman_switch.py` (the
constructor takes no arguments), then call `create_switch` from the contract page.

## Limits, stated honestly

- **The source is owner-chosen and public.** A feed the owner controls can fake activity
  forever, so the switch only means something if the beneficiary accepts the source.
  See `docs/sources.md`. v2 direction: the beneficiary confirms the source on-chain
  before the switch arms.
- **Activity dates are what the source says.** For `"text"` sources the date comes from
  an LLM reading, gated by the verbatim-quote check; a page that stops showing dates
  (redesign, login wall) turns checks `UNREADABLE`, and the switch never triggers on
  `UNREADABLE`.
- **Atom staleness uses the newest entry's timestamp; text staleness uses the date.**
  A feed that never updates its `<updated>` values looks dead even if the owner is
  active elsewhere — the source must actually reflect activity.
- **One check per hour per switch.** A check that lands just before the deadline and
  returns `UNREADABLE` does not trigger the switch; the next check an hour later does.
- **The beneficiary address is fixed at creation.** If the beneficiary loses their key,
  the deposit can only go to that address (or back to the owner via `cancel` while
  `ARMED`).
