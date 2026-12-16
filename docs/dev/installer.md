# The install script

One shell script, `install/install.sh`, installs, updates and removes Vocatron for a user on
Linux and WSL2 (x86-64) without root (ADR-0064). This page is for the people who change it. The
user's view is in the [install guide](../user/install.md); how its two release files are made is in
[Releasing](releasing.md).

## Shape

```mermaid
---
config:
  look: handDrawn
---
flowchart LR
    subgraph R1 [" "]
        A[Check system<br/>and disk space] --> B[Fetch and check<br/>uv, ffmpeg, fdkaac]
    end
    subgraph R2 [" "]
        C[Build the version's<br/>folder with uv sync] --> D[Try it:<br/>vocatron --version] ==> E[Replace the<br/>start script]
    end
    B --> C
    E --> F[Remove the<br/>old version]
```

- **Template and release:** `install/install.sh` holds two placeholders (`VERSION` and
  `ARCHIVE_SHA256`). `make release-files` (`tools/release_files.py`) writes them and puts the
  script and the source archive into `dist/`. The unrendered template refuses to install.
- **POSIX `sh`:** it runs under dash. It needs `curl`, `tar`, `xz`, `gzip`, `sha256sum` and the usual
  base tools, and checks for them. The `.deb` files are unpacked by a few lines of shell that read
  the `ar` container, so no `binutils` is needed.
- **Folders:** `$XDG_DATA_HOME/vocatron` (default `~/.local/share/vocatron`) holds
  `versions/X.Y.Z-torch/` (the release with its `.venv`; the name has the PyTorch build so that the
  other build of the same version is a separate folder), `tools/<name>-<version>/` and `cache/`
  (models, timings, uv's cache, Python). `.cache` in a version folder is a link to `cache/`, so the
  program's own paths (`<clone>/.cache/models`) stay as they are. The marker file
  `.vocatron-home` says the folder is ours to delete; a folder that exists, is not empty and has
  no marker is never taken over (removal deletes the folder whole). A relative `XDG_DATA_HOME` or
  `XDG_STATE_HOME` is ignored, as the XDG rules say, and `VOCATRON_BIN_DIR` must be absolute.
  Only `~/.local/bin/vocatron` lies outside.
- **The start script** is replaced last, with a file moved over the old one. It is recognised by a
  marker line; a command without it (a link of `make install`, say) is never replaced or removed.
  It puts the tools first on the `PATH` of the Vocatron process only. `fdkaac` is a small wrapper
  that sets `LD_LIBRARY_PATH` for itself, so ffmpeg and PyTorch never see the Debian library.
- **Failure and interruption:** until the start script is replaced, a trap removes the scratch
  folder, the version folder this run built and a half-written start script, and, for a first
  install, the whole folder, so nothing is half-installed. The old
  version is never touched before the switch. A version folder is complete once `.installed` is
  written, as the last step. Beware of `set -e` in a subshell inside an `||` list: it does not act
  there, hence the explicit `|| exit 1` after `uv sync`.
- **uv's cache:** `cache/uv` stays between versions and the environment is built with
  `UV_LINK_MODE=hardlink`, so unchanged packages are reused at no extra disk space. Hard links need
  one file system: the script compares the device of the cache and of the version folder and falls
  back to `copy` with a note. After a build a plain `uv cache prune` drops entries nothing uses
  (never `--ci`, which drops the wheels); the wheels of packages an update replaced stay, as uv
  does not know which environments still use them. `--uninstall` removes the cache with the folder.
- **Forced PyTorch build:** `VOCATRON_TORCH=cuda|cpu` is written to `torch-choice` in the data
  folder once the install has worked, and later runs without the variable use it;
  `VOCATRON_TORCH=auto` deletes the file and chooses by `nvidia-smi`. The fix that `doctor` shows
  for a CPU build (`INSTALL_COMMAND_CUDA`) sets the variable, so it sticks.
- **Marker of an installed copy:** `.installed` in the version folder (`INSTALLED_MARKER` in
  `core/system.py`; a test keeps the script and the program in step). `LocalSystemProbe` turns it
  into the setup kind `installed`.

## Messages by setup kind

`core/system.py` has one rule for what a fix may tell the user to run: `SetupKind` is `clone`
(`make`), `windows` (`uv`) or `installed` (the install command). `ffmpeg_missing_problem`,
`fdkaac_check`, `torch_problems`, `provider_missing_problem` and the check builders take the kind;
`doctor` and `vocatron serve` ask `SystemProbe.setup_kind()`. A new fix names its command in the
tables there (one per fix, keyed by the kind); a test checks that an installed copy never names
`make`.

## Pins

Every file the script downloads is pinned by address and SHA-256 at the top of the script. A test
checks the shapes and that the uv pin is the one of `pyproject.toml`.

| File | Source | Note |
|---|---|---|
| uv | GitHub release of astral-sh/uv | the version of `[tool.uv] required-version` |
| ffmpeg | BtbN FFmpeg-Builds, a month-end `autobuild-YYYY-MM-DD-...` release, `linux64-gpl-8.1` | daily builds are deleted, the month-end ones stay; take the SHA-256 from the release's asset list |
| fdkaac, libfdk-aac2 | `https://snapshot.debian.org/file/<sha1>/<name>.deb` | the SHA-1 is the file's address in the archive; find it with `/mr/binary/<package>/<version>/binfiles?fileinfo=1` and take the `amd64` entry |

To change a pin: download the file, compute its SHA-256, write both into the script, then run the
trial below with the new file. The trial of the first pins (December 2026) found that the Debian
build of `fdkaac` 1.0.6 needs glibc 2.34: it ran on Ubuntu 22.04 and 26.04 and failed on Ubuntu
20.04, where ffmpeg ran. The script therefore demands glibc 2.34 and says so (`MIN_GLIBC_MINOR`).
ffmpeg's `libass` shapes with HarfBuzz in the downloaded build (`Shaper: ... HarfBuzz-ng ...
(COMPLEX)` with `-v verbose`), as the `ass` filter with `shaping=complex` needs (ADR-0063).

## Tests

- **Stage 1** (`tests/fast/tools/test_install_script.py`): the script runs under `sh` in a fresh
  home folder against a mirror of fake downloads (`tests/fakes/installer.py`: a fake uv that writes a
  fake `vocatron`, a fake ffmpeg, two fake `.deb` files made by a small `ar` writer). `VOCATRON_MIRROR`
  makes the script fetch every file from a local folder by its name; the checksums still apply, so
  the test script is rendered with the checksums of the fakes. Covered: install, update, the same
  version again, a failed and an interrupted update, wrong checksums, no network, too little disk,
  unsupported systems, a missing program, a foreign command, removal. Nothing needs a network or
  root.
- `tests/fast/tools/test_release_archive.py`: rendering of the template, the stable archive, the
  pins.
- **Real run in a clean container** (no automated test: it needs the network and several GB): in a
  throwaway container of Ubuntu 22.04 with only `curl`, `ca-certificates` and `xz-utils`, as a user
  without root, run a rendered `install.sh` with `VOCATRON_MIRROR` pointing at a folder with the
  pinned files and the release archive (`make release-files` renders the committed script; for a
  script that is not committed yet, call `release_files.render_script` on it with the archive's
  SHA-256), then update from a second archive, make a demo song on the
  CPU (the CPU needs `batch.time_limit_factor: 40` for a four-minute song), and remove. Cap the
  container (`--cpus 4 --memory 8g`) and run nothing else heavy meanwhile.
