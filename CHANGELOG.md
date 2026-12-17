# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.2.0] - 2026-12-17

### Installation

- One command installs, updates and removes Vocatron on Linux and WSL2 (x86-64): the install
  script `install.sh` of a release, without root and without git, make, Python or ffmpeg. It
  builds the locked environment (the CUDA or the CPU build of PyTorch, `VOCATRON_TORCH` forces
  one), downloads uv, ffmpeg 8.1 and `fdkaac` with every file checked by SHA-256, tries the new
  version before it replaces the command, and keeps models and timings on an update. A failed or
  interrupted update leaves the old version working. `make release-files` makes the script and the
  source archive of a release. `vocatron doctor` and `vocatron serve` name the install command, never
  `make`, in an installed copy.
- A forced PyTorch build (`VOCATRON_TORCH=cuda` or `cpu`) is remembered by later updates, `auto` forgets
  it; updates reuse the packages in uv's cache by hard links.
- Development stays as it was: `make setup` and `make install` in a clone.

### Video and looks

- The page looks (`blue-page`, `full-page`, `tall-page`) and `one-line-preview` show two lines
  sung at once together, on screen and lit up at the same time, also on CD+G: on a page the second
  voice's line stands below the first voice's, and in `one-line-preview` the two lines share the
  slot's two rows at one size. Only lines that have no room (a stretch longer than a page; in
  `one-line-preview` a line that needs two rows) follow one another, and the song log names just
  those; the rest of the song keeps its pairs.
- `lyric-scroll` shows two lines sung at once as one entry of the column, the first voice's line on
  top, at the place of the line being sung: the entry stands still from the earlier start until
  both are sung, each line lights up at its own times, and then the column glides on with both. A
  second-voice line over two first-voice lines is one entry too, up to four rows. Only a stretch
  that does not fit is shown one after the other, and the song log names just it. Songs with one
  voice are unchanged.
- In `four-line-stack`, two long lines sung at once by two voices turn row by row, so a long duet
  passage appears as early as a single line does: the first row of each line stands together in
  one block, the second rows in the next, and no group takes both blocks; a row sung before the
  other voice's line of its pair keeps its lead-in when no block is free. Songs with one voice and
  the other looks are unchanged.

### Windows

- Runs natively on Windows 11 without WSL: children are started and stopped in one place (a process
  group and the whole tree on Windows), files are synced and read the same on both systems, and
  `vocatron doctor` names commands that exist on Windows. The fast tests run on Windows in CI.
  The setup is in the install guide.
- Lyrics are composed to one character per letter (an umlaut written as a letter plus a combining
  mark becomes `ä`), so every system draws them the same; the lyrics file itself is not changed.
- Text is laid out with HarfBuzz on every system: a line has the same width, with the kerning of
  the font, on Windows, Linux and macOS, and the CD+G draws every letter and combining mark where
  HarfBuzz puts it. The MP4 text is drawn with the kerning of the font too (libass with the
  complex shaper), and the layout measures a line the way libass shapes it, one syllable at a
  time. A song that is made again is laid out and rendered again; separation and alignment are
  kept.

## [0.1.0] - 2026-11-22

The first public release: a song and its lyrics become a karaoke video, locally, from one command.
German and English songs are supported.

### Lyrics

- Uses the lyrics file next to the song (`Song.lrc` or `Song.txt`), or looks them up on LRCLIB and
  writes them next to the song; `lyrics.lookup: false` never asks.
- Cleans the lyrics for the timing: section headings, repeat markers and credit lines are removed
  and reported; a symbol the bundled font cannot draw is dropped and the song is marked for review
  with the line and the character.
- Detects the language of the text (German or English), or takes `--language`.
- Reads singer marks (`{1}` to `{5}`, `{all}`, groups such as `{1,3}`) for duets and groups, with
  singer names and colours in the lyrics file; a mark may change the singer inside a line.
- Reads `.lrc` line times as hints and checks them against the singing; a lyrics file that Vocatron
  wrote carries a mark, so it is told apart from your own file.
- Gives every song a lyrics status (`ok` or `review`, with the reasons); `vocatron lyrics show` and
  `vocatron lyrics approve` look at the lyrics and approve them without the heavy stages.

### Vocals

- Separates the lead vocals, the backing vocals and the instrumental with BS-Roformer models and
  writes the karaoke track (the instrumental plus the backing vocals, or without them with
  `--no-backing`) as 24-bit FLAC stems.
- Runs the models in a child process with a timeout, a 75 % GPU memory cap and half precision; on
  the CPU when there is no usable GPU (`--device auto|cuda|cpu`), about 20 times slower.
- Lets you choose the models with `separation.model` and `separation.karaoke_model`, also an
  ensemble of two vocals models.
- Downloads each model the first time a song needs it, resumable and checked against a stored
  SHA-256; `vocatron models` lists them with state, size and licence, `vocatron models download`
  fetches them in advance, and `--offline` never downloads. Without a name or a language it
  fetches the models of an English song (`--language de` for German).

### Timing

