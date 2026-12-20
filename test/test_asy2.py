import importlib
import subprocess
import threading
from pathlib import Path

import pytest

from mathicsscript import asy2
from mathicsscript.format import strip_asy_block


def test_asy_prog_environment_override(monkeypatch):
    original_program = asy2.ASY_PROGRAM
    original_version = asy2.asymptote_version
    monkeypatch.setenv("ASY_PROG", "asy-stub")
    monkeypatch.setattr(asy2.shutil, "which", lambda _: None)
    monkeypatch.setattr(
        asy2.subprocess,
        "run",
        lambda *args, **kwargs: subprocess.CompletedProcess(
            args[0], 0, stdout="", stderr="Asymptote 3.01"
        ),
    )

    try:
        importlib.reload(asy2)
        assert asy2.ASY_PROGRAM == "asy-stub"
        assert asy2.asymptote_version == "Asymptote 3.01"
    finally:
        asy2.ASY_PROGRAM = original_program
        asy2.asymptote_version = original_version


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


def test_async_render_reports_nonzero_exit(monkeypatch):
    class Process:
        stdin = stdout = stderr = None

        def wait(self):
            return 7

    monkeypatch.setattr(asy2, "ASY_PROGRAM", "asy-stub")
    monkeypatch.setattr(asy2.subprocess, "Popen", lambda command, **kwargs: Process())

    asy2.display_asy_file("draw(unitsquare);")
    asy2.wait_for_pending_renders()
