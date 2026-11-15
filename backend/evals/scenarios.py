"""50 reproducible CI-failure scenarios (10 bug classes x 5 code bases).

Each scenario is a tiny Python project with a pytest suite, a single injected
bug and the known-good fix. ``materialize`` writes it to disk; the runner then
produces a real failing pytest log and lets the agent fix it.
"""

from __future__ import annotations

import textwrap
from dataclasses import dataclass
from pathlib import Path

DOMAINS = [
    {"pkg": "billing", "item": "invoice", "items": "invoices", "qty": "units", "label": "Invoice"},
    {"pkg": "inventory", "item": "sku", "items": "skus", "qty": "stock", "label": "SKU"},
    {"pkg": "accounts", "item": "user", "items": "users", "qty": "logins", "label": "User"},
    {"pkg": "analytics", "item": "event", "items": "events", "qty": "hits", "label": "Event"},
    {"pkg": "scheduling", "item": "slot", "items": "slots", "qty": "seats", "label": "Slot"},
]


@dataclass
class Scenario:
    id: str
    bug_class: str
    description: str
    files: dict[str, str]  # buggy project
    fixed: dict[str, str]  # path -> fixed content for the buggy file(s)
    root_cause_file: str


def _d(s: str) -> str:
    return textwrap.dedent(s).lstrip("\n")


def off_by_one(d):
    m = f"{d['pkg']}/totals.py"
    bug = _d(f"""
        def total_{d['qty']}(counts, upto):
            \"\"\"Sum the first `upto` entries of counts (inclusive of index upto-1).\"\"\"
            total = 0
            for i in range(upto - 1):
                total += counts[i]
            return total
        """)
    return m, bug, bug.replace("range(upto - 1)", "range(upto)"), _d(f"""
        from {d['pkg']}.totals import total_{d['qty']}

        def test_total_first_three():
            assert total_{d['qty']}([1, 2, 3, 4], 3) == 6

        def test_total_all():
            assert total_{d['qty']}([5, 5], 2) == 10
        """), "loop stops one element early (off-by-one)"


def wrong_comparison(d):
    m = f"{d['pkg']}/rules.py"
    bug = _d(f"""
        MIN_{d['qty'].upper()} = 10


        def is_eligible({d['item']}_{d['qty']}):
            \"\"\"Eligible when the count reaches the minimum (inclusive).\"\"\"
            return {d['item']}_{d['qty']} > MIN_{d['qty'].upper()}
        """)
    return m, bug, bug.replace(f"{d['item']}_{d['qty']} > MIN", f"{d['item']}_{d['qty']} >= MIN"), _d(f"""
        from {d['pkg']}.rules import is_eligible

        def test_boundary_is_eligible():
            assert is_eligible(10)

        def test_below_not_eligible():
            assert not is_eligible(9)
        """), "strict comparison excludes the boundary value"


def wrong_divisor(d):
    m = f"{d['pkg']}/metrics.py"
    bug = _d(f"""
        def average_{d['qty']}(values):
            if not values:
                return 0.0
            return sum(values) / (len(values) + 1)
        """)
    return m, bug, bug.replace("(len(values) + 1)", "len(values)"), _d(f"""
        from {d['pkg']}.metrics import average_{d['qty']}

        def test_average():
            assert average_{d['qty']}([2, 4, 6]) == 4

        def test_empty():
            assert average_{d['qty']}([]) == 0.0
        """), "average divides by the wrong count"


def none_guard(d):
    m = f"{d['pkg']}/names.py"
    bug = _d(f"""
        def normalize_{d['item']}_name(name):
            \"\"\"Trim and lowercase a name; missing names become an empty string.\"\"\"
            return name.strip().lower()
        """)
    fixed = bug.replace("    return name.strip().lower()",
                        "    if name is None:\n        return \"\"\n    return name.strip().lower()")
    return m, bug, fixed, _d(f"""
        from {d['pkg']}.names import normalize_{d['item']}_name

        def test_normalize():
            assert normalize_{d['item']}_name("  ACME ") == "acme"

        def test_none_is_empty():
            assert normalize_{d['item']}_name(None) == ""
        """), "missing None guard raises AttributeError"


def wrong_key(d):
    m = f"{d['pkg']}/config.py"
    bug = _d(f"""
        DEFAULTS = {{"timeout": 30, "retries": 3}}


        def get_timeout(overrides=None):
            cfg = {{**DEFAULTS, **(overrides or {{}})}}
            return cfg["time_out"]
        """)
    return m, bug, bug.replace('cfg["time_out"]', 'cfg["timeout"]'), _d(f"""
        from {d['pkg']}.config import get_timeout

        def test_default_timeout():
            assert get_timeout() == 30

        def test_override():
            assert get_timeout({{"timeout": 5}}) == 5
        """), "dictionary lookup uses a misspelled key (KeyError)"