- Times every word and every syllable to the lead vocals with an own CTC alignment on wav2vec2
  (`wav2vec2-en` for English, `wav2vec2-de` for German); numbers are spelled out for the model and
  shown as written, syllables come from hyphenation dictionaries.
- Guides the alignment with the `.lrc` line times and the loudness of the lead vocals, and also
  listens to the backing vocals where the lead is silent.
- Places an estimated word where the singing voice sounds, and ends a measured word where the voice
  stops, so held notes are highlighted as long as they are sung.
- Measures the tempo of every song for the countdown.
- Writes a quality report that feeds the status of the song.

### Video and looks

- Renders an MP4 (H.264 and AAC, 960x720 at 30 frames per second by default) with the lyrics
  highlighted syllable by syllable, a title screen, a countdown, break and end screens, and duets
  in colours; the enhanced LRC with the same timing is written next to it.
- Comes with ten looks: seven classic ones (`four-line-stack`, the default, `two-line-turns`,
  `full-page`, `blue-page`, `one-line-preview`, `tall-page`, `three-line`) and three modern ones for
  the video only (`neon`, `lyric-video`, `lyric-scroll`). Single values change with
  `profile_overrides`, and your own looks are YAML files that `vocatron profiles check` checks
  without rendering.
- Offers the output presets `4x3-720` (default), `16x9-720`, `16x9-1080`, `av1-720` and
  `4x3-720-nvenc`; the look is laid out again for the frame size of each.
- Writes the tags of the video itself: title, artist, the genre `Karaoke` and a comment; a song
  with two to five singers in its lyrics also gets the field `TAG` with `Duet`, `Trio`, `Quartet`
  or `Quintet`.
- Writes only the video and the lyrics by default; `audio.export: m4a` or `flac` also keeps the
  karaoke audio as a file of its own.
- Encodes the audio with `fdkaac` (or ffmpeg's own AAC encoder when you set it) and draws all text
  in the bundled Noto Sans Bold inside the TV-safe area.
- Shows each look in a picture on the Looks page and in an overview of all ten, and the default look
  as a short animation at the top of the README and the start page.

### CD+G

- Makes `Song.mp3` and `Song.cdg` from the same layout with `outputs: [mp4, cdg]` or `--cdg`;
  `cdg_zip: true` packs the pair into one zip. The MP3 carries the same tags as the video.
- Draws the seven classic looks on the 300x216 CD+G screen of 16 colours and checks it with
  `vocatron profiles check`; a dense song falls back in fixed steps and is marked for review when
  it is still not in time, and then keeps the step with the fewest late lines.

### Commands and status

- `vocatron make` runs the whole pipeline on a song or a folder, with `--output`, `--config`,
  `--force`, `--language`, `--no-backing`, `--device`, `--profile`, `--preset`, `--cdg`, `--log`
  and `--offline`; a failing song does not stop the others.
- `vocatron render` makes the video again from the work folders without the AI stages.
- Gives every song one summary line (`ok`, `review` or `failed`, with the reasons) and writes them
  to `vocatron-report.txt`; `vocatron status` prints them without running anything.
- Makes only what changed when you fix a lyrics file or a setting and run again.
- `vocatron profiles`, `vocatron models` and `vocatron doctor` list the looks and the models and
  check that the machine is ready.

### Song provider for Karaoke Eternal

- `vocatron serve <folder>` runs a song provider for the Karaoke Eternal party server (song provider
  API v0): a search finds the songs of the music folder by artist and title, a picked song is made
  on request, one at a time, with its progress and waiting time, and the finished MP4 is handed
  over in a media folder of the party server (`provider.handover`, `provider.consumer_path` when
  the party server sees it under another path).
- One API key per party server (`provider.keys` or `VOCATRON_PROVIDER_KEYS`); without a key only on
  a loopback address.
- Downloads survive a restart of either side; a song whose track is still in the hand-over folder
  is answered at once, and one whose track was deleted is made again.
- Copies of one recording show once in a search, other versions with their folder after the title.
- The console of the server tells the story of each song: its steps, how far it is every 30
  seconds, and how it ended.
- `vocatron library scan` and `vocatron library search` index and search a music folder; the
  server and these commands keep their files in a state folder of their own and write nothing into
  the music folder.

### Installation

- `make setup` creates the environment, installs PyTorch (CUDA or CPU) and checks ffmpeg and
  `fdkaac`; everything stays inside the project folder.
- `make install` links the `vocatron` command into `~/.local/bin` (or `BINDIR`) so it works from any
  folder, and `make uninstall` removes the link.
- `make demo-songs` downloads two freely licensed demo songs, the English duet "My Favorite
  Regret" by Josh Woodward feat. Katie Pederson (CC BY 4.0) and the German "Verdächtig" by
  Systemabsturz (CC0); their lyrics are in `tests/data/demo/`.
- Runs on Linux, WSL2 included, with an NVIDIA GPU of 6 GiB or more recommended; it is run from a
  clone and not on PyPI. Vocatron is MIT licensed; the models are downloaded, never shipped, and
  keep their own licences (several state none, one is GPL-3.0; see `THIRD_PARTY.md`).
