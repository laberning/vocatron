---
id: ADR-0064
status: accepted
date: 2026-12-15
superseded_by: null
---

# ADR-0064: An install script for Linux and WSL

Supersedes ADR-0044 in part: the command on the `PATH` of someone who installs a release is a start
script of the installed copy, not a link into a clone. For developers ADR-0044 stays as it is.
Adds to ADR-0001 (releases) and ADR-0002 (ffmpeg and fdkaac are separate programs).

## Context and problem

Vocatron is used from a clone: `make setup` and `make install` need git, make, curl, ffmpeg 8
with libass and `fdkaac` from the system's package manager. That is a lot to ask of someone who
only wants to make karaoke tracks, and many distributions ship an older ffmpeg.

## Considered options

1. **One install script per release** that fetches the release archive, uv, ffmpeg and fdkaac,
   all pinned and checked, into one folder of the user, builds the locked environment there and
   puts a start script on the `PATH`.
2. **`uv tool install`** from the repository: it ignores `uv.lock`, so versions can drift, and it
   brings neither ffmpeg nor fdkaac.
3. **Instructions only**, for the package manager of each distribution.

## Decision

Option 1, for Linux and WSL2 on x86-64 with glibc 2.34 or newer (for example Ubuntu 22.04 and
later), which the fdkaac build needs; the script refuses an older system with a clear message.

- Each GitHub release carries `install.sh` and the source archive `vocatron-X.Y.Z.tar.gz`;
  `make release-files` makes both and writes the version and the archive's SHA-256 into the
  script. Running the script of the latest release installs or updates; `--uninstall` removes.
- Everything goes into `$XDG_DATA_HOME/vocatron` (by default `~/.local/share/vocatron`): one
  folder per version, the downloaded programs, and a shared cache with the models and timings
  that every version uses. Only the start script lies outside it, in `~/.local/bin`.
- The environment is `uv sync --locked --no-dev` with the CUDA or CPU build of PyTorch and the
  song provider, so an installed copy has exactly the packages of the release's lock.
- Every file the script downloads (release archive, uv, ffmpeg, the fdkaac packages) is pinned by
  address and checked by SHA-256 before use. ffmpeg is a GPL build of version 8.1 or newer from
  BtbN's month-end builds; fdkaac and its library come as Debian packages from
  snapshot.debian.org and are unpacked, not installed. Vocatron ships neither.
- The start script puts the downloaded programs first on the `PATH` of the Vocatron process only.
  It is replaced last, after the new version has answered; a failed update leaves the old version
  in use. A file in its place that the script did not write is not overwritten.
- An installed copy knows it is one (a marker file) and names the install command, never `make`,
  in its messages.

## Consequences

- A release is usable once its two files are on the GitHub release; the maintainer publishes them.
- Updates keep models, timings and the user's configuration; songs and tracks are never touched.
- Developers keep the clone, `make setup` and `make install`.
- ARM, macOS and a Windows installer are not covered.
