from unipus_old.ai_policy import choose_by_accuracy, should_skip_record
from unipus_old.unified import resolve_ai_command

class Fixed:
    def random(self): return 0.99
    def choice(self, items): return items[0]

def test_accuracy_and_record_skip():
    assert choose_by_accuracy([("ok", True), ("no", False)], 0, rng=Fixed())[0] == "no"
    assert should_skip_record({"status": "done"})
    assert not should_skip_record({"status": "doing"})

def test_ai_command_path_resolution(tmp_path):
    project = tmp_path / "helper"
    (project / ".venv" / "Scripts").mkdir(parents=True)
    (project / ".venv" / "Scripts" / "python.exe").touch()
    (project / "UnipusAI_Helper.py").touch()
    config = tmp_path / "config.json"
    config.write_text('{"ai_helper_path": ' + repr(str(project)).replace("'", '"') + '}', encoding="utf8")
    assert resolve_ai_command(config)[1].endswith("UnipusAI_Helper.py")
