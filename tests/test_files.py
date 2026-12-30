"""Checks on the committed files: workflows are current, no secrets, results are reproducible."""
import json
import re
from pathlib import Path

import build_workflows
import pytest
import report

ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS = ["intake.json", "errors.json"]


def test_workflow_files_match_their_source(tmp_path, monkeypatch):
    monkeypatch.setattr(build_workflows, "OUT", tmp_path)
    build_workflows.build_intake()
    build_workflows.build_errors()
    for name in WORKFLOWS:
        assert (tmp_path / name).read_text("utf-8") == (ROOT / "workflows" / name).read_text("utf-8")


@pytest.mark.parametrize("name", WORKFLOWS)
def test_workflow_is_well_formed_and_has_no_secret(name):
    workflow = json.loads((ROOT / "workflows" / name).read_text("utf-8"))
    names = [n["name"] for n in workflow["nodes"]]
    assert len(names) == len(set(names))
    linked = {link["node"] for c in workflow["connections"].values() for out in c["main"] for link in out}
    assert linked | set(workflow["connections"]) == set(names)
    for node in workflow["nodes"]:
        for credential in node.get("credentials", {}).values():
            assert set(credential) == {"id", "name"}  # a reference, never a value
    assert not re.search(r"password\"|postgresql://|[0-9a-f]{40}", json.dumps(workflow))


@pytest.mark.skipif(not (ROOT / "results" / "summary.json").exists(), reason="no committed results")
def test_published_figures_come_from_raw_results():
    summary = json.loads(json.dumps(report.summarise()))
    assert summary == json.loads((ROOT / "results" / "summary.json").read_text("utf-8"))
    assert report.markdown(summary) == (ROOT / "results" / "summary.md").read_text("utf-8")
