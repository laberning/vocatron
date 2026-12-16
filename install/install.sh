#!/bin/sh
# Vocatron installer for Linux and WSL2 on x86-64 (ADR-0064).
#
#   curl -fsSL https://github.com/laberning/vocatron/releases/latest/download/install.sh | sh
#   curl -fsSL https://github.com/laberning/vocatron/releases/latest/download/install.sh | sh -s -- --uninstall
#
# This file is the template: `make release-files` writes the version and the checksum of the
# release archive into the two lines below and publishes the result next to the archive.
#
# What it does: checks the system, downloads the release and the programs it needs (every file
# pinned by address and SHA-256, checked before use), builds the locked environment in a folder of
# its own, tries it, and only then replaces the `vocatron` command in ~/.local/bin. Everything else
# lies in $XDG_DATA_HOME/vocatron (default ~/.local/share/vocatron). No root, nothing outside these
# two places. Running it again updates; models and timings are kept.
#
# For tests and special cases (all optional):
#   VOCATRON_TORCH=cuda|cpu   force the PyTorch build; the choice is remembered, so later updates
#                             keep it (default: cuda with an NVIDIA GPU, else cpu)
#   VOCATRON_TORCH=auto       forget a remembered choice and decide by the GPU again
#   VOCATRON_MIRROR=<folder or URL>   fetch every file from there by its file name instead of its
#                                     pinned address (the checksums still apply)
#   VOCATRON_BIN_DIR=<folder> where the command goes (default ~/.local/bin)
#   VOCATRON_MIN_FREE_MB=<n>  the free disk space to demand (default 6000, 14000 with cuda)
set -eu

VERSION="@VERSION@"
ARCHIVE_SHA256="@ARCHIVE_SHA256@"
REPOSITORY="https://github.com/laberning/vocatron"
ARCHIVE_URL="$REPOSITORY/releases/download/v$VERSION/vocatron-$VERSION.tar.gz"
INSTALL_COMMAND="curl -fsSL $REPOSITORY/releases/latest/download/install.sh | sh"

# ---- Pinned downloads (tests/fast/tools/test_release_archive.py checks these against the project).
UV_VERSION="0.13.7"
UV_URL="https://github.com/astral-sh/uv/releases/download/$UV_VERSION/uv-x86_64-unknown-linux-gnu.tar.gz"
UV_SHA256="c5221ff41b7892bfc223543883600125f6a47fe845093e0f5bdff4f359196d83"
# BtbN's GPL build of ffmpeg 8.1, a month-end build (the daily ones are deleted after a while).
FFMPEG_VERSION="8.1.3-20261130"
FFMPEG_URL="https://github.com/BtbN/FFmpeg-Builds/releases/download/autobuild-2026-11-30-12-45/ffmpeg-n8.1.3-1018-g945159fc5b-linux64-gpl-8.1.tar.xz"
FFMPEG_SHA256="3bd3f0fbc19de29dc1ab395ca8539cd4f202d6a95be6a7ff7a8e2ddb966f92da"
# fdkaac and its library: Debian packages from the permanent archive, unpacked, not installed.
FDKAAC_VERSION="1.0.6-0.1"
FDKAAC_URL="https://snapshot.debian.org/file/2564c437a92a36740b3156baf5d03938a1fb6f81/fdkaac_1.0.6-0.1_amd64.deb"
FDKAAC_SHA256="d1b77853ee2a12ef547a7e712c5f4a91260f8563a57603c61ad4e27b2ab87796"
LIBFDK_URL="https://snapshot.debian.org/file/3dff260f4e9d59bc365a137c0d76becaa6ff7cd6/libfdk-aac2_2.0.2-1_amd64.deb"
LIBFDK_SHA256="65312f10cc6cb28bb1a2ee02153181500769b5ceef54f1fe74390bc47cabd297"
MIN_GLIBC_MINOR=34  # fdkaac of Debian needs glibc 2.34 (Ubuntu 22.04, Debian 12)

