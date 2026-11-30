# Activity sources

Dead Man's Switch reads the owner's public activity from a source URL the owner chooses
at `create_switch`. Two kinds are supported.

## Kind "atom" — deterministic, no model

The contract GETs the URL and parses the feed itself: the newest `<updated>` timestamp
across all entries is the last activity. Validators agree on strict equality of
`(status, source_kind, last_activity, body_sha256)`, so a leader cannot invent a date.

| Fixture | Fetched | HTTP | Content-Type | What the contract makes of it |
| --- | --- | --- | --- | --- |
| `tests/fixtures/github_gosof32_atom.xml` | 2026-11-30 ~15:48 UTC | 200 | `application/atom+xml; charset=utf-8` | newest `<updated>` = `2026-11-29T13:09:52Z`; 30 `<entry>` elements |
| `tests/fixtures/atom_no_entries.xml` | synthetic, hand-built | — | — | no `<updated>` at all → `UNREADABLE / no_activity_date` |
| `tests/fixtures/atom_future_date.xml` | synthetic, hand-built | — | — | newest entry `2027-06-01` → `UNREADABLE / future_date` |
| `tests/fixtures/atom_bad_dates.xml` | synthetic, hand-built | — | — | `<updated>not-a-date</updated>` → `UNREADABLE / bad_activity_date` |

The real feed was fetched verbatim with `curl -sS https://github.com/gosof32.atom` and
committed unchanged: sha256 `ebe06b6924793d9c95879f4d66c22b92cd30f523b22a353e5d93d7535fd32007`
(109,246 bytes, 30 entries). Re-fetch and compare before trusting it again:

```sh
curl -sS https://github.com/gosof32.atom -o /tmp/gosof32.atom
sha256sum /tmp/gosof32.atom
```

Design observations:

- GitHub writes the feed-level `<updated>` in ISO form (`2026-11-29T13:09:52Z`) and entry
  `<updated>` values in space-separated form (`2026-11-29 13:09:52 UTC`). The parser
  (`_parse_atom_date`) accepts both, plus `+00:00` offsets; anything else is unparseable
  and the read is `UNREADABLE`, never guessed.
- Taking the max over every `<updated>` (feed-level and entries) is deterministic and
  correct on a well-formed feed, where the feed-level value is the newest entry's instant.
- Any public Atom/RSS-style feed works as a source as long as it carries `<updated>`
  timestamps — a blog, a GitHub user feed, a release feed. The contract does not check
  the host against a whitelist; the source is owner-chosen by design (see the limitation
  below).

## Kind "text" — model + verbatim quote

The contract renders the page as text and asks an LLM for
`{"last_activity": "YYYY-MM-DD", "quote": "..."}`. Contract code accepts the answer only
if the quote occurs verbatim in the rendered page text (whitespace/quote-normalized),
is at most 300 characters, and contains the reported date (ISO, or month name + day +
year). The model's date is never trusted on its own. Validators re-render the page and
check the leader's quote against their own copy.

| Fixture | Provenance | What the contract makes of it |
| --- | --- | --- |
| `tests/fixtures/profile_gosof32.txt` | synthetic, hand-built (shape of `web.render(url, mode="text")` for `https://github.com/gosof32`) | newest activity `2026-11-29` via the quoted line `gosof32 pushed 3 commits to main in gosof32/terms-watch-dapp on 29 November 2026.` |
| `tests/fixtures/profile_gosof32_old.txt` | synthetic, hand-built (same shape, newest activity `2026-11-20`) | `INACTIVE` with a 7-day window |

## The honest limitation

The source URL is owner-chosen and public (visible in `get_switch`). A feed the owner
controls can fake activity forever: publish a new entry every day and the switch never
triggers. This is not a bug the contract can fix — the contract only verifies that the
source *says* the owner was active, not that the owner really was. A switch means
something only if the beneficiary (or whoever relies on it) accepts the source.

Practical guidance: use a source the owner does not fully control (a GitHub profile or
a third-party service with real activity), or have the beneficiary approve the source
off-chain before funding the switch. v2 direction: the beneficiary confirms the source
on-chain before the switch arms.
