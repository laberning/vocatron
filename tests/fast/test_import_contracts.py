"""Stage 1: the import contracts that keep the provider layer where ADR-0058 puts it.

``make static`` runs the contracts (import-linter); this checks that they are still declared, so
a contract cannot be dropped to make a change pass.
"""

import subprocess
import sys
import tomllib
from pathlib import Path

PYPROJECT = Path(__file__).resolve().parents[2] / "pyproject.toml"


def contracts() -> dict[str, dict[str, object]]:
    data = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))
    return {c["name"]: c for c in data["tool"]["importlinter"]["contracts"]}


def strings(contract: dict[str, object], key: str) -> list[str]:
    value = contract[key]
    assert isinstance(value, list)
    assert all(isinstance(item, str) for item in value)
    return [str(item) for item in value]


def named(part: str) -> dict[str, object]:
    found = [c for name, c in contracts().items() if part in name]
    assert len(found) == 1, f"expected one contract with {part!r} in its name"
    return found[0]


def test_provider_sits_between_cli_and_stages() -> None:
    assert strings(named("Layers"), "layers") == [
        "vocatron.cli",
        "vocatron.provider",
        "vocatron.stages",
        "vocatron.engines",
        "vocatron.lab",
        "vocatron.core",
    ]


def test_only_provider_imports_the_http_libraries() -> None:
    contract = named("HTTP server libraries")
    assert contract["type"] == "forbidden"
    assert sorted(strings(contract, "forbidden_modules")) == ["starlette", "uvicorn"]
    sources = strings(contract, "source_modules")
    assert "vocatron.provider" not in sources
    assert {"vocatron.cli", "vocatron.stages", "vocatron.engines", "vocatron.core"} <= set(sources)
    # Indirect imports count: the one way from cli to the libraries is the import of serve.
    assert "allow_indirect_imports" not in contract
    assert strings(contract, "ignore_imports") == ["vocatron.cli.app -> vocatron.provider.serve"]


def test_the_cli_loads_no_server_library_until_serve_runs() -> None:
    probe = (
        "import sys, vocatron.cli.app; "
        "names = ('starlette', 'uvicorn', 'vocatron.provider'); "
        "print(sorted(m for m in names if m in sys.modules))"
    )
    loaded = subprocess.run(  # a fresh interpreter: this one has imported them for other tests
        [sys.executable, "-c", probe], capture_output=True, text=True, check=True, timeout=30
    )
    assert loaded.stdout.strip() == "[]"


def test_provider_uses_engine_protocols_only_and_not_lab() -> None:
    protocols = named("provider uses engine protocols only")
    assert strings(protocols, "source_modules") == ["vocatron.provider"]
    assert strings(protocols, "forbidden_modules") == ["vocatron.engines"]
    assert strings(protocols, "ignore_imports") == [
        "vocatron.provider.** -> vocatron.engines.protocols",
        "vocatron.stages.** -> vocatron.engines.protocols",
    ]
    assert "allow_indirect_imports" not in protocols
    assert "vocatron.provider" in strings(named("do not import lab"), "source_modules")
