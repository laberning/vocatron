# The song provider

Vocatron can act as a **song provider** for [Karaoke Eternal](https://www.karaoke-eternal.com/), an
open karaoke party server: the party server asks Vocatron for the songs of a music folder, and a
singer can pick any of them. The command `vocatron serve` runs the small web server that speaks
the provider API of Karaoke Eternal. The contract is described for developers in
[The song provider](../dev/provider.md).

A singer searches on the party server, picks a song of the music folder, and a few minutes later
sings it: Vocatron makes the karaoke track when it is picked, shows the progress and the waiting
time to the party server, and hands the finished MP4 over in a folder the party server watches.

## Setting it up

```mermaid
---
config:
  look: handDrawn
---
flowchart LR
    S([singer]) -->|search, pick| KE[Karaoke Eternal]
    KE -->|search, fetch, status| V[vocatron serve]
    V -->|reads| M[(music folder)]
    V ==>|finished MP4| H[(hand-over folder)]
    H -.->|media scan| KE
```

Setting it up takes five steps, each explained below:

1. Create a **hand-over folder** that Karaoke Eternal can read, and set `provider.handover` in
   `vocatron.yaml`, which Vocatron reads from the current folder (or give the file with
   `--config`, see [Configuration](config.md#provider)).
2. Make a **key** (not needed when both run on one machine) and start `vocatron serve` on your
   music folder.
3. In Karaoke Eternal, add the hand-over folder under **Media Folders**.
4. In Karaoke Eternal, add Vocatron under **Providers**, with its address and the key.
5. Search for a song of your music folder and pick it.

### On one machine

Both programs run on the same computer and see the hand-over folder under the same path, so
`provider.consumer_path` is not needed, and on `127.0.0.1` not even a key:

```yaml
# vocatron.yaml
provider:
  handover: /srv/karaoke/vocatron
```

```sh
vocatron serve ~/Music/party
```

In Karaoke Eternal add `/srv/karaoke/vocatron` as a media folder, and `http://127.0.0.1:8377` as
the provider. The icon of the provider is then loaded from `127.0.0.1` too, which only a browser
on this computer reaches: the phones of the singers show the results without it. To show it
there, listen on the network as in the next section (with a key and `provider.public_url`).

### With Karaoke Eternal in a container

Karaoke Eternal runs in a container and sees the shared folder under another path; Vocatron runs on
the host (it needs the GPU). Mount the hand-over folder into the container, tell Vocatron the path
the container sees, listen on an address the container reaches, and set a key, which is needed
on any address but loopback:

```yaml
# vocatron.yaml
provider:
  handover: /srv/karaoke/vocatron       # the folder on the host
  consumer_path: /media/vocatron        # the same folder inside the container
  host: 0.0.0.0
  public_url: http://192.168.1.20:8377  # where browsers reach it: the icon is loaded from here
```

Create the folder before the container starts, as the user that runs Vocatron, so that
Vocatron may write into it (`mkdir -p /srv/karaoke/vocatron`); a folder the container runtime
creates for a missing mount may belong to another user.

```yaml
# the volumes of the Karaoke Eternal container
volumes:
  - /srv/karaoke/vocatron:/media/vocatron
```

```sh
export VOCATRON_PROVIDER_KEYS="$(openssl rand -hex 32)"
echo "$VOCATRON_PROVIDER_KEYS"         # the key to enter in Karaoke Eternal
vocatron serve ~/Music/party
```

In Karaoke Eternal add `/media/vocatron` as a media folder, and the host's address as the provider,
for example `http://192.168.1.20:8377` (or `http://host.docker.internal:8377` where the container
runtime offers that name). `0.0.0.0` makes Vocatron reachable from your whole network, which the
key protects; a firewall rule that lets only the container in is better still.

### Over https

When the singers open Karaoke Eternal over `https`, their browsers load the icon of the provider
from the address in `provider.public_url`. Put Vocatron behind the same proxy, under an `https`
address, and set that address there; an `http` icon on an `https` page is blocked or shown as
insecure by most browsers. The requests of Karaoke Eternal itself may stay on the inner `http`
address.

## Install the part

A clone of the repository has everything the server needs: `make setup` installs its two
libraries (Starlette and uvicorn) with the rest. They are an extra of the package, `provider`,
which an install of the package alone would have to add; without them `vocatron serve` says so
and ends with exit code 2, and every other command works without them.

## The hand-over folder

Every song is made on request and its MP4 is moved into one folder, `provider.handover`: a media
folder of the party server, which scans it and puts the track in the singer's queue. Set it before
you start; `vocatron serve` refuses to start without it, and with a folder that holds the music
folder or the output folder, lies inside one of them, or is one of them (symbolic links are
followed), because that folder holds nothing but finished tracks. If the party server sees the
folder under another path (a container, a network share), set `provider.consumer_path` to that
path: it is what Vocatron reports, and it must be an absolute path as the party server sees it:
from `/`, or on Windows with a drive letter (`D:` and `\` or `/`) or a network share
(`\\server\share`); the file name is added with `\` to a Windows path and with `/` to any
other. A relative one stops the start. See [Files and folders](folders.md#the-hand-over-folder).

```yaml
provider:
  handover: /srv/karaoke/vocatron
  consumer_path: /media/vocatron   # only when the party server sees it elsewhere
```

## Start it

```sh
vocatron serve ~/Music/party
```

```text
serving /music/party on http://127.0.0.1:8377 (Ctrl-C stops)
```

It listens on `provider.host` and `provider.port` of the [configuration](config.md#provider)
(`127.0.0.1` and `8377`) and runs until you press Ctrl-C, which stops it cleanly (`SIGTERM` does
too; Windows has no `SIGTERM`, there only Ctrl-C stops it cleanly, see
[Windows](install.md#windows)). A port that is already taken ends the command with exit code 1.

## Keys

A party server proves itself with an API key, sent as `Authorization: Bearer <key>`. Give every
party server its own key; each key is one consumer, and a consumer only ever sees its own
downloads.

```sh
openssl rand -hex 32                     # make a key
export VOCATRON_PROVIDER_KEYS="<key>"    # or several, separated by commas
vocatron serve ~/Music/party
```

Keys come from `provider.keys` in the configuration file and from the environment variable
`VOCATRON_PROVIDER_KEYS`; both are used. Rules:

- A key holds printable ASCII characters only (`!` to `~`): no white space, no control character
  and no character outside ASCII. An empty key, or one that breaks the rule, stops the start; the
  message names the rule and never shows the key.
- **Without any key every caller is accepted**, which is only for trying it on your own machine:
  the server then starts only on a loopback address (`127.0.0.1`, `::1` or `localhost`) and says
  so. To listen on another address (for the party server on another machine, or in a container)
  set a key first.
- Vocatron tells consumers apart by a hash of their key. The key itself is never stored and never
  written to the console or a log. Changing a key makes a new consumer.

## Add it to Karaoke Eternal

Sign in to Karaoke Eternal as an admin and open **Account**. Under **Preferences**:

- **Media Folders:** add the hand-over folder, under the path Karaoke Eternal sees it (the
  `provider.consumer_path`, if you set one). Karaoke Eternal finds every finished track there.
- **Providers:** add a song provider. Its address is the address Vocatron listens on (for
  example `http://192.168.1.20:8377`) and the key is one of yours. Karaoke Eternal calls
  `GET /api` to see who answers and `GET /api/auth/v0` to check the key; it shows the provider
  as connected when both succeed. A wrong key is refused with `401`.

Behind a proxy or a published container port, set `provider.public_url` to the address a browser
reaches the server under, for example `https://karaoke.example/vocatron`: the icon of the
provider, which the browsers of the singers load without a key, is built from it.

## What lies where

The server only reads the music folder; it writes nothing into it, so the collection may be
read-only or on a network drive. What it keeps lies in a **state folder** of its own, one for each
music folder:

```text
<state>/<name>-<id>/            the output folder of the server
├── vocatron-library.db         the index of the music folder and the record of the songs made
├── lyrics/                     lyrics found online, one file for each song, kept so they are looked up once
└── Artist - Title/             the work folder of a song that was cancelled or failed (deleted when it is done)
```

`<state>` is the state folder of Vocatron for you on this system:

| System | `<state>` |
|---|---|
| Linux | `$XDG_STATE_HOME/vocatron`, else `~/.local/state/vocatron` |
| macOS | `$XDG_STATE_HOME/vocatron`, else `~/Library/Application Support/vocatron` |
| Windows | `%LOCALAPPDATA%\vocatron`, in `AppData\Local` of your user folder |


`<name>` is the name of the music folder, made safe, and `<id>` the first eight hexadecimal
characters of the SHA-256 of its full path, so the same music folder always gets the same state
folder and two music folders never share one. `vocatron serve` says at the start which folder it
uses, and the hand-over check looks at that folder: the hand-over folder must not lie in it
either. When the system cannot name a state folder (no home folder is known, as in some
containers), `serve` and `library` stop with exit code 2 and ask for `XDG_STATE_HOME`,
`output.folder` or `--output`.

- **Move it.** Set `output.folder` (or `--output`) to the folder you want, a fast disk for
  example. A relative `output.folder` in the file is relative to the folder of the file, a
  relative `--output` to the current folder (for the old place inside the music folder, give its
  full path).
- **Start over.** Stop the server and delete the folder; the next start scans the music folder
  again and looks up lyrics again. The tracks in the hand-over folder stay, but are made again when
  requested, since the record of them was in the index.
- **Lyrics.** A lyrics file next to the song (`Song.lrc` or `Song.txt`) is used as for
  `vocatron make`. Without one, the lyrics found online are kept in the `lyrics` folder as
  `Artist - Title.lrc` or `.txt`, under the name the index gave the song; to correct them, put
  your own file next to the song, which wins.
- `vocatron library scan` and `vocatron library search` use the same folder, so they share the
  index with the server. `vocatron make` is unchanged: it keeps `karaoke/` inside the folder of the songs.

## How songs appear

The server keeps an index of the music folder (the file `vocatron-library.db` in its state folder,
see [What lies where](#what-lies-where)). It scans the folder in the background when it starts and
again every `provider.rescan_minutes` (60 by default, `0` scans at the start only), so new files
turn up without a restart. The scan never holds up a request: a search answers from what is
indexed so far: a long first scan writes the songs it has read in steps of 500, and each step
can be found at once. A scan that fails is logged and tried again at the next interval;
the server keeps running.

A search finds the songs whose artist or title begins with every word of the query, without
regard to case and accents. Each result carries the artist, the title, the length in whole
seconds when the file says it, the source `Vocatron` and the icon. At most 50 results are sent.

The party server shows a result by its title, artist and length only, so copies of a song with
the same artist and title would look alike. Copies whose lengths lie within 2 seconds of each
other are the same recording: only the first found is shown. Copies of different length (or of
unknown length) are versions: each is shown, with the name of its folder after the title, for
example `Happy Now (Live 2019)`. Where the folder does not tell them apart (or would make the
result look like another one), the file name is used, and where that does not either, the path
within the music folder. A title that would get
too long with its folder is shown as it is. Copies that are left out do not count towards the 50
results.

A song appears whether or not it has lyrics. One without lyrics fails when a singer picks it.

The icon is a link that the browsers of the singers load. It is built from `provider.public_url`,
else from the address the server listens on. On `0.0.0.0` or `::` that address is not one a
browser can open, so `vocatron serve` warns at the start and names the setting; set
`provider.public_url` to the address the party server and the singers reach it under.

## Picking a song

On the party server a singer picks a result of Vocatron. The party server sends a request to
fetch it, and from then on the status of the song arrives on the one stream it keeps open:

1. **Waiting.** The song is `pending` while other songs come first. Vocatron makes one song at
   a time, in the order of the requests, and gives the expected time, which includes the songs
   before it. Like the console of `vocatron make`, it estimates with the speeds this machine has
   learnt from earlier runs of `vocatron make`.
2. **Making.** The song is `downloading` with its progress and the expected time left. A progress
   message goes out at most once a second.
3. **Done.** The song is `complete`: its MP4 is in the hand-over folder, and the path that is
   reported is where the party server sees it. A song that needs a look (`review`, see
   [Everyday use](everyday.md)) is complete too. A song that cannot be made ends as `error` with
   the reason, for example a file that is not audio.

A song that was made earlier, with its audio file unchanged and its track still in the hand-over
folder, is not made again: the answer is `complete` at once. A track that was deleted, or an audio
file that changed, makes the song again. If two singers (two party servers) pick the same song, it
is made once and both are told.

A party server that asks again for a song it already has gets the state again; a request for a
song that is gone from the music folder is answered with "not found".

### What the server logs

The console of `vocatron serve` shows the songs it makes, as `vocatron make` does without a
terminal: a line when a song starts, with the expected time, a line for each step of the work,
and a line for what became of it. While a step works, a line every 30 seconds says how far the
whole song is and how long it still needs. The lines come with the progress the steps report
(separating, timing the words and making the video report it as they go); a step that reports
none gets no such line of its own, and a line that is due then comes when the next step starts.

```text
INFO:     making Artist - Title (about 3m 50s)
INFO:       reading song file: done in 0s
INFO:       getting lyrics: done in 1s
INFO:       separating singing from music: 13 % of the song done, about 3m 20s left
INFO:       separating singing from music: 26 % of the song done, about 2m 50s left
INFO:       separating singing from music: done in 1m 12s
INFO:       finding tempo: done in 3s
INFO:       timing words: 39 % of the song done, about 2m 20s left
INFO:       timing words: 52 % of the song done, about 1m 50s left
INFO:       timing words: done in 50s
INFO:       splitting syllables: done in 0s
INFO:       arranging lines: done in 1s
INFO:       making video: 65 % of the song done, about 1m 20s left
INFO:       making video: 78 % of the song done, about 50s left
INFO:       making video: 91 % of the song done, about 20s left
INFO:       making video: done in 1m 40s
INFO:     made Artist - Title in 3m 49s
```

The steps are named as in `vocatron make`; [Everyday use](everyday.md) lists them with their
stages. The step that makes CD+G is only logged when `outputs` contains `cdg`.

A step whose result is still current from an earlier run (a song that was stopped and is asked
for again) shows `already done`. A song that fails ends with `failed Artist - Title after 12s:
<reason>`, the same reason the party server is told; one that was cancelled or stopped with
`stopped Artist - Title after 40s`. The expected time is left out when the server does not know
it yet. Searches, status streams and a request for a song whose track is already in the
hand-over folder are not logged.

### Cancel

A singer can withdraw a song. A waiting song leaves the line; one that is being made stops after
its stage (what is finished is kept, so a new request goes on from there), unless another party
server waits for the same song. Cancelling a song that is already complete changes nothing.

### Restarts

Everything is kept in the library index, so the downloads survive a restart of Vocatron or of the
party server. A song that was waiting or being made when Vocatron stopped is not started again by
itself: the party server asks again after it reconnects, and the song is made then (the stages that
were finished are not made again). Ctrl-C stops the song that is running after its stage, as it
does for `vocatron make`; the next start goes on from there.

## What the server answers

| Request | Answer |
|---|---|
| `GET /api` and `GET /api/` | Without a key: the name `Vocatron`, auth version 0, and the type `song` version 0, as JSON. |
| `GET /api/auth/v0` | `204` for a valid key, else `401`. |
| `POST /api/song/v0/items/<id>/fetch` | The body is a JSON object with a `timestamp` (a number of at least 0) and, optionally, a `meta` object of at most 4 KiB. `202` with an empty body; `400` for a bad body; `404` for an item the server does not know (also one whose audio file is gone). The state arrives on the status stream. |
| `POST /api/song/v0/items/<id>/cancel` | `202`; `404` when the key has no download of the item. |
| `GET /api/song/v0/status?since=<number>` | Server-sent events: first a snapshot of the downloads of the key (those with a timestamp of at least `since`, all without it), then each change; a comment line every 15 seconds while nothing else is sent. A key never sees the downloads of another. A complete download whose track was deleted from the hand-over folder is left out of the snapshot. |
| `POST /api/song/v0/search` | The body is a JSON object with a `query`. The answer is `application/x-ndjson`: lines of JSON arrays of results, none over 64 KiB, at most 50 results in all. `400` as plain text for a body without a usable `query`; `401` without a valid key. |
| Any other path under `/api` | A valid key is needed first (`401` otherwise); then the answer of that path. |
| `GET /icon.svg` | The Vocatron mark, without a key. |

Every error is plain text, and every `401` carries `WWW-Authenticate: Bearer`. The scheme name
`Bearer` is read without regard to case.
