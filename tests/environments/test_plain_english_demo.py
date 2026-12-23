"""examples/plain_english_demo.py: offline, self-contained, honest about what it shows."""
from __future__ import annotations

import importlib.util
import json
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("plain_english_demo", ROOT / "examples" / "plain_english_demo.py")
demo = importlib.util.module_from_spec(spec)
spec.loader.exec_module(demo)


@pytest.fixture(scope="module")
def built(tmp_path_factory) -> Path:
    out = tmp_path_factory.mktemp("demo") / "page"
    assert demo.main(["--out", str(out)]) == 0
    return out


def test_page_is_self_contained_and_complete(built):
    text = (built / "index.html").read_text(encoding="utf-8")
    assert "@@" not in text
    assert not re.search(r"<(script|link|img|iframe)[^>]*\b(src|href)\s*=", text) and "fetch(" not in text
    assert "There is no AI on this page." in text and "Permission is hereby granted" in text


def test_flights_are_labelled_as_written_by_a_person_and_use_a_development_start():
    records = [f["record"] for f in demo.fly()]
    assert [r["terminal"]["status"] for r in records] == ["crashed", "landed"]
    assert {(r["origin"], r["split"], r["episode_seed"]) for r in records} == {("hand_specified_demonstration", "development", 0)}


def test_only_the_arm_that_sees_scores_reports_a_change(tmp_path):
    rows = demo.practise(tmp_path)
    assert [(r["tries"], r["changed"]) for r in rows] == [(2, True), (2, False)]


def test_the_code_in_the_page_reproduces_both_flights(built, tmp_path):
    text = (built / "index.html").read_text(encoding="utf-8")
    code = re.search(r"<script>\n(.*?)\n</script>", text, re.S).group(1)
    records = re.search(r"^const records = (.*);$", text, re.M).group(1)
    script = tmp_path / "check.js"
    script.write_text("const vm = require('vm'); const page = { console }; page.window = page; vm.createContext(page);\n"
                      f"vm.runInContext({json.dumps(code)}, page);\n"
                      f"vm.runInContext({json.dumps('window.records = ' + records)}, page);\n"
                      "const matched = page.records.map((r) => page.ApolloReplay.replayRecord(\n"
                      "  () => page.ApolloPhysics.createSimulation({ lockedCamera: true }), r).comparison.matched);\n"
                      "console.log(JSON.stringify(matched));\n", encoding="utf-8")
    done = subprocess.run(["node", str(script)], capture_output=True, text=True, check=True)
    assert json.loads(done.stdout) == [True, True]


def test_an_existing_folder_is_never_overwritten(built, capsys):
    before = (built / "index.html").read_bytes()
    assert demo.main(["--out", str(built)]) == 2
    assert "already exists" in capsys.readouterr().err
    assert (built / "index.html").read_bytes() == before
