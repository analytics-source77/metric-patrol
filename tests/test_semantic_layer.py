"""Contract & integrity tests for `semantic_layer/` and `agents/registry/`."""

from __future__ import annotations

from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
SAFE_GSHEETS_ACCESS_MODES = {"read_only", "append_only", "append_or_update_by_key"}


def _load_yaml(path: Path) -> dict:
    with path.open("r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    assert isinstance(data, dict), f"Expected YAML dict in {path}"
    return data


def test_all_semantic_layer_and_agent_registry_yamls_parse_cleanly() -> None:
    yaml_files = [
        *sorted((REPO_ROOT / "semantic_layer").rglob("*.yaml")),
        *sorted((REPO_ROOT / "agents" / "registry").rglob("*.yaml")),
    ]
    assert len(yaml_files) >= 10, "Expected semantic layer and agent registry YAML specs"

    for yaml_path in yaml_files:
        parsed = _load_yaml(yaml_path)
        assert parsed, f"YAML file is empty: {yaml_path}"


def test_gsheets_catalog_enforces_safe_access_modes_and_formula_protection() -> None:
    catalog_path = REPO_ROOT / "semantic_layer" / "gsheets" / "gsheets_catalog.yaml"
    catalog = _load_yaml(catalog_path)

    policy = catalog["formula_protection_policy"]
    assert policy["enforce_writable_column_allowlist"] is True
    assert policy["never_overwrite_formula_cells"] is True
    assert policy["require_hitl_for_all_writes"] is True

    sheets = catalog["sheets"]
    expected_tabs = {"Monthly_Targets", "Approved_Hypotheses", "Promo_Events", "Anomaly_Tracker"}
    assert expected_tabs.issubset(sheets.keys())

    for tab_name, cfg in sheets.items():
        mode = cfg["access_mode"]
        assert mode in SAFE_GSHEETS_ACCESS_MODES, f"Unsafe access_mode `{mode}` on {tab_name}"
        assert cfg["spreadsheet_id_env"].startswith("${GSHEETS_"), (
            f"{tab_name} must reference an env placeholder, not a hardcoded spreadsheet ID"
        )

        if mode == "read_only":
            assert "writable_columns" not in cfg
        else:
            assert cfg.get("hitl_required") is True, f"Writable sheet {tab_name} must require HITL"
            assert cfg.get("idempotency_key"), f"Writable sheet {tab_name} must define idempotency_key"
            writable = set(cfg.get("writable_columns", []))
            protected = set(cfg.get("protected_formula_columns", []))
            assert writable, f"Writable sheet {tab_name} must define writable_columns allowlist"
            assert writable.isdisjoint(protected), (
                f"Formula columns overlap writable_columns on {tab_name}: {writable & protected}"
            )


def test_all_agent_referenced_paths_and_sheets_exist() -> None:
    catalog = _load_yaml(REPO_ROOT / "semantic_layer" / "gsheets" / "gsheets_catalog.yaml")
    catalog_sheets = catalog["sheets"]

    agent_files = sorted((REPO_ROOT / "agents" / "registry").glob("*.yaml"))
    assert len(agent_files) == 3

    for agent_file in agent_files:
        spec = _load_yaml(agent_file)
        ctx = spec["semantic_context"]

        # Prompt template exists
        prompt_path = REPO_ROOT / ctx["prompt_template"]
        assert prompt_path.is_file(), f"Missing prompt template: {ctx['prompt_template']}"

        # GSheets catalog exists and every referenced tab exists
        gsheets_catalog_path = REPO_ROOT / ctx["gsheets_catalog"]
        assert gsheets_catalog_path.is_file(), f"Missing gsheets catalog: {ctx['gsheets_catalog']}"
        for tab in ctx.get("gsheets_read_tabs", []):
            assert tab in catalog_sheets, f"{agent_file.name} references unknown GSheets tab `{tab}`"

        outputs = spec.get("outputs", {})
        for sync_key in ("on_verify_gsheets_sync", "on_approve_gsheets_append"):
            if sync_key in outputs:
                target_tab = outputs[sync_key]
                assert target_tab in catalog_sheets, (
                    f"{agent_file.name} references unknown target tab `{target_tab}`"
                )
                assert catalog_sheets[target_tab]["access_mode"] != "read_only"

        # Marts exist and define freshness_sla_hours
        for mart_rel in ctx.get("dwh_marts", []):
            mart_path = REPO_ROOT / mart_rel
            assert mart_path.is_file(), f"Missing mart YAML: {mart_rel}"
            mart_doc = _load_yaml(mart_path)
            assert mart_doc.get("freshness_sla_hours") == 24

        # Web analytics catalogs exist
        for web_rel in ctx.get("web_analytics", []):
            assert (REPO_ROOT / web_rel).is_file(), f"Missing web analytics file: {web_rel}"

        # Metrics, their ClickHouse SQL files, and their mart dependencies exist
        for metric_rel in ctx.get("metrics", []):
            metric_path = REPO_ROOT / metric_rel
            assert metric_path.is_file(), f"Missing metric YAML: {metric_rel}"
            metric_doc = _load_yaml(metric_path)

            sql_rel = metric_doc["sql_path"]
            sql_path = REPO_ROOT / sql_rel
            assert sql_path.is_file(), f"Missing metric SQL: {sql_rel}"
            sql_text = sql_path.read_text(encoding="utf-8")
            assert "if(" in sql_text, f"ClickHouse zero-division guard missing in {sql_rel}"

            for dep_rel in metric_doc.get("depends_on", []):
                assert (REPO_ROOT / dep_rel).is_file(), f"Missing metric dependency: {dep_rel}"
