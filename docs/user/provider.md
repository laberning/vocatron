# The song provider

Vocatron can act as a **song provider** for [Karaoke Eternal](https://www.karaoke-eternal.com/), an
open karaoke party server: the party server asks Vocatron for the songs of a music folder, and a
singer can pick any of them. The command `vocatron serve` runs the small web server that speaks
the provider API of Karaoke Eternal. The contract is described for developers in
[The song provider](../dev/provider.md).

> This version answers discovery, the key check and the search: a singer's search on the party
> server also searches the music folder. Making a song when it is picked comes with the next
> version.

## Install the part

The server needs two libraries (Starlette and uvicorn) that no other command needs, so they are
an extra:

```sh
make setup PROVIDER=1
```

Without them `vocatron serve` says so and ends with exit code 2; every other command works as
before.

## Start it

```sh
vocatron serve ~/Music/party
```

```text
serving /music/party on http://127.0.0.1:8377 (Ctrl-C stops)
```

It listens on `provider.host` and `provider.port` of the [configuration](config.md#provider)
(`127.0.0.1` and `8377`) and runs until you press Ctrl-C, which stops it cleanly (`SIGTERM` does
too). A port that is already taken ends the command with exit code 1.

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

- A key has no white space. A key with white space, or an empty one, stops the start.
- **Without any key every caller is accepted**, which is only for trying it on your own machine:
  the server then starts only on a loopback address (`127.0.0.1`, `::1` or `localhost`) and says
  so. To listen on another address (for the party server on another machine, or in a container)
  set a key first.
- Vocatron tells consumers apart by a hash of their key. The key itself is never stored and never
  written to the console or a log. Changing a key makes a new consumer.

## Add it to Karaoke Eternal

In Karaoke Eternal, add a song provider: its address is the address Vocatron listens on (for
example `http://192.168.1.20:8377`) and the key is one of yours. Karaoke Eternal calls `GET /api`
to see who answers and `GET /api/auth/v0` to check the key; it shows the provider as connected
when both succeed. A wrong key is refused with `401`.

Behind a proxy or a published container port, set `provider.public_url` to the address a browser
reaches the server under, for example `https://karaoke.example/vocatron`: the icon of the
provider, which the browsers of the singers load without a key, is built from it.

## How songs appear

The server keeps an index of the music folder (the file `vocatron-library.db` in the output
folder, see [Folders](folders.md)). It scans the folder in the background when it starts and
again every `provider.rescan_minutes` (60 by default, `0` scans at the start only), so new files
turn up without a restart. The scan never holds up a request: a search answers from what is
indexed so far: a long first scan writes the songs it has read in steps of 500, and each step
can be found at once. A scan that fails is logged and tried again at the next interval;
the server keeps running.

A search finds the songs whose artist or title begins with every word of the query, without
regard to case and accents. Each result carries the artist, the title, the length when the file
says it, the source `Vocatron` and the icon. At most 50 results are sent.

A song appears whether or not it has lyrics. One without lyrics fails when a singer picks it.

The icon is a link that the browsers of the singers load. It is built from `provider.public_url`,
else from the address the server listens on. On `0.0.0.0` or `::` that address is not one a
browser can open, so `vocatron serve` warns at the start and names the setting; set
`provider.public_url` to the address the party server and the singers reach it under.

## What the server answers

| Request | Answer |
|---|---|
| `GET /api` and `GET /api/` | Without a key: the name `Vocatron`, auth version 0, and the type `song` version 0, as JSON. |
| `GET /api/auth/v0` | `204` for a valid key, else `401`. |
| `POST /api/song/v0/search` | The body is a JSON object with a `query`. The answer is `application/x-ndjson`: lines of JSON arrays of results, none over 64 KiB, at most 50 results in all. `400` as plain text for a body without a usable `query`; `401` without a valid key. |
| Any other path under `/api` | A valid key is needed first (`401` otherwise); then the answer of that path. |
| `GET /icon.svg` | The Vocatron mark, without a key. |

Every error is plain text, and every `401` carries `WWW-Authenticate: Bearer`. The scheme name
`Bearer` is read without regard to case.
