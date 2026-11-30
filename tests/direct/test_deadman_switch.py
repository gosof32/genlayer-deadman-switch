"""
Direct-mode tests for Dead Man's Switch.

Run with:  pytest -q
Web responses are mocked. The Atom fixture is a verbatim real response fetched with curl
(tests/fixtures/github_gosof32_atom.xml, see docs/sources.md); the other fixtures are
hand-built and labelled synthetic in their headers.
"""
import pytest

from conftest import (
    ATOM_BAD_DATES, ATOM_FUTURE, ATOM_NO_ENTRIES, ATOM_REAL, ATOM_URL, GEN, LLM_PROFILE,
    LLM_PROFILE_OLD, NOW, PROFILE, PROFILE_OLD, PROFILE_URL, as_, at, check_with, create,
    create_args, hexaddr, serve_atom, serve_profile,
)

BEN = "0x" + "22" * 20
OTHER = "0x" + "ab" * 20


# ---------------------------------------------------------------- deployment / config


class TestDeploy:
    def test_config(self, dm):
        cfg = dm.get_config()
        assert cfg["inactivity_days_min"] == 1 and cfg["inactivity_days_max"] == 365
        assert cfg["min_check_interval_s"] == 3600 and cfg["min_create_interval_s"] == 60
        assert cfg["max_switches"] == 500 and cfg["max_switches_per_owner"] == 10
        assert cfg["max_url_len"] == 300 and cfg["max_body_bytes"] == 262144
        assert cfg["source_kinds"] == ["atom", "text"]
        assert cfg["switch_states"] == ["ARMED", "TRIGGERED", "RELEASED", "CANCELLED"]

    def test_empty_stats(self, dm):
        s = dm.get_stats()
        assert s["switches"] == 0 and s["checks"] == 0 and s["locked_deposit"] == 0
        assert s["by_status"] == {}


# ---------------------------------------------------------------- create: validation


class TestCreateValidation:
    @pytest.mark.parametrize("bad", ["not-an-address", "0x123", "", "0x" + "zz" * 20])
    def test_bad_beneficiary(self, direct_vm, dm, direct_alice, bad):
        with direct_vm.expect_revert("[INVALID]"):
            create(direct_vm, dm, direct_alice, beneficiary=bad)

    def test_zero_beneficiary(self, direct_vm, dm, direct_alice):
        with direct_vm.expect_revert("[INVALID]"):
            create(direct_vm, dm, direct_alice, beneficiary="0x" + "0" * 40)

    @pytest.mark.parametrize("bad,msg", [
        ("http://github.com/gosof32.atom", "https"),
        ("ftp://github.com/gosof32.atom", "https"),
        ("https://localhost/x.atom", "public host"),
        ("https://127.0.0.1/x.atom", "public host"),
        ("https://github.com/gosof32.atom?" + "a" * 300, "too long"),
        ("", "https"),
    ])
    def test_bad_url(self, direct_vm, dm, direct_alice, bad, msg):
        with direct_vm.expect_revert("[INVALID]"):
            create(direct_vm, dm, direct_alice, url=bad)

    def test_bad_kind(self, direct_vm, dm, direct_alice):
        with direct_vm.expect_revert("[INVALID]"):
            create(direct_vm, dm, direct_alice, kind="rss")

    @pytest.mark.parametrize("days", [0, 366, -5])
    def test_bad_inactivity_days(self, direct_vm, dm, direct_alice, days):
        with direct_vm.expect_revert("[INVALID]"):
            create(direct_vm, dm, direct_alice, days=days)

    def test_zero_deposit(self, direct_vm, dm, direct_alice):
        with direct_vm.expect_revert("[INVALID]"):
            create(direct_vm, dm, direct_alice, value=0)

    def test_create_interval(self, direct_vm, dm, direct_alice):
        create(direct_vm, dm, direct_alice)
        with direct_vm.expect_revert("[TOO_SOON]"):
            create(direct_vm, dm, direct_alice)

    def test_per_owner_limit(self, direct_vm, dm, direct_alice):
        for i in range(10):
            at(direct_vm, minutes=2 * i)
            create(direct_vm, dm, direct_alice)
        at(direct_vm, minutes=20)
        with direct_vm.expect_revert("[LIMIT]"):
            create(direct_vm, dm, direct_alice)


