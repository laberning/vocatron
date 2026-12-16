"""A mirror of fake downloads and runners for the install script (no test needs a network)."""

import hashlib
import io
import os
import re
import subprocess
import tarfile
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import release_files

ROOT = Path(__file__).resolve().parents[2]
TEMPLATE = ROOT / "install" / "install.sh"
UV_FILE = "uv-x86_64-unknown-linux-gnu.tar.gz"
FFMPEG_FILE = "ffmpeg-n8.1.3-1018-g945159fc5b-linux64-gpl-8.1.tar.xz"
FDKAAC_FILE = "fdkaac_1.0.6-0.1_amd64.deb"
LIBFDK_FILE = "libfdk-aac2_2.0.2-1_amd64.deb"

FAKE_UV = """#!/bin/sh
echo "$@" >> "$UV_LOG"
[ "$1" != sync ] || echo "${UV_LINK_MODE:-}" >> "$UV_LOG.link"
if [ "$1" = sync ]; then
  [ -z "${FAKE_UV_FAIL:-}" ] || { echo "uv: could not reach the package index" >&2; exit 1; }
  if [ -n "${FAKE_UV_HANG:-}" ]; then : > "$FAKE_UV_HANG"; sleep 30; fi
  mkdir -p .venv/bin
  cat > .venv/bin/vocatron <<EOF2
#!/bin/sh
case "\\$1" in
  --version) cat "$PWD/VERSION" ;;
  doctor) echo "doctor: ffmpeg=\\$(command -v ffmpeg) fdkaac=\\$(command -v fdkaac)" ;;
  fdkaac) fdkaac --help || true ;;
esac
EOF2
  chmod +x .venv/bin/vocatron
fi
"""
FAKE_FFMPEG = '#!/bin/sh\necho "ffmpeg version 8.1.3-fake"\n'
FAKE_FDKAAC = """#!/bin/sh
[ -z "${FAKE_FDKAAC_BROKEN:-}" ] || { echo "version GLIBC_2.34 not found" >&2; exit 127; }
echo "fdkaac 1.0.6 fake, libraries in $LD_LIBRARY_PATH"
exit 1  # the real one ends its help with a failure code
"""


Mode = Literal["w:gz", "w:xz"]


def tar_bytes(files: dict[str, tuple[bytes, int]], mode: Mode) -> bytes:
    """Return a tar archive of ``{name: (content, permissions)}`` in ``mode``."""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode=mode) as archive:
        for name, (content, permissions) in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(content)
            info.mode = permissions
            archive.addfile(info, io.BytesIO(content))
    return buffer.getvalue()


def ar_bytes(members: list[tuple[str, bytes]]) -> bytes:
    """Return an ``ar`` archive, the container of a ``.deb`` file."""
    out = b"!<arch>\n"
    for name, data in members:
        header = f"{name + '/':<16}{0:<12}{0:<6}{0:<6}{'100644':<8}{len(data):<10}`\n"
        out += header.encode() + data + (b"\n" if len(data) % 2 else b"")
    return out


def deb_bytes(path: str, content: bytes, mode: int, package: str) -> bytes:
    """Return a ``.deb`` of one file and its copyright note."""
    data = tar_bytes(
        {
            path: (content, mode),
            f"./usr/share/doc/{package}/copyright": (b"fake licence\n", 0o644),
        },
        "w:xz",
    )
    return ar_bytes(
        [
            ("debian-binary", b"2.0\n"),
            ("control.tar.xz", tar_bytes({"./control": (b"Package: x\n", 0o644)}, "w:xz")),
            ("data.tar.xz", data),
        ]
    )


def release_archive(version: str) -> bytes:
    """Return the source archive of a fake release."""
    return tar_bytes(
        {
            f"vocatron-{version}/VERSION": (f"{version}\n".encode(), 0o644),
            f"vocatron-{version}/pyproject.toml": (b"[project]\n", 0o644),
        },
        "w:gz",
    )


@dataclass
class Result:
    """What one run of the script left."""

    code: int
    out: str
    err: str