def formatting(d):
    m = f"{d['pkg']}/format.py"
    bug = _d(f"""
        def format_amount(value):
            \"\"\"Format a number with exactly two decimals, e.g. 3 -> '3.00'.\"\"\"
            return f"{{value:.1f}}"
        """)
    return m, bug, bug.replace("{value:.1f}", "{value:.2f}"), _d(f"""
        from {d['pkg']}.format import format_amount

        def test_two_decimals():
            assert format_amount(3) == "3.00"
            assert format_amount(2.5) == "2.50"
        """), "format string uses the wrong precision"


def mutable_default(d):
    m = f"{d['pkg']}/collect.py"
    bug = _d(f"""
        def add_{d['item']}({d['item']}, bucket=[]):
            bucket.append({d['item']})
            return bucket
        """)
    fixed = bug.replace(f"bucket=[]):", "bucket=None):").replace(
        f"    bucket.append", "    if bucket is None:\n        bucket = []\n    bucket.append")
    return m, bug, fixed, _d(f"""
        from {d['pkg']}.collect import add_{d['item']}

        def test_independent_calls():
            assert add_{d['item']}("a") == ["a"]
            assert add_{d['item']}("b") == ["b"]
        """), "mutable default argument leaks state between calls"


def wrong_sentinel(d):
    m = f"{d['pkg']}/search.py"
    bug = _d(f"""
        def find_{d['item']}({d['items']}, target):
            \"\"\"Return the index of target or -1 when it is absent.\"\"\"
            for i, value in enumerate({d['items']}):
                if value == target:
                    return i
            return 0
        """)
    return m, bug, bug.replace("    return 0\n", "    return -1\n"), _d(f"""
        from {d['pkg']}.search import find_{d['item']}

        def test_found():
            assert find_{d['item']}(["x", "y"], "y") == 1

        def test_missing():
            assert find_{d['item']}(["x", "y"], "z") == -1
        """), "not-found sentinel is 0 instead of -1"


def import_typo(d):
    m = f"{d['pkg']}/service.py"
    helpers = _d("""
        def slugify(text):
            return "-".join(text.lower().split())
        """)
    bug = _d(f"""
        from {d['pkg']}.helpers import slugfy


        def {d['item']}_slug(title):
            return slugfy(title)
        """)
    fixed = bug.replace("slugfy", "slugify")
    return m, bug, fixed, _d(f"""
        from {d['pkg']}.service import {d['item']}_slug

        def test_slug():
            assert {d['item']}_slug("Hello World") == "hello-world"
        """), "import of a misspelled helper name (ImportError)", {f"{d['pkg']}/helpers.py": helpers}


def pagination(d):
    m = f"{d['pkg']}/paging.py"
    bug = _d(f"""
        def page_count(total_{d['items']}, page_size):
            \"\"\"Number of pages needed to show every item.\"\"\"
            return total_{d['items']} // page_size
        """)
    fixed = bug.replace(f"return total_{d['items']} // page_size", f"return -(-total_{d['items']} // page_size)")
    return m, bug, fixed, _d(f"""
        from {d['pkg']}.paging import page_count

        def test_partial_page_counts():
            assert page_count(11, 5) == 3

        def test_exact():
            assert page_count(10, 5) == 2
        """), "floor division drops the last partial page"


TEMPLATES = [off_by_one, wrong_comparison, wrong_divisor, none_guard, wrong_key, formatting, mutable_default,
             wrong_sentinel, import_typo, pagination]


def all_scenarios() -> list[Scenario]:
    out = []
    for t_idx, tpl in enumerate(TEMPLATES):
        for d in DOMAINS:
            res = tpl(d)
            module, bug, fixed, test, desc = res[:5]
            extra = res[5] if len(res) > 5 else {}
            files = {
                f"{d['pkg']}/__init__.py": "",
                module: bug,
                f"tests/test_{module.split('/')[-1]}": test,
                "requirements.txt": "pytest\n",
                **extra,
            }
            out.append(Scenario(id=f"{t_idx + 1:02d}-{tpl.__name__}-{d['pkg']}", bug_class=tpl.__name__,
                                description=desc, files=files, fixed={module: fixed}, root_cause_file=module))
    return out


def materialize(sc: Scenario, dest: Path, *, fixed: bool = False) -> Path:
    dest.mkdir(parents=True, exist_ok=True)
    for path, content in sc.files.items():
        p = dest / path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(sc.fixed[path] if fixed and path in sc.fixed else content)
    return dest