class TestCreate:
    def test_create_returns_id_and_fields(self, direct_vm, dm, direct_alice):
        sid = create(direct_vm, dm, direct_alice, days=30)
        assert sid == 1
        v = dm.get_switch(1)
        assert v["owner"] == hexaddr(direct_alice) and v["beneficiary"] == BEN
        assert v["source_url"] == ATOM_URL and v["source_kind"] == "atom"
        assert v["inactivity_days"] == 30 and v["deposit"] == 100 * GEN
        assert v["status"] == "ARMED" and v["created_at"] == NOW and v["last_ping_at"] == NOW
        assert v["last_seen_activity"] == "" and v["check_count"] == 0
        assert v["ping_fresh"] is True and v["activity_fresh"] is False

    def test_switches_of_lists_open_switches(self, direct_vm, dm, direct_alice, direct_bob):
        create(direct_vm, dm, direct_alice)
        at(direct_vm, minutes=2)
        create(direct_vm, dm, direct_bob)
        mine = dm.switches_of(hexaddr(direct_alice))
        assert [s["id"] for s in mine] == [1]
        assert dm.switches_of(OTHER) == []

    def test_get_unknown_switch(self, direct_vm, dm):
        with direct_vm.expect_revert("[NOT_FOUND]"):
            dm.get_switch(99)


# ---------------------------------------------------------------- ping


class TestPing:
    def test_ping_resets_timer(self, direct_vm, dm, direct_alice):
        sid = create(direct_vm, dm, direct_alice, days=30)
        at(direct_vm, days=5)
        r = as_(direct_vm, direct_alice, dm.ping, sid)
        assert r["switch_id"] == sid and r["last_ping_at"] == "2026-12-05T00:00:00Z"
        assert dm.get_switch(sid)["last_ping_at"] == "2026-12-05T00:00:00Z"

    def test_ping_only_owner(self, direct_vm, dm, direct_alice, direct_bob):
        sid = create(direct_vm, dm, direct_alice)
        with direct_vm.expect_revert("[FORBIDDEN]"):
            as_(direct_vm, direct_bob, dm.ping, sid)

    def test_ping_after_cancel(self, direct_vm, dm, direct_alice):
        sid = create(direct_vm, dm, direct_alice)
        as_(direct_vm, direct_alice, dm.cancel, sid)
        with direct_vm.expect_revert("[FINAL]"):
            as_(direct_vm, direct_alice, dm.ping, sid)

    def test_ping_unknown(self, direct_vm, dm, direct_alice):
        with direct_vm.expect_revert("[NOT_FOUND]"):
            as_(direct_vm, direct_alice, dm.ping, 99)


# ---------------------------------------------------------------- check: atom


