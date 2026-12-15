"""Phase 9.6 Section I.1 — centralized typed extraction configuration."""
from __future__ import annotations

import json

from app.extraction.config import (CONFIG_VERSION, ExtractionConfig,
                                   config_file, default_config, load_config)
from app.extraction.schema import scan_primary_lines


def test_defaults_are_valid_and_versioned():
    cfg = default_config()
    cfg.validate()
    assert cfg.version == CONFIG_VERSION
    assert cfg.reconciliation.tolerance_paise == 0
    assert cfg.duplicate_detection.exact_identity_only is True
    assert cfg.ocr.engine == "tesseract"          # local only, never cloud
    assert cfg.pdf_layout.repeat_table_headers is True


def test_missing_file_yields_defaults_without_warnings(tmp_path, monkeypatch):
    monkeypatch.setenv("GOVCLAIM_EXTRACTION_CONFIG_PATH",
                       str(tmp_path / "nope.json"))
    cfg, warnings = load_config()
    assert warnings == []
    assert cfg.to_dict() == default_config().to_dict()


def test_corrupt_file_falls_back_with_warning(tmp_path, monkeypatch):
    path = tmp_path / "bad.json"
    path.write_text("{oops", encoding="utf-8")
    monkeypatch.setenv("GOVCLAIM_EXTRACTION_CONFIG_PATH", str(path))
    cfg, warnings = load_config()
    assert cfg.to_dict() == default_config().to_dict()
    assert any("config_unreadable" in w for w in warnings)


def test_invalid_values_rejected_to_defaults(tmp_path, monkeypatch):
    """Safety floors cannot be weakened by configuration."""
    raw = default_config().to_dict()
    raw["reconciliation"]["tolerance_paise"] = 5      # would hide 5p drift
    raw["duplicate_detection"]["exact_identity_only"] = False
    path = tmp_path / "weak.json"
    path.write_text(json.dumps(raw), encoding="utf-8")
    monkeypatch.setenv("GOVCLAIM_EXTRACTION_CONFIG_PATH", str(path))
    cfg, warnings = load_config()
    assert cfg.reconciliation.tolerance_paise == 0
    assert cfg.duplicate_detection.exact_identity_only is True
    assert any("config_rejected" in w for w in warnings)


def test_unsupported_version_falls_back(tmp_path, monkeypatch):
    path = tmp_path / "future.json"
    path.write_text(json.dumps({"version": 99}), encoding="utf-8")
    monkeypatch.setenv("GOVCLAIM_EXTRACTION_CONFIG_PATH", str(path))
    cfg, warnings = load_config()
    assert cfg.version == CONFIG_VERSION
    assert any("config_version" in w for w in warnings)


def test_unknown_keys_warned_but_valid_sections_kept(tmp_path, monkeypatch):
    raw = default_config().to_dict()
    raw["mystery_section"] = {"x": 1}
    raw["ocr"]["min_chars_per_page"] = 80
    path = tmp_path / "partial.json"
    path.write_text(json.dumps(raw), encoding="utf-8")
    monkeypatch.setenv("GOVCLAIM_EXTRACTION_CONFIG_PATH", str(path))
    cfg, warnings = load_config()
    assert cfg.ocr.min_chars_per_page == 80     # valid override applied
    assert any("config_unknown_keys" in w for w in warnings)


def test_load_never_raises_on_garbage(tmp_path, monkeypatch):
    for blob in ("", "[]", '"text"', '{"version": "1"}',
                 '{"field_aliases": {"age": 42}}'):
        p = tmp_path / "g.json"
        p.write_text(blob, encoding="utf-8")
        monkeypatch.setenv("GOVCLAIM_EXTRACTION_CONFIG_PATH", str(p))
        cfg, warnings = load_config()           # must not raise
        assert isinstance(cfg, ExtractionConfig)
        cfg.validate()


def test_config_aliases_drive_field_scanning(tmp_path, monkeypatch):
    """A configured alias extension is picked up by the scanner."""
    raw = default_config().to_dict()
    raw["field_aliases"]["bpl"].append(r"poverty\s*line\s*card")
    path = tmp_path / "alias.json"
    path.write_text(json.dumps(raw), encoding="utf-8")
    monkeypatch.setenv("GOVCLAIM_EXTRACTION_CONFIG_PATH", str(path))
    cfg, _ = load_config()
    got = scan_primary_lines(["Poverty Line Card : PL-77"], page=1, cfg=cfg)
    assert got["bpl"].value == "PL-77"


def test_config_file_env_override(monkeypatch, tmp_path):
    monkeypatch.setenv("GOVCLAIM_EXTRACTION_CONFIG_PATH",
                       str(tmp_path / "custom.json"))
    assert config_file() == str(tmp_path / "custom.json")
