from unipus_old.progress import load_cached_progress, load_required_ids, save_progress, sum_progress


def test_progress_summary_counts_required_and_optional(tmp_path):
    leafs = {
        "u2g1": {"state": {"pass": 1}, "strategies": {"required": True}},
        "u2g2": {"state": {"pass": 0}, "strategies": {"required": True}},
        "u2g3": {"state": {"pass": 1}, "strategies": {"required": False}},
        "u3g4": {"state": {"pass": 1}, "strategies": {"required": True}},
    }
    summary = sum_progress(leafs, ["u2g1", "u2g2", "u3g4"], {"u2": 0, "u3": 0})
    assert summary["required_total"] == 3
    assert summary["required_passed"] == 2
    assert summary["required_remaining"] == ["u2g2"]
    assert summary["by_unit"]["u2"] == {"total": 2, "passed": 1}
    assert summary["passed_leafs"] == 3


def test_progress_cache_round_trip(tmp_path):
    leafs = {"u2g1": {"state": {"pass": 1}, "strategies": {"required": True}}}
    leafs_path = tmp_path / "leafs.json"
    required_path = tmp_path / "required.json"
    save_progress(leafs, ["u2g1"], {"u2": 0}, leafs_path, required_path)
    assert load_cached_progress(leafs_path) == leafs
    assert load_required_ids(required_path) == {"u2g1"}
