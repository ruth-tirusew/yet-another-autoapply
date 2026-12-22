"""Memory preflight warnings and the match-loop ETA text."""

from __future__ import annotations

from unittest import mock

from src import preflight
from src.matcher import eta_text


def _meminfo(tmp_path, available_gb, swap_total_gb=8, swap_free_gb=8):
    kb = lambda gb: int(gb * 1024 * 1024)
    path = tmp_path / "meminfo"
    path.write_text(
        f"MemAvailable: {kb(available_gb)} kB\nSwapTotal: {kb(swap_total_gb)} kB\nSwapFree: {kb(swap_free_gb)} kB\n"
    )
    return path


def _warnings(tmp_path, models=(), **mem):
    with mock.patch.object(preflight, "MEMINFO", _meminfo(tmp_path, **mem)), mock.patch.object(
        preflight, "_loaded_ollama_models", return_value=list(models)
    ):
        return preflight.memory_warnings()


def test_healthy_machine_has_no_warnings(tmp_path):
    assert _warnings(tmp_path, available_gb=8) == []


def test_low_memory_and_heavy_swap_are_reported(tmp_path):
    out = _warnings(tmp_path, available_gb=1.0, swap_total_gb=19, swap_free_gb=10)
    assert any("1.0 GB of memory" in w for w in out)
    assert any("9.0 GB of swap" in w for w in out)


def test_two_loaded_models_are_reported_but_one_is_fine(tmp_path):
    assert _warnings(tmp_path, models=[("gemma3:4b", 4.3)], available_gb=8) == []
    out = _warnings(tmp_path, models=[("gemma3:4b", 4.3), ("qwen3.5:latest", 6.4)], available_gb=8)
    assert len(out) == 1 and "qwen3.5:latest" in out[0]


def test_unreadable_meminfo_never_blocks(tmp_path):
    with mock.patch.object(preflight, "MEMINFO", tmp_path / "missing"), mock.patch.object(
        preflight, "_loaded_ollama_models", return_value=[]
    ):
        assert preflight.memory_warnings() == []


def test_eta_text_uses_the_batch_pace():
    assert eta_text(0, 25, 0) == "0/25 done"
    assert eta_text(5, 25, 300) == "5/25 done, ~20 min left"  # 60s/job * 20 left
    assert eta_text(25, 25, 1500) == "25/25 done"
