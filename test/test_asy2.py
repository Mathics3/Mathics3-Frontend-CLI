import subprocess
import threading
from pathlib import Path

import pytest

from mathicsscript import asy2
from mathicsscript.format import strip_asy_block


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (r"\begin{asy}draw((0,0)--(1,1));\end{asy}", "draw((0,0)--(1,1));"),
        ("\n \\begin{asy}\n draw(unitsquare);\n\\end{asy} \n", "\n draw(unitsquare);"),
    ],
)
def test_strip_asy_block(source, expected):
    assert strip_asy_block(source) == expected


def test_strip_asy_block_requires_a_complete_block():
    with pytest.raises(ValueError):
        strip_asy_block(r"prefix\begin{asy}draw(unitsquare);\end{asy}")


def test_async_render_isolated_and_cleaned_up(monkeypatch, tmp_path):
    wait_started = threading.Event()
    allow_exit = threading.Event()
    invocation = {}
    existing_output = tmp_path / "graph.svg"
    existing_output.write_text("user file")
    monkeypatch.chdir(tmp_path)

    class Process:
        stdin = stdout = stderr = None

        def wait(self):
            wait_started.set()
            assert allow_exit.wait(timeout=5)
            return 0

    def fake_popen(command, **kwargs):
        invocation.update(command=command, **kwargs)
        (Path(kwargs["cwd"]) / "graph.svg").write_text("render output")
        return Process()

    monkeypatch.setattr(asy2, "ASY_PROGRAM", "asy-stub")
    monkeypatch.setattr(asy2.subprocess, "Popen", fake_popen)

    process = asy2.display_asy_file("draw(unitsquare);", outformat="svg")
    assert wait_started.wait(timeout=5)
    render_dir = invocation["cwd"]
    assert render_dir != str(tmp_path)
    assert existing_output.read_text() == "user file"
    assert Path(invocation["command"][-1]).is_file()
    assert invocation["command"][-1].endswith("graph.asy")
    assert "-f" in invocation["command"]
    assert process is not None

    allow_exit.set()
    asy2.wait_for_pending_renders()
    assert not Path(render_dir).exists()


def test_blocking_render_cleans_temp_directory_on_failure(monkeypatch):
    invocation = {}

    def fake_run(command, **kwargs):
        invocation.update(command=command, **kwargs)
        raise subprocess.CalledProcessError(1, command)

    monkeypatch.setattr(asy2, "ASY_PROGRAM", "asy-stub")
    monkeypatch.setattr(asy2.subprocess, "run", fake_run)

    with pytest.raises(subprocess.CalledProcessError):
        asy2.display_asy_file("draw(unitsquare);", blocking=True)

    assert invocation["check"] is True
    assert not Path(invocation["cwd"]).exists()


def test_async_render_reports_nonzero_exit(monkeypatch, capsys):
    class Process:
        stdin = stdout = stderr = None

        def wait(self):
            return 7

    monkeypatch.setattr(asy2, "ASY_PROGRAM", "asy-stub")
    monkeypatch.setattr(asy2.subprocess, "Popen", lambda command, **kwargs: Process())

    asy2.display_asy_file("draw(unitsquare);")
    asy2.wait_for_pending_renders()

    assert "Asymptote failed with exit status 7." in capsys.readouterr().err