class InstallKit:
    """A home folder, a mirror with fake downloads and the script rendered for them."""

    def __init__(self, root: Path) -> None:
        self.home = root / "home"
        self.mirror = root / "mirror"
        self.stub_bin = root / "stub-bin"
        self.uv_log = root / "uv.log"
        self.home.mkdir()
        self.mirror.mkdir()
        self.stub_bin.mkdir()
        self.bin = self.home / ".local" / "bin"
        self.data = self.home / ".local" / "share" / "vocatron"
        self.command = self.bin / "vocatron"
        self.root = root
        self.env_extra: dict[str, str] = {}
        self.pins: dict[str, str] = {}
        self._put(
            UV_FILE,
            tar_bytes({"uv-x86_64-unknown-linux-gnu/uv": (FAKE_UV.encode(), 0o755)}, "w:gz"),
            "UV",
        )
        self._put(
            FFMPEG_FILE,
            tar_bytes({"ffmpeg-fake/bin/ffmpeg": (FAKE_FFMPEG.encode(), 0o755)}, "w:xz"),
            "FFMPEG",
        )
        self._put(
            FDKAAC_FILE,
            deb_bytes("./usr/bin/fdkaac", FAKE_FDKAAC.encode(), 0o755, "fdkaac"),
            "FDKAAC",
        )
        self._put(
            LIBFDK_FILE,
            deb_bytes("./usr/lib/x86_64-linux-gnu/libfdk-aac.so.2", b"lib", 0o644, "libfdk-aac2"),
            "LIBFDK",
        )

    def _put(self, name: str, data: bytes, pin: str) -> None:
        (self.mirror / name).write_bytes(data)
        self.pins[pin] = hashlib.sha256(data).hexdigest()

    def corrupt(self, name: str) -> None:
        """Change the bytes of a download so that its pinned checksum no longer fits."""
        (self.mirror / name).write_bytes(b"not what was pinned")

    def release(self, version: str) -> Path:
        """Put the archive of ``version`` on the mirror and return the script made for it."""
        data = release_archive(version)
        (self.mirror / f"vocatron-{version}.tar.gz").write_bytes(data)
        text = release_files.render_script(
            TEMPLATE.read_text(encoding="utf-8"), version, hashlib.sha256(data).hexdigest()
        )
        for pin, digest in self.pins.items():
            text = re.sub(
                rf'^{pin}_SHA256="[0-9a-f]+"', f'{pin}_SHA256="{digest}"', text, flags=re.M
            )
        script = self.root / f"install-{version}.sh"
        script.write_text(text, encoding="utf-8")
        return script

    def environment(self) -> dict[str, str]:
        """Return the environment of a run: a clean home, the mirror, a small search path."""
        env = {
            "HOME": str(self.home),
            "PATH": f"{self.stub_bin}:{os.environ['PATH']}",
            "VOCATRON_MIRROR": str(self.mirror),
            "VOCATRON_TORCH": "cpu",
            "UV_LOG": str(self.uv_log),
            "VOCATRON_MIN_FREE_MB": "1",  # the disk of the test machine is not under test
        }
        return env | self.env_extra

    def run(self, script: Path, *args: str, timeout: float = 60) -> Result:
        """Run the script with ``sh`` and return its exit code and output."""
        done = subprocess.run(
            ["sh", str(script), *args],
            env=self.environment(),
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=timeout,
            check=False,
        )
        return Result(done.returncode, done.stdout, done.stderr)

    def stub(self, name: str, body: str) -> None:
        """Put a program ahead of the real ones on the search path."""
        path = self.stub_bin / name
        path.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
        path.chmod(0o755)

    def link_modes(self) -> list[str]:
        """Return the ``UV_LINK_MODE`` of every sync of the fake uv."""
        path = Path(f"{self.uv_log}.link")
        return path.read_text(encoding="utf-8").splitlines() if path.exists() else []

    def uv_calls(self) -> list[str]:
        """Return the arguments of every call of the fake uv, one string each."""
        return self.uv_log.read_text(encoding="utf-8").splitlines() if self.uv_log.exists() else []

    def versions(self) -> list[str]:
        """Return the names of the installed version folders."""
        folder = self.data / "versions"
        return sorted(path.name for path in folder.iterdir()) if folder.is_dir() else []
