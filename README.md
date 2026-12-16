# <img src="docs/assets/logo/wordmark.svg" width="420" alt="Vocatron">

[![ci](https://github.com/laberning/vocatron/actions/workflows/ci.yml/badge.svg)](https://github.com/laberning/vocatron/actions/workflows/ci.yml)

**Turn your CD collection, your digitized vinyl or your band's own recordings into your private karaoke collection.**

Vocatron turns a song and its lyrics into a karaoke track, locally, with as little manual work as possible.

<img src="docs/assets/readme.gif" width="480" alt="Karaoke made by Vocatron: a duet with the words lighting up in time">

*"My Favorite Regret" by Josh Woodward feat. Katie Pederson ([CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)), made with the default look `four-line-stack`.*

Give Vocatron a folder of songs. It finds the lyrics, separates the vocals, times every word to the
singing and renders a karaoke video. Then it checks its own result and tells you which songs may
need some manual tuning.

> [!warning]
> Use Vocatron only with recordings you have obtained lawfully, and only for your private,
> non-commercial use unless the rights holders allow more. Songs, recordings and lyrics are
> protected by copyright: a karaoke track made from them may not be shared, published, performed in
> public or used commercially without the permission of the rights holders. You are responsible for
> complying with the copyright law that applies to you. Vocatron is provided "as is", without
> warranty of any kind (see [LICENSE](LICENSE)).

## Features

- **Runs on your machine:** no account, no upload; online only for setup, models and lyrics lookup.
- **Finds the lyrics:** a `.txt` or `.lrc` next to the song, or a lookup when there is none.
- **Separates the vocals** with AI models.
- **Times every word and syllable** to the singing, so the highlight follows the voice.
- **Ten looks:** seven classic, three modern, and your own by name.
- **MP4 video**, and CD+G (MP3+G) for karaoke players when you turn it on.
- **A verdict per song:** `ok`, `review` or `failed`, with the reason.
- **Fix the lyrics, run again:** only what changed is made again.
- **A song provider for [Karaoke Eternal](https://www.karaoke-eternal.com/):** singers search your
  music folder at the party and pick any song; it is made on request and lands in the queue.
- **German and English** songs; MIT licensed.

## Quick start

Vocatron is not on PyPI. On Linux and WSL2 (x86-64) one command installs the latest release for
your user, without root, with everything it needs: Python, the locked PyTorch (the CUDA build with
an NVIDIA GPU, the CPU build without), ffmpeg 8 and `fdkaac`. It needs only `curl` and `xz`
(`sudo apt install curl xz-utils`), about 6 GB of disk space on a CPU machine and 14 GB with an
NVIDIA GPU.

```sh
curl -fsSL https://github.com/laberning/vocatron/releases/latest/download/install.sh | sh
vocatron doctor              # is this machine ready? (the install ends with it)
vocatron make ~/Music/party  # every song in the folder becomes a karaoke video
```

Run the same command again to update (models and timings are kept); remove Vocatron with
`curl -fsSL https://github.com/laberning/vocatron/releases/latest/download/install.sh | sh -s -- --uninstall`.
The [install guide](docs/user/install.md) has the details.

To work on Vocatron, or on Windows 11 (PowerShell, `uv`, no `make`: see the
[install guide](docs/user/install.md#windows)), use a clone. Requirements:

- Linux (WSL2 works), `git`, `make`, `curl`; macOS is not tested
- ffmpeg 8 or newer with libass and libx264, and `fdkaac`
- An NVIDIA GPU is recommended (others run on the CPU, much slower)

Hardware, disk space and the tools are described in the [install guide](docs/user/install.md).

```sh
git clone https://github.com/laberning/vocatron.git
cd vocatron
make setup                   # environment, PyTorch and checks; nothing outside the folder
make install                 # puts the vocatron command on your PATH (~/.local/bin)
vocatron doctor
```

The models download themselves the first time a song needs them (about 1.6 GB for the models of
an English song); `vocatron models download` does it up front, `--language de` for German.

## Ten looks

Seven classic looks and three modern ones, all shown here at the same moment of the same duet
(see [Looks](docs/user/looks.md) for six moments of each, with the break screen and the end
screen):

![All ten looks at a line sung together](docs/assets/profiles/overview.png)

*"My Favorite Regret" by Josh Woodward feat. Katie Pederson ([CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)).*

## How it works

```mermaid
---
config:
  look: handDrawn
---
flowchart LR
    subgraph R1 [" "]
        A[Song and lyrics] --> B[Find the lyrics]
        B --> C[Separate the vocals]
        C --> D[Time every word]
    end
    subgraph R2 [" "]
        E[Lay out the lines] --> F[Render]
        F --> G[MP4 and CD+G]
        G --> H[Verdict per song]
    end
    D --> E
```

## Your first track

The freely licensed duet "My Favorite Regret" by Josh Woodward feat. Katie Pederson
([CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)) comes with its lyrics:

```sh
make demo-songs                                                       # downloads the audio, checks its SHA-256
cp "tests/data/demo/Josh Woodward - My Favorite Regret.txt" .corpus/demo/
vocatron make ".corpus/demo/Josh Woodward - My Favorite Regret.mp3"
```

The video `Josh Woodward - My Favorite Regret.mp4` is in `.corpus/demo/karaoke/`. As an example,
this 4:27 song took about three minutes on a laptop with an 8 GiB NVIDIA GPU, models already
downloaded; on the CPU it takes much longer (the separation alone is about 20 times slower). For
your own songs, put `Song.txt` or `Song.lrc` next to each if you have the lyrics.

A German song works the same way: the freely licensed Systemabsturz "Verdächtig" (CC0) comes with
`tests/data/demo/Systemabsturz - Verdächtig.txt`; fetch its models with
`vocatron models download --language de`.

## Documentation

| Page | What is in it |
|---|---|
| [Installation](docs/user/install.md) | Requirements, setup, models, first track, troubleshooting |
| [Everyday use](docs/user/everyday.md) | The workflow from folder to summary |
| [Looks](docs/user/looks.md) | The ten looks, with pictures |
| [The song provider](docs/user/provider.md) | Serve your music folder to Karaoke Eternal, songs made on request |
| [FAQ and known limits](docs/user/faq.md) | Questions and what Vocatron does not do |
| [Architecture](docs/dev/architecture.md), [decisions](docs/adr/README.md) | How it is built |

Contributions are welcome, see [`CONTRIBUTING.md`](CONTRIBUTING.md); `make help` lists every target
and `make check` runs the checks.

## Licence

MIT, see [`LICENSE`](LICENSE). Third-party software, models, fonts and the demo songs are listed in
[`THIRD_PARTY.md`](THIRD_PARTY.md); the models keep their own licences.
