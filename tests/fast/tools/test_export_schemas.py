"""Stage 1: ``tools/export_schemas.py`` never rewrites a committed schema on a normal run, and
the deliberate provider run rewrites the provider files and their lines only."""

import shutil
from pathlib import Path

import pytest

import export_schemas
from vocatron.core.provider.wire import wire_schema_files
from vocatron.core.schemas import MANIFEST_NAME, parse_manifest, render_manifest, schema_digest

COMMITTED = export_schemas.SCHEMA_DIR


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    """A copy of the committed schemas to run the tool on."""
    copy = tmp_path / "schemas"
    shutil.copytree(COMMITTED, copy)
    return copy


def snapshot(folder: Path) -> dict[str, bytes]:
    return {path.name: path.read_bytes() for path in folder.iterdir()}


def test_the_committed_provider_schemas_are_what_the_models_give() -> None:
    for name, text in wire_schema_files().items():
        assert (COMMITTED / name).read_bytes() == text.encode("utf-8")


def test_the_normal_run_changes_nothing_when_the_models_match(folder: Path) -> None:
    before = snapshot(folder)
    assert export_schemas.main([], folder) == 0
    assert snapshot(folder) == before


def test_the_normal_run_refuses_a_provider_schema_that_would_change_and_writes_nothing(
    folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    name = next(iter(wire_schema_files()))
    manifest = parse_manifest((folder / MANIFEST_NAME).read_text(encoding="utf-8"))
    manifest[name] = schema_digest("an older reading\n")
    (folder / MANIFEST_NAME).write_text(render_manifest(manifest), encoding="utf-8")
    before = snapshot(folder)
    assert export_schemas.main([], folder) == 1
    assert f"{name} would change" in capsys.readouterr().err
    assert snapshot(folder) == before


def test_the_provider_run_rewrites_the_provider_files_and_their_lines_only(folder: Path) -> None:
    names = set(wire_schema_files())
    manifest = parse_manifest((folder / MANIFEST_NAME).read_text(encoding="utf-8"))
    for name in names:
        (folder / name).write_text("{}\n", encoding="utf-8")  # an old reading of the shape
        manifest[name] = schema_digest("{}\n")
    (folder / MANIFEST_NAME).write_text(render_manifest(manifest), encoding="utf-8")
    untouched = names | {MANIFEST_NAME}
    others = {name: data for name, data in snapshot(folder).items() if name not in untouched}
    others_pinned = {name: digest for name, digest in manifest.items() if name not in names}

    assert export_schemas.main(["--provider"], folder) == 0

    after = snapshot(folder)
    for name, text in wire_schema_files().items():
        assert after[name] == text.encode("utf-8")
    assert {name: data for name, data in after.items() if name not in untouched} == others
    rewritten = parse_manifest(after[MANIFEST_NAME].decode("utf-8"))
    assert {name: rewritten[name] for name in rewritten if name not in names} == others_pinned
    for name, text in wire_schema_files().items():
        assert rewritten[name] == schema_digest(text)
    assert (folder / MANIFEST_NAME).read_bytes() == (COMMITTED / MANIFEST_NAME).read_bytes()


def test_the_provider_run_leaves_a_stage_schema_that_differs_alone(folder: Path) -> None:
    stage_file = next(path for path in folder.glob("*.json") if "provider" not in path.name)
    stage_file.write_text("{}\n", encoding="utf-8")
    assert export_schemas.main(["--provider"], folder) == 0
    assert stage_file.read_text(encoding="utf-8") == "{}\n"


def test_the_failing_test_names_the_deliberate_target() -> None:
    source = (Path(__file__).parents[2] / "fast/core/provider/test_wire.py").read_text("utf-8")
    assert "make schemas-provider" in source
    makefile = (COMMITTED.parent / "Makefile").read_text(encoding="utf-8")
    assert "\nschemas-provider:" in makefile
    assert "export_schemas.py --provider" in makefile
