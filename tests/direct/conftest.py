import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

GENVM_VERSION = "v0.2.16"  # matches the contract header
ROOT = Path(__file__).resolve().parents[2]
CONTRACT = str(ROOT / "contracts" / "deadman_switch.py")
FIXTURES = ROOT / "tests" / "fixtures"

# The real Atom feed was fetched with curl on 2026-11-30 ~15:48 UTC (see docs/sources.md).
# Its newest entry is 2026-11-29T13:09:52Z, so NOW sits ~11 h after it.
NOW = "2026-11-30T00:00:00Z"
GEN = 10 ** 18

ATOM_URL = "https://github.com/gosof32.atom"
ATOM_RE = r"github\.com/gosof32\.atom"
PROFILE_URL = "https://github.com/gosof32"
PROFILE_RE = r"github\.com/gosof32$"


def fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


ATOM_REAL = fixture("github_gosof32_atom.xml")
ATOM_NO_ENTRIES = fixture("atom_no_entries.xml")
ATOM_FUTURE = fixture("atom_future_date.xml")
ATOM_BAD_DATES = fixture("atom_bad_dates.xml")
PROFILE = fixture("profile_gosof32.txt")
PROFILE_OLD = fixture("profile_gosof32_old.txt")

# The mocked LLM answers for the synthetic profile fixtures: the newest activity line on
# each page, with the quote copied verbatim from that page.
LLM_PROFILE = {"last_activity": "2026-11-29",
               "quote": "gosof32 pushed 3 commits to main in gosof32/terms-watch-dapp on 29 November 2026."}
LLM_PROFILE_OLD = {"last_activity": "2026-11-20",
                   "quote": "gosof32 pushed 3 commits to main in gosof32/terms-watch-dapp on 20 November 2026."}


def hexaddr(a) -> str:
    return (a.as_hex if hasattr(a, "as_hex") else str(a)).lower()


def create_args(beneficiary=None, url=ATOM_URL, kind="atom", days=30, who=None):
    return dict(beneficiary=beneficiary or ("0x" + "22" * 20), source_url=url, source_kind=kind,
                inactivity_days=days)


def serve_atom(vm, body=ATOM_REAL, status=200, clear=True):
    """Mock the Atom feed fetch. body=None and status=200 means: no mock (fetch fails)."""
    if clear:
        vm.clear_mocks()
    if body is not None or status != 200:
        vm.mock_web(ATOM_RE, {"status": status, "body": body})


def serve_profile(vm, body=PROFILE, llm=None, status=200, clear=True):
    """Mock the text page render + the LLM answer for it."""
    if clear:
        vm.clear_mocks()
    vm.mock_web(PROFILE_RE, {"status": status, "body": body})
    if llm is not None:
        vm.mock_llm(r"DEAD MAN'S SWITCH", llm if isinstance(llm, str) else json.dumps(llm))


def at(vm, minutes=0, hours=0, days=0, base=NOW):
    t = datetime.fromisoformat(base.replace("Z", "+00:00")) + timedelta(minutes=minutes, hours=hours,
                                                                         days=days)
    vm.warp(t.isoformat().replace("+00:00", "Z"))
    return t


def deploy(vm, direct_deploy):
    vm.check_pickling = True
    vm.warp(NOW)
    return direct_deploy(CONTRACT, sdk_version=GENVM_VERSION)


@pytest.fixture
def dm(direct_vm, direct_deploy):
    return deploy(direct_vm, direct_deploy)


@pytest.fixture
def module(dm):
    return sys.modules[type(dm).__module__]


def create(vm, dm, who, value=100 * GEN, **over):
    args = create_args(**over)
    with vm.prank(who):
        vm.value = value
        sid = dm.create_switch(**args)
        vm.value = 0
    return sid


def as_(vm, who, fn, *args):
    with vm.prank(who):
        return fn(*args)


def check_with(vm, dm, sid, who=None):
    if who is None:
        return dm.check(sid)
    with vm.prank(who):
        return dm.check(sid)
