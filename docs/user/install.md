# Installation

Vocatron is installed by one command on Linux and WSL2 (x86-64), or set up from a clone of the
repository on Linux, WSL2 and natively on Windows 11 (see [Windows](#windows) and
[FAQ and known limits](faq.md)). It is not on PyPI.

## Install a release (Linux and WSL2)

One command installs the latest release for your user, without root and without git, make, Python
or ffmpeg on your machine:

```sh
curl -fsSL https://github.com/laberning/vocatron/releases/latest/download/install.sh | sh
```

It needs `curl`, `tar`, `xz` and the usual base tools (on Debian and Ubuntu:
`sudo apt install curl xz-utils`), an x86-64 machine with glibc 2.34 or newer (Ubuntu 22.04 or
Debian 12 and newer; Ubuntu 20.04 is too old), and free disk space: about 6 GB with the CPU build
of PyTorch and 14 GB with the CUDA build, before the models (see [Disk space](#disk-space)). The
script stops with a clear message, and changes nothing, when the system or the space does not fit
or the network is not there.

What it does:

1. Checks the system and the free space.
2. Downloads the release, [uv](https://docs.astral.sh/uv/), ffmpeg 8.1 (a GPL build, from
   BtbN) and `fdkaac` with its library (Debian packages from the permanent Debian archive). Every
   file has a fixed address and a SHA-256 written into the script; a file that differs is never
   used.
3. Builds the environment of the release with `uv sync --locked`: exactly the packages of the
   release's `uv.lock`, without the development tools, and the song provider. PyTorch is the CUDA
   build when `nvidia-smi` finds an NVIDIA GPU and the CPU build otherwise. Force one with
   `VOCATRON_TORCH=cuda` or `VOCATRON_TORCH=cpu` in front of `sh`:

   ```sh
   curl -fsSL https://github.com/laberning/vocatron/releases/latest/download/install.sh | VOCATRON_TORCH=cpu sh
   ```

   A forced choice is remembered (in `~/.local/share/vocatron/torch-choice`), so later updates
   keep it, also when you run the plain command. `VOCATRON_TORCH=auto` forgets it and chooses by
   the GPU again. `vocatron doctor` names the command with `VOCATRON_TORCH=cuda` when it finds a
   CPU build on a machine that should have the CUDA one.

4. Tries the new version (`vocatron --version`), and only then puts the `vocatron` command in
   `~/.local/bin`. Until then the version that is installed already stays in use, so a failed or
   interrupted update leaves it working.
5. Shows the result of `vocatron doctor`. Right after the install it reports the AI models as
   missing; the first song downloads them, or `vocatron models download` does it up front (see
   [Get the models](#get-the-models)).

If `~/.local/bin` is not on your `PATH`, the script says so and shows the line to add to
`~/.profile`; open a new terminal afterwards. It never edits your shell files and never replaces
a `vocatron` command it did not write (a link made by `make install` in a clone, for example):
it says so and stops; remove that link first.

| Where | What |
|---|---|
| `~/.local/bin/vocatron` | The command: a small start script that puts the downloaded ffmpeg and `fdkaac` first on the `PATH` of Vocatron only, not of your shell. |
| `~/.local/share/vocatron/versions/` | The installed version with its Python environment. |
| `~/.local/share/vocatron/tools/` | uv, ffmpeg and `fdkaac` with its library. |
| `~/.local/share/vocatron/cache/` | The AI models and the timings, shared by every version, Python and the cache of the downloaded packages. |

`XDG_DATA_HOME` moves the second place; the installer never takes over a folder there that it
did not make. Your songs and the finished tracks (the `karaoke/` folders
next to the songs), your `vocatron.yaml` files and the state folder of the song provider and the
library (`~/.local/state/vocatron`) lie elsewhere and are never touched by the installer.

**Update:** run the same command again. It installs the newest release next to the old one, tries
it, switches over and removes the old version. Models and timings are kept; the Python packages
are kept in a cache of the installer and linked into the new environment, so an update downloads
only the packages that changed and needs no extra disk space for the unchanged ones (on a file
system where links are not possible it copies them and says so). The packages that an update
replaced stay in the cache (`~/.local/share/vocatron/cache/uv`) until you remove Vocatron; to free
that space, delete the folder, and the next update downloads every package again. When you are
already on the newest release it says so and does nothing.

**Remove:**

```sh
curl -fsSL https://github.com/laberning/vocatron/releases/latest/download/install.sh | sh -s -- --uninstall
```

It removes the command and `~/.local/share/vocatron` (with the downloaded models, which it counts
in its message) and lists what it keeps. If you want to keep the models, move
`~/.local/share/vocatron/cache/models` away first.

The GitHub releases carry this script next to the source archive; the script of a release installs
exactly that release. The rest of this page describes the setup from a clone.

## Requirements

What you need for the setup from a clone (the install script above needs none of the software):
first the machine, then the disk space, then the tools.

### Hardware

| Part | What Vocatron needs |
|---|---|
| GPU | An NVIDIA GPU with CUDA, 6 GiB of memory at least (8 GiB recommended), and its driver. Only NVIDIA GPUs are used: with an AMD, Intel or Apple GPU Vocatron runs on the CPU. |
| CPU only | Works with the CPU build of PyTorch; the separation then runs about 20 times slower (see [Separating the vocals](separation.md)). |
| Internet | For the first setup, the first use of each model and the lyrics lookup. |

### Disk space

| What | Size |
|---|---|
| PyTorch (in `.venv/`) | about 6 GB with the CUDA build, about 1.3 GB with the CPU build |
| The install script (above) | about 6 GB (CPU) or 14 GB (CUDA) free while it works: the environment, ffmpeg and the downloaded packages, which the cache keeps for the next update (linked, not copied) |
| The models of one language (separation, lead and backing vocals, alignment) | about 1.6 GB |
| All ten models together | about 6.2 GB |
| The work folders of your songs | grows with the songs you make |

The model sizes are the sizes of the downloaded model files, not of a song, counted like
`vocatron models` counts them (1 GB = 1024 MB). The list is in [Models](models.md).

### Software

Example: Ubuntu 26.04 LTS. Other systems need the same tools from their own package manager.

| What | Why | How to get it |
|---|---|---|
| `git`, `make`, `curl` | `make setup` uses `curl` to fetch uv | `sudo apt install git make curl` |
| **ffmpeg 8 or newer** with libass and libx264 | video rendering | `sudo apt install ffmpeg` |
| **fdkaac** (Fraunhofer FDK AAC encoder) | audio of the karaoke video | `sudo apt install fdkaac` |
| ffmpeg with **libmp3lame** | [CD+G](cdg.md) only; the Ubuntu package has it | checked by `vocatron doctor` when `outputs` contains `cdg` |

If your ffmpeg is older than version 8, install a newer build (for example a static build from the
download page of ffmpeg.org), put it first on your `PATH` and check it with `ffmpeg -version` and
`vocatron doctor`.

`make setup` and `vocatron doctor` check ffmpeg (version and libraries) and `fdkaac` and say what
is missing. Without `fdkaac`, set `audio.encoder: ffmpeg-aac` in the [configuration](config.md) to
use ffmpeg's own AAC encoder; there is no automatic fallback, so that the same song always gives
the same file.

## Install from a clone

Set up the environment inside the clone.

1. Clone and enter the folder:

   ```sh
   git clone https://github.com/laberning/vocatron.git
   cd vocatron
   ```

2. Set up:

   ```sh
   make setup
   ```

`make setup` downloads a pinned [uv](https://docs.astral.sh/uv/) into `.tools/`, creates the
environment in `.venv/` with Python 3.14, installs PyTorch and checks ffmpeg. PyTorch comes from
the CUDA index on Linux with an NVIDIA GPU and from the CPU index otherwise; force the CPU build
with `make setup TORCH_EXTRA=cpu`. Run it again at any time; it only does what is missing.
The environment also holds the libraries of the web server that lets Vocatron serve as a
[song provider](provider.md) for a karaoke party server; nothing more is needed for it.

## Windows

Vocatron runs in PowerShell on Windows 11 (x86-64), without WSL and without `make`: the commands
of [uv](https://docs.astral.sh/uv/) do what `make setup` does. What needs no change on Windows:
paths with a drive letter, spaces, umlauts and an apostrophe, the CUDA and the CPU build of
PyTorch, `vocatron serve`.

1. Install Git, [uv](https://docs.astral.sh/uv/getting-started/installation/) (the version named
   under `[tool.uv] required-version` in `pyproject.toml`) and a full build of ffmpeg 8 or newer
   (libass, libx264, and libmp3lame for [CD+G](cdg.md)); unpack ffmpeg and put its `bin` folder
   on your `PATH`. Check it with `ffmpeg -version`.
2. Clone, enter the folder and set up. With an NVIDIA GPU and its driver:

   ```powershell
   git clone https://github.com/laberning/vocatron.git
   cd vocatron
   uv sync --locked --extra cuda
   ```

   Without a GPU, use `--extra cpu` instead (the two cannot be combined; switching needs the
   other command again). Python 3.14 is installed by `uv` into its own folder.
3. Run Vocatron through `uv`, from the clone folder:

   ```powershell
   uv run vocatron doctor
   uv run vocatron models download
   uv run vocatron make "D:/Music/Song.mp3"
   ```

   Or activate the environment once per terminal with `.venv\Scripts\Activate.ps1` and leave out
   `uv run`.
4. There is no `fdkaac` package for Windows: set `audio.encoder: ffmpeg-aac` in your
   [configuration](config.md). `vocatron doctor` says so when `fdkaac` is missing.

In the trial, a demo song of 3.5 minutes took about 45 minutes for the separation on the CPU,
more than the default `batch.time_limit_factor` allows: raise it in `vocatron.yaml` (for example
to 40) when you work without a GPU. On an NVIDIA GPU (8 GiB, CUDA build) the same song took
2 minutes for the separation and 4 seconds for the alignment, 3.7 minutes in all, with the memory
cap of 75 % in force and a peak of 2.3 GiB.

A song that is made leaves no process behind when it ends, times out or is stopped with a second
Ctrl-C; the first Ctrl-C finishes the stage that is running, as on Linux. Stop `vocatron serve`
with Ctrl-C as well: Windows has no `SIGTERM`, so a service manager cannot stop it cleanly.
Ctrl-Break also stops the server, but it reaches the programs that make a song too, so the
running stage does not finish; closing the window ends everything at once.

Text is laid out by Vocatron itself with HarfBuzz, the kerning of the font included, so a line has
the same width on Windows as on Linux.

The `make` targets have no Windows commands (`make demo-songs`, `make install` and the others);
the demo songs can be fetched by the links in `tests/data/demo/demo.toml`.

What is tested on Windows: the fast tests run on every push with the CPU build of PyTorch, and a
demo song is made by hand on the CPU and on an NVIDIA GPU when the code that starts programs,
handles paths or renders changes. The slow tests and the benchmark are not run on Windows.

## Put the command on your PATH

From a clone, make `vocatron` work in any folder (the install script above does this itself).

```sh
make install
```

| Detail | Behaviour |
|---|---|
| What it does | Creates one link, `vocatron`, in `~/.local/bin`, pointing to the command in the `.venv/` of the clone. Nothing else is written outside the clone. |
| Another folder | `make install BINDIR=/some/folder` |
| Folder not on your `PATH` | `make install` says so and shows the line to add to `~/.profile`; open a new terminal afterwards. |
| New version or `make setup` again | No new install needed: the link follows the clone. |
| Remove | `make uninstall`, also before you delete or move the clone. |

You can skip this step: every command in this documentation also works as `.venv/bin/vocatron`,
typed from the clone folder or with the full path of the clone.

## Check that it works

Ask Vocatron whether the machine is ready.

```sh
vocatron --version
vocatron doctor
```

`vocatron doctor` checks ffmpeg (with libass and the encoder of your preset), `fdkaac`, PyTorch and
the GPU, the models and the output folder, and says what to fix for each. Right after
`make setup` it reports the models as missing: `make setup` does not download them, the first
song does (see the next section).

## Get the models

Vocatron downloads the models the first time a song needs them, checks that they are the right
files and keeps them in `.cache/models/` of the clone, outside the repository (an installed release keeps them
in `~/.local/share/vocatron/cache/models/`, where every version finds them). The first
`vocatron make` therefore takes longer, and needs internet access unless you pass `--offline`.

To fetch them in advance (an optional step):

```sh
vocatron models download               # the models of an English song, about 1.6 GB
vocatron models download --language de # the models of a German song
```

Run `vocatron doctor` again afterwards. Without `lyrics.language` in your configuration it checks
the models of an English song, the same ones `vocatron models download` fetches; with
`lyrics.language: de` it checks those of a German song. See [Models](models.md) for the list, the
licences and how to move the folder.

## Your first track

Make a karaoke video from the freely licensed duet "My Favorite Regret" by Josh Woodward feat.
Katie Pederson (CC BY 4.0), which comes with its lyrics. The steps below are for a clone. With an
installed release there is no `make`: download the song from the link in
`~/.local/share/vocatron/versions/*/tests/data/demo/demo.toml`, put the lyrics file of that
folder next to it, and run the third step on your copy.

1. Download the audio into `.corpus/demo/` of the clone (checks its SHA-256):

   ```sh
   make demo-songs
   ```

2. Put the lyrics next to the song, so that Vocatron uses them instead of looking them up (they
   are in `tests/data/demo/`):

   ```sh
   cp "tests/data/demo/Josh Woodward - My Favorite Regret.txt" .corpus/demo/
   ```

3. Make the track:

   ```sh
   vocatron make ".corpus/demo/Josh Woodward - My Favorite Regret.mp3"
   ```

Results go to a `karaoke/` folder next to the song, here `.corpus/demo/karaoke/`, ending with the
video `Josh Woodward - My Favorite Regret.mp4`. The song ends as `ok` or `review`, and the summary line
says why.

| Machine | Time for this 4:27 song |
|---|---|
| Laptop with an 8 GiB NVIDIA GPU, models downloaded (an example, first run) | about three minutes |
| CPU only | much longer: the separation alone is about 20 times slower |

A German song works the same way. The freely licensed Systemabsturz "Verdächtig" (CC0) comes
with its lyrics in `tests/data/demo/`; fetch what it needs with
`vocatron models download --language de` and make it like the first track.

Then try your own:

```sh
vocatron make ~/Music/party/Song.mp3
```

Next: [Everyday use](everyday.md), [The karaoke video](video.md), [Commands](commands.md),
[Configuration](config.md), [Files and folders](folders.md), [FAQ and known limits](faq.md).

## If something does not work

Run `vocatron doctor`: it names what is missing and how to fix it. The log of each song
(`log.txt` in its work folder) names the stage that failed.

| Symptom | Fix |
|---|---|
| ffmpeg without libass, or older than version 8 | install ffmpeg 8 or newer with libass and libx264 (see [Requirements](#software)) |
| `fdkaac` missing | install it, or set `audio.encoder: ffmpeg-aac` (always on Windows); an installed release brings its own, so run the install command again |
| The install script says a file does not have the expected SHA-256 | nothing was used or changed; try again later, and report it if it stays (a download changed at its source) |
| The install script says `vocatron` was not made by the installer | a link made by `make install` in a clone sits in `~/.local/bin`: run `make uninstall` in that clone, or delete the link, then run the install command again |
| GPU driver that PyTorch cannot use | the separation falls back to the CPU and says so; fix the driver for speed |
| A model is missing while `--offline` is set | run `vocatron models download`, or drop `--offline` |
