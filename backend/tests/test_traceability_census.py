"""Traceability census (NFR-QA-2.1, NFR-SEC-11; TEST_STRATEGY 3): PRD section 12.1 cannot
cite tests that do not exist, and ``req`` markers cannot cite ACs that do not exist.

1. Every backticked backend citation in PRD 12.1 resolves to a real test:
   ``dir/test_x.py::test_name`` (relative to ``backend/tests/``), ``test_x.py::test_name``
   (a basename, resolved to the unique file of that name, or to the most recent full path with
   that basename on the same line), ``::test_name`` (shorthand for a file cited EARLIER ON THE
   SAME LINE, i.e. the same requirement row; any of them may define it), or a bare test file
   path. The function must be defined in the file (module level or in a class; parametrize ids
   are ignored). Non-test ``.py`` citations (``app/...``, migrations) are not tests: skipped.
2. Every frontend/script file citation (``src/...``, ``scripts/...`` with a file extension)
   names an existing file.
3. Every ``req`` marker key in ``backend/tests`` names a requirement row of PRD
   sections 7/8 and an acceptance-criterion number present in that row.

Not a coverage gate: it does not require every AC to have a marker (markers are not retrofitted
onto existing tests; PRD 12.1 notation note).
"""

from __future__ import annotations

import ast
import re
from collections.abc import Iterator
from pathlib import Path

import pytest

TESTS = Path(__file__).resolve().parent
REPO_ROOT = TESTS.parents[1]
PRD = REPO_ROOT / "docs" / "PRD.md"

_CODE = re.compile(r"`([^`\n]+)`")
_BACKEND = re.compile(r"^(?P<path>[\w./-]*\.py)?(?:::(?P<name>\w+)(?:\[[^\]]*\])?)?$")
_REQ_ROW = re.compile(r"^\|\s*((?:FR|NFR)-[A-Z]+-\d+)\s*\|(.*)$", re.MULTILINE)
_MARK_REQ = re.compile(r"""pytest\.mark\.req\(\s*["']([^"']+)["']\s*\)""")


def section_12_1(text: str) -> str:
    start = text.index("### 12.1")
    end = text.index("\n## 13", start)
    return text[start:end]


def _test_files() -> dict[str, list[Path]]:
    by_name: dict[str, list[Path]] = {}
    for path in TESTS.rglob("*.py"):
        if "__pycache__" not in path.parts:
            by_name.setdefault(path.name, []).append(path)
    return by_name


