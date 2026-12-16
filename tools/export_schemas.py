"""Export the JSON schemas of the stage files, ``status.json`` and the wire models to ``schemas/``.

The stage files follow ADR-0006, the wire models of the song provider ADR-0061.

Run with ``make schemas``. A schema change needs a bump of the model's ``schema_version``; the
fast tests fail when a committed schema differs from its model or is missing.

Schema files of earlier versions stay in ``schemas/`` and never change. ``schemas/SHA256SUMS``
pins the SHA-256 of every committed schema file; this tool only adds lines for new versions and
stops, writing nothing, when a schema of an existing version would change.

The wire schemas of the song provider have one more, deliberate act: ``make schemas-provider``
(``--provider``) writes the five ``provider-*`` files again from the models and sets their lines
in the manifest, and touches nothing else. It corrects Vocatron's reading of API version 0 and
shows in the diff (ADR-0061).
"""

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from vocatron.core.provider.wire import wire_schema_files
from vocatron.core.schemas import (
    MANIFEST_NAME,
    extend_manifest,
    parse_manifest,
    render_manifest,
    replace_manifest_lines,
    schema_files,
)
from vocatron.stages.registry import schema_models

SCHEMA_DIR = Path(__file__).resolve().parent.parent / "schemas"


def main(argv: Sequence[str] | None = None, schema_dir: Path = SCHEMA_DIR) -> int:
    """Write the schema files and the manifest; return the exit code.

    Args:
        argv: The arguments; ``--provider`` rewrites the wire schemas of the provider on
            purpose, and nothing else. ``None`` takes the command line.
        schema_dir: The folder of the schema files.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--provider", action="store_true", help="rewrite the provider wire schemas")
    arguments = parser.parse_args(argv)
    schema_dir.mkdir(exist_ok=True)
    manifest_path = schema_dir / MANIFEST_NAME
    known: dict[str, str] = {}
    if manifest_path.exists():
        known = parse_manifest(manifest_path.read_text(encoding="utf-8"))
    if arguments.provider:
        files = wire_schema_files()
        digests = replace_manifest_lines(known, files)
    else:
        files = {**schema_files(schema_models()), **wire_schema_files()}
        try:
            digests = extend_manifest(known, files)
        except ValueError as error:
            print(f"error: {error}", file=sys.stderr)
            return 1
    for name, text in files.items():
        (schema_dir / name).write_text(text, encoding="utf-8", newline="\n")
        print(f"wrote schemas/{name}")
    manifest_path.write_text(render_manifest(digests), encoding="utf-8", newline="\n")
    print(f"wrote schemas/{MANIFEST_NAME}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
