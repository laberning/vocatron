"""Make the two files of a release: the source archive and the install script (ADR-0064).

``make release-files`` runs this. It writes ``dist/vocatron-X.Y.Z.tar.gz`` (``git archive`` of a
ref, packed the same way every time so that the checksum is stable) and ``dist/install.sh``, the
template ``install/install.sh`` of that ref with the version (from the ref's ``pyproject.toml``)
and the archive's SHA-256 written into it. Both
files go on the GitHub release (see ``docs/dev/releasing.md``); the maintainer publishes them.
"""

import argparse
import gzip
import hashlib
import subprocess
import sys
import tomllib
from pathlib import Path

import check_version

CLONE = Path(__file__).resolve().parents[1]
TEMPLATE = Path("install") / "install.sh"  # in the clone
VERSION_PLACEHOLDER = "@VERSION@"
SHA256_PLACEHOLDER = "@ARCHIVE_SHA256@"
SHA256_LENGTH = 64


def project_version(pyproject: str) -> str:
    """Return the version in the text of ``pyproject.toml``."""
    return str(tomllib.loads(pyproject).get("project", {}).get("version", ""))


def render_script(template: str, version: str, archive_sha256: str) -> str:
    """Write the version and the archive's checksum into the install script template.

    Args:
        template: The text of ``install/install.sh``.
        version: The release version (``X.Y.Z``).
        archive_sha256: The SHA-256 of ``vocatron-X.Y.Z.tar.gz`` as 64 hexadecimal digits.

    Raises:
        ValueError: If the version or the checksum is malformed, or the template lacks a
            placeholder or has it more than the expected times.
    """
    if len(archive_sha256) != SHA256_LENGTH or set(archive_sha256) - set("0123456789abcdef"):
        raise ValueError(f"not a SHA-256: {archive_sha256!r}")
    if not check_version.TAG.match(f"v{version}"):
        raise ValueError(f"not a version X.Y.Z: {version!r}")
    assignments = {
        f'VERSION="{VERSION_PLACEHOLDER}"': f'VERSION="{version}"',
        f'ARCHIVE_SHA256="{SHA256_PLACEHOLDER}"': f'ARCHIVE_SHA256="{archive_sha256}"',
    }
    for old, new in assignments.items():
        if template.count(old) != 1:
            raise ValueError(f"the template must hold exactly one {old}")
        template = template.replace(old, new)
    return template


def pack(tar_bytes: bytes) -> bytes:
    """Gzip ``tar_bytes`` without a name or a time, so the same tree gives the same bytes."""
    return gzip.compress(tar_bytes, compresslevel=9, mtime=0)


def git_archive(root: Path, ref: str, version: str) -> bytes:
    """Return the tar of ``ref`` with every path below ``vocatron-<version>/``.

    Raises:
        subprocess.CalledProcessError: If git cannot make the archive (for example no such ref).
    """
    result = subprocess.run(
        ["git", "archive", "--format=tar", f"--prefix=vocatron-{version}/", ref],
        cwd=root,
        check=True,
        capture_output=True,
    )
    return result.stdout


def git_show(root: Path, ref: str, path: Path) -> str:
    """Return the text of ``path`` as it is in ``ref`` (not as it is in the working tree).

    Raises:
        subprocess.CalledProcessError: If the ref or the file in it does not exist.
    """
    result = subprocess.run(
        ["git", "show", f"{ref}:{path.as_posix()}"],
        cwd=root,
        check=True,
        capture_output=True,
    )
    return result.stdout.decode("utf-8")


def make_files(root: Path, out: Path, ref: str, archive: Path | None = None) -> tuple[Path, Path]:
    """Write the archive and the script into ``out`` and return their paths.

    The version and the template are read from ``ref``, so the script always fits the archive,
    whatever the working tree holds.

    Args:
        root: The clone.
        out: The folder to write into (created).
        ref: The git ref to archive; a release is made from its tag.
        archive: A ready-made ``.tar.gz`` to use instead of archiving ``ref`` (its checksum goes
            into the script).

    Raises:
        ValueError: If the version of the project is not the one of a release, or the template is
            wrong.
        subprocess.CalledProcessError: If ``ref`` does not exist or has no install script (a ref
            made before the install script).
    """
    version = project_version(git_show(root, ref, Path("pyproject.toml")))
    template = git_show(root, ref, TEMPLATE)
    data = pack(git_archive(root, ref, version)) if archive is None else archive.read_bytes()
    out.mkdir(parents=True, exist_ok=True)
    archive_path = out / f"vocatron-{version}.tar.gz"
    archive_path.write_bytes(data)
    script_path = out / "install.sh"
    script_path.write_text(
        render_script(template, version, hashlib.sha256(data).hexdigest()),
        encoding="utf-8",
        newline="\n",
    )
    script_path.chmod(0o755)
    return archive_path, script_path


def main(argv: list[str]) -> int:
    """Make the release files; print what was written and the checksum."""
    parser = argparse.ArgumentParser(description="Make the release archive and install script.")
    parser.add_argument("--out", type=Path, default=CLONE / "dist", help="folder to write into")
    parser.add_argument("--ref", default="HEAD", help="git ref to archive (default HEAD)")
    parser.add_argument("--archive", type=Path, help="use this .tar.gz instead of archiving a ref")
    args = parser.parse_args(argv)
    try:
        archive_path, script_path = make_files(CLONE, args.out, args.ref, args.archive)
    except subprocess.CalledProcessError as error:
        print(f"release-files: {error.stderr.decode('utf-8', 'replace').strip()}", file=sys.stderr)
        return 1
    except (ValueError, OSError) as error:
        print(f"release-files: {error}", file=sys.stderr)
        return 1
    digest = hashlib.sha256(archive_path.read_bytes()).hexdigest()
    print(f"{archive_path}\n{script_path}\narchive sha256 {digest}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