absolute_or() { # absolute_or VALUE DEFAULT: VALUE if it is an absolute path, else DEFAULT
  case "$1" in
    /*) printf '%s' "$1" ;;
    *) printf '%s' "$2" ;;
  esac
}

# A relative XDG folder is ignored, as the XDG base directory rules say.
DATA_HOME=$(absolute_or "${XDG_DATA_HOME:-}" "${HOME:-}/.local/share")
HOME_DIR="$DATA_HOME/vocatron"
BIN_DIR="${VOCATRON_BIN_DIR:-${HOME:-}/.local/bin}"
COMMAND="$BIN_DIR/vocatron"
STATE_DIR="$(absolute_or "${XDG_STATE_HOME:-}" "${HOME:-}/.local/state")/vocatron"
MIRROR="${VOCATRON_MIRROR:-}"
START_MARK="vocatron-install-start-script"  # in the first lines of the command we write
HOME_MARK=".vocatron-home"                  # in HOME_DIR: this folder is ours to delete
TORCH_FILE="torch-choice"                   # in HOME_DIR: the PyTorch build the user forced
INSTALLED_MARK=".installed"                 # in a version folder: complete (ADR-0064)

WORK=""            # scratch folder inside HOME_DIR, removed at the end
BUILD_DIR=""       # the version folder this run is building, removed if the run does not finish
FRESH=""           # set when this run made HOME_DIR
SWITCHED=""        # set once the command points at the new version
NEW_COMMAND=""     # the start script being written, removed if the run does not finish

say() { printf '%s\n' "$*"; }
warn() { printf 'vocatron install: %s\n' "$*" >&2; }
die() {
  warn "$*"
  exit 1
}

cleanup() {
  code=$?
  trap - EXIT
  [ -z "$WORK" ] || rm -rf "$WORK"
  [ -z "$NEW_COMMAND" ] || rm -f "$NEW_COMMAND"
  if [ "$code" -ne 0 ] && [ -z "$SWITCHED" ]; then
    [ -z "$BUILD_DIR" ] || rm -rf "$BUILD_DIR"
    # A first install that failed leaves nothing behind; an update leaves the old version as it was.
    [ -z "$FRESH" ] || rm -rf "$HOME_DIR"
    if [ "$code" -ge 130 ]; then what=interrupted; else what=failed; fi
    if is_ours "$COMMAND"; then
      warn "$what; nothing was changed, the installed version is still in use"
    else
      warn "$what; nothing was changed"
    fi
  fi
  exit "$code"
}

# ---------------------------------------------------------------- small helpers

sq() { # quote one value for a shell script
  printf "'%s'" "$(printf '%s' "$1" | sed "s/'/'\\\\''/g")"
}

have() { command -v "$1" >/dev/null 2>&1; }

is_ours() { # is $1 a start script written by this installer
  [ -f "$1" ] && [ ! -L "$1" ] && head -n 3 "$1" 2>/dev/null | grep -q "$START_MARK"
}

free_mb() { # free disk space in MB at the nearest existing parent of $1
  dir="$1"
  while [ ! -d "$dir" ]; do dir=$(dirname "$dir"); done
  df -Pk "$dir" | awk 'NR == 2 { print int($4 / 1024) }'
}

# ---------------------------------------------------------------- checks

check_system() {
  [ -n "${HOME:-}" ] || die "HOME is not set."
  [ "$(uname -s)" = Linux ] || die "this installer is for Linux and WSL2; on other systems, see the installation guide ($REPOSITORY)."
  case "$(uname -m)" in
    x86_64 | amd64) ;;
    *) die "this installer is for x86-64 machines; this one is $(uname -m). See the installation guide ($REPOSITORY)." ;;
  esac
  glibc=$(getconf GNU_LIBC_VERSION 2>/dev/null || true)
  case "$glibc" in
    "glibc 2."*)
      minor=${glibc#glibc 2.}
      minor=${minor%%.*}
      [ "$minor" -ge "$MIN_GLIBC_MINOR" ] ||
        die "this system has glibc 2.$minor; glibc 2.$MIN_GLIBC_MINOR or newer is needed (Ubuntu 22.04, Debian 12 or newer)."
      ;;
    *) die "this system does not use glibc (Alpine, for example); Vocatron needs a glibc system such as Ubuntu 22.04, Debian 12 or newer." ;;
  esac
  missing=""
  for tool in curl tar xz gzip sha256sum df awk sed head tail cut tr wc mktemp stat; do
    have "$tool" || missing="$missing $tool"
  done
  [ -z "$missing" ] || die "these programs are missing:$missing. Install them with your package manager, for example: sudo apt install curl xz-utils"
}

choose_torch() {
  TORCH_FORCED=""  # what to remember once the install has worked: cuda, cpu or "auto" (forget)
  case "${VOCATRON_TORCH:-}" in
    cuda | cpu)
      TORCH=$VOCATRON_TORCH
      TORCH_FORCED=$TORCH
      return 0
      ;;
    auto) TORCH_FORCED=auto ;;
    "")
      stored=$(cat "$HOME_DIR/$TORCH_FILE" 2>/dev/null || true)
      case "$stored" in
        cuda | cpu)
          TORCH=$stored
          return 0
          ;;
      esac
      ;;
    *) die "VOCATRON_TORCH must be cuda, cpu or auto, not '$VOCATRON_TORCH'." ;;
  esac
  if have nvidia-smi && nvidia-smi -L >/dev/null 2>&1; then TORCH=cuda; else TORCH=cpu; fi
}

remember_torch() { # keep a forced choice for later updates; auto forgets it
  case "$TORCH_FORCED" in
    cuda | cpu) printf '%s\n' "$TORCH_FORCED" >"$HOME_DIR/$TORCH_FILE" ;;
    auto) rm -f "$HOME_DIR/$TORCH_FILE" ;;
  esac
}

check_disk() {
  if [ "$TORCH" = cuda ]; then need=14000; else need=6000; fi
  need=${VOCATRON_MIN_FREE_MB:-$need}
  free=$(free_mb "$HOME_DIR")
  [ "$free" -ge "$need" ] ||
    die "not enough disk space in $DATA_HOME: $free MB free, about $need MB needed for the $TORCH build of PyTorch and the programs (the AI models come later, about 1.6 GB for one language)."
}

check_home_free() { # never take over a folder that is not ours: removal deletes it whole
  if [ -d "$HOME_DIR" ] && [ ! -f "$HOME_DIR/$HOME_MARK" ] && [ -n "$(ls -A "$HOME_DIR")" ]; then
    die "$HOME_DIR exists and was not made by this installer. Move it away (or set XDG_DATA_HOME to another folder) and run this again."
  fi
}

check_command_free() { # never replace a command that is not ours
  if [ -e "$COMMAND" ] || [ -L "$COMMAND" ]; then
    is_ours "$COMMAND" ||
      die "$COMMAND exists and was not made by this installer (a link made by 'make install' in a clone, perhaps). Remove it ('make uninstall' in the clone, or delete the file) and run this again."
  fi
}

# ---------------------------------------------------------------- downloads

fetch() { # fetch NAME URL SHA256 -> $WORK/NAME, checked
  name=$1 url=$2 sha=$3
  src=$url
  if [ -n "$MIRROR" ]; then
    case "$MIRROR" in
      *://*) src="$MIRROR/${url##*/}" ;;
      *) src="file://$MIRROR/${url##*/}" ;;
    esac
  fi
  say "Downloading $name"
  if [ -t 2 ]; then progress="-#"; else progress="-sS"; fi
  curl -fL --retry 2 --connect-timeout 20 "$progress" -o "$WORK/$name" "$src" ||
    die "cannot download $name from $src. Check your internet connection and proxy; nothing was changed."
  got=$(sha256sum "$WORK/$name" | cut -d' ' -f1)
  if [ "$got" != "$sha" ]; then
    rm -f "$WORK/$name"
    die "$name does not have the expected SHA-256 (wanted $sha, got $got). It was not used; nothing was changed."
  fi
}