class TestCheckAtom:
    def test_active_with_real_feed(self, direct_vm, dm, direct_alice):
        sid = create(direct_vm, dm, direct_alice, days=30)
        serve_atom(direct_vm)
        r = check_with(direct_vm, dm, sid)
        assert r["source_status"] == "ACTIVE" and r["outcome"] == "ACTIVE"
        assert r["saved_by_ping"] is False and r["last_activity"] == "2026-11-29"
        assert r["state_before"] == "ARMED" and r["state_after"] == "ARMED"
        v = dm.get_switch(sid)
        assert v["status"] == "ARMED" and v["last_seen_activity"] == "2026-11-29"
        assert v["check_count"] == 1 and v["last_status"] == "ACTIVE"

    def test_inactive_triggers_after_warp(self, direct_vm, dm, direct_alice):
        sid = create(direct_vm, dm, direct_alice, days=1)
        at(direct_vm, days=2)
        serve_atom(direct_vm)
        r = check_with(direct_vm, dm, sid)
        assert r["source_status"] == "INACTIVE" and r["outcome"] == "INACTIVE"
        assert r["state_after"] == "TRIGGERED"
        assert dm.get_switch(sid)["status"] == "TRIGGERED"

    def test_ping_saves_then_goes_stale(self, direct_vm, dm, direct_alice):
        sid = create(direct_vm, dm, direct_alice, days=1)
        at(direct_vm, days=2)
        as_(direct_vm, direct_alice, dm.ping, sid)
        serve_atom(direct_vm)
        r = check_with(direct_vm, dm, sid)
        assert r["outcome"] == "ACTIVE" and r["saved_by_ping"] is True
        assert dm.get_switch(sid)["status"] == "ARMED"
        at(direct_vm, days=4)
        serve_atom(direct_vm)
        r = check_with(direct_vm, dm, sid)
        assert r["outcome"] == "INACTIVE" and r["saved_by_ping"] is False
        assert dm.get_switch(sid)["status"] == "TRIGGERED"

    def test_unreadable_does_not_trigger(self, direct_vm, dm, direct_alice):
        sid = create(direct_vm, dm, direct_alice, days=1)
        at(direct_vm, days=2)
        serve_atom(direct_vm, body=None)  # no mock: the fetch fails
        r = check_with(direct_vm, dm, sid)
        assert r["source_status"] == "UNREADABLE" and r["outcome"] == "UNREADABLE"
        assert r["reason"] == "fetch_failed" and dm.get_switch(sid)["status"] == "ARMED"
        at(direct_vm, days=2, hours=2)
        serve_atom(direct_vm)
        r = check_with(direct_vm, dm, sid)
        assert r["outcome"] == "INACTIVE"  # the next good read still triggers

    @pytest.mark.parametrize("body,status,reason", [
        (ATOM_NO_ENTRIES, 200, "no_activity_date"),
        (ATOM_BAD_DATES, 200, "bad_activity_date"),
        (ATOM_FUTURE, 200, "future_date"),
        ("missing", 404, "http_error"),
        ("x" * 300_000, 200, "too_large"),
    ])
    def test_unreadable_reasons(self, direct_vm, dm, direct_alice, body, status, reason):
        sid = create(direct_vm, dm, direct_alice, days=30)
        serve_atom(direct_vm, body=body, status=status)
        r = check_with(direct_vm, dm, sid)
        assert r["outcome"] == "UNREADABLE" and r["reason"] == reason
        assert dm.get_switch(sid)["status"] == "ARMED"

    def test_check_interval(self, direct_vm, dm, direct_alice):
        sid = create(direct_vm, dm, direct_alice, days=30)
        serve_atom(direct_vm)
        check_with(direct_vm, dm, sid)
        with direct_vm.expect_revert("[TOO_SOON]"):
            check_with(direct_vm, dm, sid)
        at(direct_vm, hours=2)
        serve_atom(direct_vm)
        r = check_with(direct_vm, dm, sid)
        assert r["outcome"] == "ACTIVE"

    def test_check_cancelled_switch(self, direct_vm, dm, direct_alice):
        sid = create(direct_vm, dm, direct_alice)
        as_(direct_vm, direct_alice, dm.cancel, sid)
        with direct_vm.expect_revert("[FINAL]"):
            check_with(direct_vm, dm, sid)

    def test_check_unknown_switch(self, direct_vm, dm):
        with direct_vm.expect_revert("[NOT_FOUND]"):
            dm.check(99)


# ---------------------------------------------------------------- check: text


