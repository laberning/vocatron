# The song provider

Vocatron can act as a **song provider** for [Karaoke Eternal](https://www.karaoke-eternal.com/), an
open karaoke party server: the party server asks Vocatron for the songs of a music folder, and a
singer can pick any of them. The command `vocatron serve` runs the small web server that speaks
the provider API of Karaoke Eternal. The contract is described for developers in
[The song provider](../dev/provider.md).

> This version answers the first part of the API: the party server can add Vocatron as a provider
> and sees it as connected, and only a server with the right key may call it. Searching the music
> folder and making a song when it is picked come with the next versions.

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

## What the server answers

| Request | Answer |
|---|---|
| `GET /api` and `GET /api/` | Without a key: the name `Vocatron`, auth version 0, and the type `song` version 0, as JSON. |
| `GET /api/auth/v0` | `204` for a valid key, else `401`. |
| Any other path under `/api` | A valid key is needed first (`401` otherwise); then the answer of that path. |
| `GET /icon.svg` | The Vocatron mark, without a key. |

Every error is plain text, and every `401` carries `WWW-Authenticate: Bearer`. The scheme name
`Bearer` is read without regard to case.