def _functions(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    return {
        node.name
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
    }


def citations(section: str) -> Iterator[tuple[int, str, str | None, str | None]]:
    """(line number, raw citation, path or None, function or None) for backend citations."""
    for lineno, line in enumerate(section.splitlines(), 1):
        for raw in _CODE.findall(line):
            if raw.startswith(("src/", "scripts/")):
                if re.search(r"\.\w+$", raw) and " " not in raw:
                    yield lineno, raw, raw, None
                continue
            match = _BACKEND.match(raw)
            if match is None or (match["path"] is None and match["name"] is None):
                continue
            if match["path"] is None and not raw.startswith("::"):
                continue
            if match["path"] is not None and not (
                match["name"] is not None or Path(match["path"]).name.startswith("test_")
            ):
                continue  # app modules and migrations are cited as context, not as tests
            yield lineno, raw, match["path"], match["name"]


def unresolved(section: str) -> list[str]:
    """Every citation that does not resolve, as ``line N: `raw` -> reason``."""
    by_name = _test_files()
    problems: list[str] = []
    functions: dict[Path, set[str]] = {}

    def defined(target: Path, name: str) -> bool:
        if target not in functions:
            functions[target] = _functions(target)
        return name in functions[target]

    current_line = -1
    line_files: list[Path] = []
    recent_full: dict[str, Path] = {}
    for lineno, raw, path, name in citations(section):
        if lineno != current_line:
            current_line, line_files, recent_full = lineno, [], {}
        if path is not None and path.startswith(("src/", "scripts/")):
            if not (REPO_ROOT / path).is_file():
                problems.append(f"line {lineno}: `{raw}` -> no such frontend file")
            continue
        target: Path
        if path is None:
            assert name is not None
            if not line_files:
                problems.append(f"line {lineno}: `{raw}` -> no file cited earlier on the line")
            elif not any(defined(f, name) for f in reversed(line_files)):
                cited = ", ".join(str(f.relative_to(TESTS)) for f in line_files)
                problems.append(f"line {lineno}: `{raw}` -> not defined in any of: {cited}")
            continue
        if "/" in path:
            target = TESTS / path
            if not target.is_file():
                problems.append(f"line {lineno}: `{raw}` -> no such file")
                continue
            recent_full[target.name] = target
        else:
            candidates = by_name.get(path, [])
            if path in recent_full:
                target = recent_full[path]
            elif len(candidates) == 1:
                target = candidates[0]
            else:
                why = "no such file" if not candidates else "ambiguous basename"
                problems.append(f"line {lineno}: `{raw}` -> {why}")
                continue
        line_files.append(target)
        if name is not None and not defined(target, name):
            rel = target.relative_to(TESTS)
            problems.append(f"line {lineno}: `{raw}` -> {name} not defined in {rel}")
    return problems


def requirement_acs(prd: str) -> dict[str, str]:
    """Requirement id -> its row text (sections 7/8 tables; the first row per id wins)."""
    head = prd[: prd.index("## 12. Traceability")]
    rows: dict[str, str] = {}
    for rid, rest in _REQ_ROW.findall(head):
        rows.setdefault(rid, rest)
    return rows


def bad_req_keys(keys: list[str], rows: dict[str, str]) -> list[str]:
    bad = []
    for key in keys:
        rid, _, ac = key.partition(".")
        row = rows.get(rid)
        if row is None or not ac.isdigit() or not re.search(rf"(?:^|\s|\|){ac}\. ", row):
            bad.append(key)
    return bad


@pytest.mark.req("NFR-QA-2.1")
def test_nfr_qa_2_1__every_test_cited_in_prd_12_1_exists() -> None:
    section = section_12_1(PRD.read_text(encoding="utf-8"))
    cited = list(citations(section))
    assert len([c for c in cited if c[3] is not None]) > 150  # the parser sees the citations
    assert unresolved(section) == []


@pytest.mark.req("NFR-QA-2.1")
def test_nfr_qa_2_1__req_markers_name_existing_acceptance_criteria() -> None:
    rows = requirement_acs(PRD.read_text(encoding="utf-8"))
    assert {"FR-AUTH-1", "FR-DISC-4", "NFR-SEC-4", "NFR-QA-2"} <= set(rows)
    keys: list[str] = []
    for path in TESTS.rglob("*.py"):
        keys.extend(_MARK_REQ.findall(path.read_text(encoding="utf-8")))
    assert keys  # the census sees the markers it checks
    assert bad_req_keys(keys, rows) == []


def test_negative_control_bad_citations_and_keys_are_reported() -> None:
    this = "test_traceability_census.py"
    section = (
        f"- ok: `{this}::test_negative_control_bad_citations_and_keys_are_reported`, "
        "`::test_nfr_qa_2_1__every_test_cited_in_prd_12_1_exists`.\n"
        f"- bad: `{this}::test_does_not_exist`, `integration/nope/test_missing.py::test_x`, "
        "`::test_orphan_on_this_line_is_resolved_against_the_previous_file`.\n"
        "- orphan: `::test_without_a_file`; frontend `src/no/such/file.test.ts`.\n"
        "- ignored: `docs/sources/jobicy.md`, `npm run size`, `app/jobs/repo.py`, `src/`, "
        "`0009_rg5_fixes.py`.\n"
        f"- row shorthand: `{this}`, `integration/conftest.py`, "
        "`::test_nfr_qa_2_1__every_test_cited_in_prd_12_1_exists`.\n"
    )
    problems = unresolved(section)
    assert len(problems) == 5, problems
    assert any("test_does_not_exist not defined" in p for p in problems)
    assert any("test_missing.py" in p and "no such file" in p for p in problems)
    assert any("test_orphan_on_this_line" in p and "not defined in any" in p for p in problems)
    assert any("no file cited earlier on the line" in p for p in problems)
    assert any("no such frontend file" in p for p in problems)

    rows = {"FR-AUTH-3": " 1. a. 2. b. 3. Session idle ... |"}
    assert bad_req_keys(["FR-AUTH-3.3", "FR-AUTH-3.9", "FR-NOPE-1.1", "FR-AUTH-3"], rows) == [
        "FR-AUTH-3.9",
        "FR-NOPE-1.1",
        "FR-AUTH-3",
    ]