class TestCheckText:
    def test_active_with_profile_page(self, direct_vm, dm, direct_alice):
        sid = create(direct_vm, dm, direct_alice, url=PROFILE_URL, kind="text", days=30)
        serve_profile(direct_vm, llm=LLM_PROFILE)
        r = check_with(direct_vm, dm, sid)
        assert r["source_status"] == "ACTIVE" and r["outcome"] == "ACTIVE"
        assert r["last_activity"] == "2026-11-29"
        assert dm.get_switch(sid)["last_seen_activity"] == "2026-11-29"

    def test_inactive_with_old_profile(self, direct_vm, dm, direct_alice):
        sid = create(direct_vm, dm, direct_alice, url=PROFILE_URL, kind="text", days=7)
        serve_profile(direct_vm, body=PROFILE_OLD, llm=LLM_PROFILE_OLD)
        r = check_with(direct_vm, dm, sid)
        assert r["source_status"] == "INACTIVE" and r["outcome"] == "INACTIVE"
        assert dm.get_switch(sid)["status"] == "TRIGGERED"

    @pytest.mark.parametrize("llm,reason", [
        ("not json at all", "llm_bad_json"),
        ({"last_activity": "yesterday", "quote": "x"}, "llm_no_date"),
        ({"last_activity": "2026-11-29", "quote": "something not on the page at all"}, "quote_not_verbatim"),
        ({"last_activity": "2026-11-29",
          "quote": "gosof32 pushed 3 commits to main in gosof32/terms-watch-dapp."}, "quote_missing_date"),
        ({"last_activity": "2027-01-15",
          "quote": "gosof32 pushed 3 commits to main in gosof32/terms-watch-dapp on 29 November 2026."},
         "future_date"),
    ])
    def test_unreadable_llm_answers(self, direct_vm, dm, direct_alice, llm, reason):
        sid = create(direct_vm, dm, direct_alice, url=PROFILE_URL, kind="text", days=30)
        serve_profile(direct_vm, llm=llm)
        r = check_with(direct_vm, dm, sid)
        assert r["outcome"] == "UNREADABLE" and r["reason"] == reason
        assert dm.get_switch(sid)["status"] == "ARMED"

    def test_unreadable_when_page_missing(self, direct_vm, dm, direct_alice):
        sid = create(direct_vm, dm, direct_alice, url=PROFILE_URL, kind="text", days=30)
        direct_vm.clear_mocks()  # nothing mocked: render fails or returns nothing
        r = check_with(direct_vm, dm, sid)
        assert r["outcome"] == "UNREADABLE"
        assert dm.get_switch(sid)["status"] == "ARMED"


# ---------------------------------------------------------------- consensus (pure helpers, via the module)