deb_extract() { # deb_extract FILE FOLDER: unpack the data of a .deb (an ar archive), no ar needed
  file=$1 folder=$2
  total=$(wc -c <"$file")
  off=8 # after "!<arch>\n"
  while [ "$off" -lt "$total" ]; do
    header=$(tail -c +"$((off + 1))" "$file" | head -c 60)
    name=$(printf '%s' "$header" | cut -c1-16 | tr -d ' ')
    size=$(printf '%s' "$header" | cut -c49-58 | tr -d ' ')
    off=$((off + 60))
    case "$name" in
      data.tar*)
        tail -c +"$((off + 1))" "$file" | head -c "$size" >"$folder.data"
        mkdir -p "$folder"
        tar -xf "$folder.data" -C "$folder"
        rm -f "$folder.data"
        return 0
        ;;
    esac
    off=$((off + size + size % 2))
  done
  die "$file holds no data archive."
}

install_uv() {
  UV_DIR="$HOME_DIR/tools/uv-$UV_VERSION"
  [ -x "$UV_DIR/uv" ] && return 0
  fetch "uv $UV_VERSION" "$UV_URL" "$UV_SHA256"
  mkdir -p "$WORK/uv" "$WORK/uv-ready"
  tar -xzf "$WORK/uv $UV_VERSION" -C "$WORK/uv"
  cp "$WORK/uv/uv-x86_64-unknown-linux-gnu/uv" "$WORK/uv-ready/uv"
  rm -rf "$UV_DIR"
  mv "$WORK/uv-ready" "$UV_DIR"
}