class TestConsensus:
    def _reading(self, module, **over):
        r = {"status": "ACTIVE", "source_kind": "atom", "last_activity": "2026-11-29",
             "body_sha256": "a" * 64, "reason": "ok", "quote": "", "http_status": 200}
        r.update(over)
        return r

    def test_well_formed(self, module):
        assert module._well_formed(self._reading(module)) is True
        assert module._well_formed(self._reading(module, status="UNREADABLE", last_activity="",
                                                 body_sha256="", reason="fetch_failed",
                                                 http_status=0)) is True
        assert module._well_formed(self._reading(module, status="BOGUS")) is False
        assert module._well_formed(self._reading(module, reason="bogus")) is False
        assert module._well_formed(self._reading(module, body_sha256="xyz")) is False
        assert module._well_formed(self._reading(module, last_activity="29 Nov 2026")) is False
        assert module._well_formed(self._reading(module, status="UNREADABLE",
                                                 last_activity="2026-11-29")) is False
        assert module._well_formed(self._reading(module, source_kind="text", quote="")) is False
        assert module._well_formed(self._reading(module, quote="smuggled")) is False
        assert module._well_formed({"status": "ACTIVE"}) is False
        assert module._well_formed("not a dict") is False

    def test_agree_identical(self, module):
        r = self._reading(module)
        assert module._agree(r, r, "") is True

    def test_agree_disagreement(self, module):
        mine = self._reading(module)
        assert module._agree(self._reading(module, last_activity="2026-11-28"), mine, "") is False
        assert module._agree(self._reading(module, body_sha256="b" * 64), mine, "") is False
        assert module._agree(self._reading(module, status="INACTIVE"), mine, "") is False
        assert module._agree(self._reading(module, source_kind="text", quote="q"), mine, "") is False
        forged = self._reading(module, status="INACTIVE", reason="ok")
        assert module._agree(forged, mine, "") is False

    def test_agree_unreadable(self, module):
        a = self._reading(module, status="UNREADABLE", last_activity="", body_sha256="",
                          reason="fetch_failed", http_status=0)
        b = self._reading(module, status="UNREADABLE", last_activity="", body_sha256="",
                          reason="http_error", http_status=503)
        assert module._agree(a, b, "") is True  # both failed: reasons may differ
        assert module._agree(a, self._reading(module), "") is False

    def test_agree_text_quote(self, module):
        page = "gosof32 pushed 3 commits to main in gosof32/terms-watch-dapp on 29 November 2026."
        mine = self._reading(module, source_kind="text", last_activity="2026-11-29",
                             quote="gosof32 pushed 3 commits to main in gosof32/terms-watch-dapp on 29 November 2026.")
        assert module._agree(mine, mine, page) is True
        assert module._agree(mine, mine, "a different page with no matching line") is False
        other = self._reading(module, source_kind="text", last_activity="2026-11-29",
                              quote="gosof32 did something else on 29 November 2026.")
        assert module._agree(other, mine, page) is False  # quote not on my page

    def test_parse_atom_date(self, module):
        assert module._parse_atom_date("2026-11-29T13:09:52Z").isoformat() == "2026-11-29T13:09:52+00:00"
        assert module._parse_atom_date("2026-11-29 13:09:52 UTC").isoformat() == "2026-11-29T13:09:52+00:00"
        assert module._parse_atom_date("2026-11-29T13:09:52+00:00").isoformat() == "2026-11-29T13:09:52+00:00"
        assert module._parse_atom_date("not-a-date") is None
        assert module._parse_atom_date("") is None

    def test_newest_activity(self, module):
        newest, err = module._newest_activity(ATOM_REAL)
        assert newest.isoformat() == "2026-11-29T13:09:52+00:00" and err == ""
        assert module._newest_activity(ATOM_NO_ENTRIES) == (None, "no_activity_date")
        assert module._newest_activity(ATOM_BAD_DATES) == (None, "bad_activity_date")

    def test_date_in_quote(self, module):
        from datetime import date as _date
        d = _date(2026, 11, 29)
        assert module._date_in_quote("pushed on 2026-11-29.", d) is True
        assert module._date_in_quote("pushed on 29 November 2026.", d) is True
        assert module._date_in_quote("pushed on Nov 29, 2026.", d) is True
        assert module._date_in_quote("pushed on 28 November 2026.", d) is False
        assert module._date_in_quote("pushed on 29 November 2025.", d) is False
        assert module._date_in_quote("pushed something.", d) is False

    def test_parse_date(self, module):
        assert module._parse_date("2026-11-29").isoformat() == "2026-11-29"
        assert module._parse_date("2026-02-30") is None  # not a real date
        assert module._parse_date("29 Nov 2026") is None
        assert module._parse_date("") is None


# ---------------------------------------------------------------- release / cancel


class TestRelease:
    def _triggered(self, direct_vm, dm, direct_alice):
        sid = create(direct_vm, dm, direct_alice, days=1)
        at(direct_vm, days=2)
        serve_atom(direct_vm)
        check_with(direct_vm, dm, sid)
        assert dm.get_switch(sid)["status"] == "TRIGGERED"
        return sid

    def test_release_pays_beneficiary(self, direct_vm, dm, direct_alice, direct_bob, direct_charlie):
        sid = self._triggered(direct_vm, dm, direct_alice)
        r = as_(direct_vm, direct_charlie, dm.release, sid)  # anyone may release
        assert r == {"switch_id": sid, "status": "RELEASED", "beneficiary": BEN, "amount": 100 * GEN}
        assert dm.get_switch(sid)["status"] == "RELEASED"

    def test_release_only_triggered(self, direct_vm, dm, direct_alice):
        sid = create(direct_vm, dm, direct_alice)
        with direct_vm.expect_revert("[INVALID]"):
            dm.release(sid)

    def test_double_release(self, direct_vm, dm, direct_alice):
        sid = self._triggered(direct_vm, dm, direct_alice)
        dm.release(sid)
        with direct_vm.expect_revert("[INVALID]"):
            dm.release(sid)

    def test_release_unknown(self, direct_vm, dm):
        with direct_vm.expect_revert("[NOT_FOUND]"):
            dm.release(99)


class TestCancel:
    def test_cancel_refunds_owner(self, direct_vm, dm, direct_alice):
        sid = create(direct_vm, dm, direct_alice)
        r = as_(direct_vm, direct_alice, dm.cancel, sid)
        assert r == {"switch_id": sid, "status": "CANCELLED", "refunded": 100 * GEN}
        assert dm.get_switch(sid)["status"] == "CANCELLED"
        assert dm.switches_of(hexaddr(direct_alice)) == []

    def test_cancel_only_owner(self, direct_vm, dm, direct_alice, direct_bob):
        sid = create(direct_vm, dm, direct_alice)
        with direct_vm.expect_revert("[FORBIDDEN]"):
            as_(direct_vm, direct_bob, dm.cancel, sid)

    def test_cancel_after_triggered(self, direct_vm, dm, direct_alice):
        sid = create(direct_vm, dm, direct_alice, days=1)
        at(direct_vm, days=2)
        serve_atom(direct_vm)
        check_with(direct_vm, dm, sid)
        with direct_vm.expect_revert("[FINAL]"):
            as_(direct_vm, direct_alice, dm.cancel, sid)

    def test_cancel_unknown(self, direct_vm, dm, direct_alice):
        with direct_vm.expect_revert("[NOT_FOUND]"):
            as_(direct_vm, direct_alice, dm.cancel, 99)


# ---------------------------------------------------------------- views


class TestViews:
    def test_list_switches_paging(self, direct_vm, dm, direct_alice, direct_bob, direct_charlie):
        create(direct_vm, dm, direct_alice)
        at(direct_vm, minutes=2)
        create(direct_vm, dm, direct_bob)
        at(direct_vm, minutes=4)
        create(direct_vm, dm, direct_charlie)
        page = dm.list_switches(0, 2)
        assert [s["id"] for s in page] == [1, 2]
        page = dm.list_switches(2, 2)
        assert [s["id"] for s in page] == [3]
        assert dm.list_switches(3, 2) == []

    def test_check_history_newest_first(self, direct_vm, dm, direct_alice):
        sid = create(direct_vm, dm, direct_alice, days=30)
        serve_atom(direct_vm)
        check_with(direct_vm, dm, sid)
        at(direct_vm, hours=2)
        serve_atom(direct_vm)
        check_with(direct_vm, dm, sid)
        hist = dm.get_check_history(sid)
        assert len(hist) == 2 and hist[0]["n"] == 2 and hist[1]["n"] == 1
        assert hist[0]["outcome"] == "ACTIVE" and hist[0]["state_after"] == "ARMED"

    def test_check_source_url(self, dm):
        r = dm.check_source_url(ATOM_URL, "atom")
        assert r == {"url": ATOM_URL, "kind": "atom", "ok": True, "error": ""}
        assert dm.check_source_url(ATOM_URL, "rss")["ok"] is False
        assert dm.check_source_url("http://github.com/gosof32.atom", "atom")["ok"] is False
        assert dm.check_source_url("https://localhost/x.atom", "atom")["ok"] is False

    def test_is_active(self, direct_vm, dm, direct_alice):
        assert dm.is_active(hexaddr(direct_alice)) is False
        sid = create(direct_vm, dm, direct_alice, days=30)
        assert dm.is_active(hexaddr(direct_alice)) is True  # fresh ping
        at(direct_vm, days=40)
        assert dm.is_active(hexaddr(direct_alice)) is False  # ping stale, no check yet
        with direct_vm.expect_revert("[INVALID]"):
            dm.is_active("not-an-address")

    def test_stats(self, direct_vm, dm, direct_alice, direct_bob):
        create(direct_vm, dm, direct_alice, days=30)
        serve_atom(direct_vm)
        check_with(direct_vm, dm, 1)
        at(direct_vm, minutes=2)
        create(direct_vm, dm, direct_bob, days=1)
        s = dm.get_stats()
        assert s["switches"] == 2 and s["checks"] == 1 and s["checks_active"] == 1
        assert s["checks_inactive"] == 0 and s["checks_unreadable"] == 0
        assert s["locked_deposit"] == 200 * GEN
        assert s["by_status"] == {"ARMED": 2}