install_ffmpeg() {
  FFMPEG_DIR="$HOME_DIR/tools/ffmpeg-$FFMPEG_VERSION"
  [ -x "$FFMPEG_DIR/bin/ffmpeg" ] && return 0
  fetch "ffmpeg $FFMPEG_VERSION" "$FFMPEG_URL" "$FFMPEG_SHA256"
  mkdir -p "$WORK/ffmpeg"
  tar -xJf "$WORK/ffmpeg $FFMPEG_VERSION" -C "$WORK/ffmpeg" --strip-components=1
  rm -rf "$FFMPEG_DIR"
  mv "$WORK/ffmpeg" "$FFMPEG_DIR"
}

install_fdkaac() {
  FDKAAC_DIR="$HOME_DIR/tools/fdkaac-$FDKAAC_VERSION"
  [ -x "$FDKAAC_DIR/bin/fdkaac" ] && return 0
  fetch "fdkaac $FDKAAC_VERSION" "$FDKAAC_URL" "$FDKAAC_SHA256"
  fetch "libfdk-aac 2.0.2-1" "$LIBFDK_URL" "$LIBFDK_SHA256"
  deb_extract "$WORK/fdkaac $FDKAAC_VERSION" "$WORK/deb-fdkaac"
  deb_extract "$WORK/libfdk-aac 2.0.2-1" "$WORK/deb-lib"
  new="$WORK/fdkaac-ready"
  mkdir -p "$new/bin" "$new/libexec" "$new/lib" "$new/share/doc"
  cp "$WORK/deb-fdkaac/usr/bin/fdkaac" "$new/libexec/fdkaac"
  cp -P "$WORK/deb-lib"/usr/lib/*/libfdk-aac.so* "$new/lib/"
  cp -r "$WORK/deb-fdkaac/usr/share/doc/fdkaac" "$WORK/deb-lib/usr/share/doc/libfdk-aac2" "$new/share/doc/"
  # The library is found next to the program, for this program only (never for the whole process).
  cat >"$new/bin/fdkaac" <<'WRAPPER'
#!/bin/sh
here=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
LD_LIBRARY_PATH="$here/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}" exec "$here/libexec/fdkaac" "$@"
WRAPPER
  chmod +x "$new/bin/fdkaac" "$new/libexec/fdkaac"
  rm -rf "$FDKAAC_DIR"
  mv "$new" "$FDKAAC_DIR"
}

# ---------------------------------------------------------------- build and switch

build_version() {
  VDIR="$HOME_DIR/versions/$VERSION-$TORCH"
  if [ -f "$VDIR/$INSTALLED_MARK" ] && tools_path_run "$VDIR/.venv/bin/vocatron" --version >/dev/null 2>&1; then
    say "Vocatron $VERSION ($TORCH) is already installed."
    return 0
  fi
  fetch "Vocatron $VERSION" "$ARCHIVE_URL" "$ARCHIVE_SHA256"
  rm -rf "$VDIR"
  BUILD_DIR=$VDIR
  mkdir -p "$VDIR"
  tar -xzf "$WORK/Vocatron $VERSION" -C "$VDIR" --strip-components=1
  ln -s "$HOME_DIR/cache" "$VDIR/.cache" # the models and timings every version shares
  say "Installing Python and the packages (PyTorch $TORCH); this takes a few minutes"
  (
    cd "$VDIR"
    export UV_CACHE_DIR="$HOME_DIR/cache/uv" UV_PYTHON_INSTALL_DIR="$HOME_DIR/cache/python"
    export XDG_CACHE_HOME="$HOME_DIR/cache/xdg" TMPDIR="$HOME_DIR/cache/tmp"
    export UV_PYTHON_PREFERENCE=only-managed
    # Unchanged packages are reused from uv's cache by hard links (no extra disk space), which
    # needs the cache and the environment on one file system; otherwise they are copied
    # (-L: a cache folder that is a link counts where it points).
    mkdir -p "$UV_CACHE_DIR"
    if [ "$(stat -L -c %d "$UV_CACHE_DIR")" = "$(stat -L -c %d "$VDIR")" ]; then
      export UV_LINK_MODE=hardlink
    else
      export UV_LINK_MODE=copy
      say "The cache and the environment are on different file systems: copying the packages."
    fi
    # (set -e does not act in a subshell that is part of an || list, hence the explicit exit)
    "$UV_DIR/uv" sync --locked --no-dev --extra "$TORCH" --extra provider || exit 1
    # Drop what no environment needs; the wheels stay, so an update reuses unchanged packages.
    "$UV_DIR/uv" cache prune >/dev/null 2>&1 || true
  ) || die "the packages could not be installed (see above); nothing was changed."
  answer=$(tools_path_run "$VDIR/.venv/bin/vocatron" --version 2>&1) ||
    die "the new version does not start ($answer); nothing was changed."
  [ "$answer" = "$VERSION" ] || die "the new version says '$answer', not $VERSION; nothing was changed."
  tools_path_run "$FFMPEG_DIR/bin/ffmpeg" -version >/dev/null 2>&1 ||
    die "the downloaded ffmpeg does not run on this system; nothing was changed."
  # fdkaac ends its help with a failure code, so what it prints decides.
  case "$(tools_path_run "$FDKAAC_DIR/bin/fdkaac" --help 2>&1 || true)" in
    fdkaac*) ;;
    *) warn "the downloaded fdkaac does not run on this system; set audio.encoder to ffmpeg-aac in your configuration." ;;
  esac
  printf 'version=%s\ntorch=%s\n' "$VERSION" "$TORCH" >"$VDIR/$INSTALLED_MARK" # last: complete
  # BUILD_DIR stays set: if the switch below fails, the trap removes this version again.
}

tools_path_run() { # run a command with the downloaded programs first on the PATH
  PATH="$FFMPEG_DIR/bin:$FDKAAC_DIR/bin:$PATH" "$@"
}

write_command() {
  mkdir -p "$BIN_DIR"
  check_command_free
  tmp="$COMMAND.new.$$"
  NEW_COMMAND=$tmp
  {
    printf '#!/bin/sh\n'
    printf '# %s: written by the Vocatron installer; update or remove it with the installer.\n' "$START_MARK"
    printf 'PATH=%s:%s:"$PATH"\nexport PATH\n' "$(sq "$FFMPEG_DIR/bin")" "$(sq "$FDKAAC_DIR/bin")"
    printf 'exec %s "$@"\n' "$(sq "$VDIR/.venv/bin/vocatron")"
  } >"$tmp"
  chmod +x "$tmp"
  mv -f "$tmp" "$COMMAND"
  NEW_COMMAND=""
  SWITCHED=1
}

remove_old() {
  for dir in "$HOME_DIR"/versions/*; do
    [ -e "$dir" ] || continue
    [ "$dir" = "$VDIR" ] || { rm -rf "$dir" && say "Removed the old version ${dir##*/}"; }
  done
  for dir in "$HOME_DIR"/tools/*; do
    [ -e "$dir" ] || continue
    [ "$dir" = "$UV_DIR" ] || [ "$dir" = "$FFMPEG_DIR" ] || [ "$dir" = "$FDKAAC_DIR" ] || rm -rf "$dir"
  done
}

path_hint() {
  case ":$PATH:" in
    *":$BIN_DIR:"*) ;;
    *)
      say ""
      say "$BIN_DIR is not on your PATH. Add this line to ~/.profile and open a new terminal:"
      say "  export PATH=\"$BIN_DIR:\$PATH\""
      ;;
  esac
}

# ---------------------------------------------------------------- the two commands

install() {
  check_system
  [ "$VERSION" != "@VERSION@" ] || die "this is the template; use the install.sh of a release."
  case "$BIN_DIR" in
    /*) ;;
    *) die "VOCATRON_BIN_DIR must be an absolute path, not '$BIN_DIR'." ;;
  esac
  choose_torch
  check_command_free
  check_home_free
  [ -d "$HOME_DIR" ] || FRESH=1
  check_disk
  mkdir -p "$HOME_DIR/tools" "$HOME_DIR/versions" "$HOME_DIR/cache/tmp"
  : >"$HOME_DIR/$HOME_MARK"
  WORK=$(mktemp -d "$HOME_DIR/cache/tmp/install.XXXXXX")
  say "Installing Vocatron $VERSION into $HOME_DIR"
  install_uv
  install_ffmpeg
  install_fdkaac
  build_version
  write_command
  remember_torch
  remove_old
  say ""
  say "Vocatron $VERSION is installed: $COMMAND"
  path_hint
  say ""
  say "vocatron doctor says:"
  (cd "$HOME" && "$COMMAND" doctor) || true
  say ""
  say "Update: run the install command again. Remove: $INSTALL_COMMAND -s -- --uninstall"
}

uninstall() {
  [ -n "${HOME:-}" ] || die "HOME is not set."
  removed=""
  if is_ours "$COMMAND"; then
    rm -f "$COMMAND"
    say "Removed $COMMAND"
    removed=1
  elif [ -e "$COMMAND" ] || [ -L "$COMMAND" ]; then
    say "Left $COMMAND alone: it was not made by this installer."
  fi
  if [ -d "$HOME_DIR" ]; then
    [ -f "$HOME_DIR/$HOME_MARK" ] ||
      die "$HOME_DIR was not made by this installer; not removing it."
    size=$(du -sk "$HOME_DIR" | cut -f1)
    rm -rf "$HOME_DIR"
    say "Removed $HOME_DIR ($((size / 1024)) MB: the program, the programs it downloaded, the AI models and the timings)"
    removed=1
  fi
  [ -n "$removed" ] || say "Nothing to remove."
  say "Kept: your songs, the karaoke folders next to them, your vocatron.yaml files and the state folder $STATE_DIR."
}

# Nothing above runs before this last command is read, so with `curl ... | sh` the whole script
# has been read from standard input by the time any program could try to read it too.
case "${1:-}" in
  "")
    trap cleanup EXIT
    trap 'exit 130' INT
    trap 'exit 143' TERM HUP
    install
    ;;
  --uninstall) uninstall ;;
  -h | --help)
    say "Installs Vocatron $VERSION for this user, or updates it; --uninstall removes it."
    say "See the comments at the top of this file for the options."
    ;;
  *) die "unknown option '$1' (try --help)" ;;
esac
