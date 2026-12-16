# Releasing

Vocatron is released as git tags on GitHub, never on PyPI. Every release is a signed tag
`vMAJOR.MINOR.PATCH`, a section in `CHANGELOG.md` and a GitHub release with notes.

## Versioning rule

[Semantic versioning](https://semver.org/) while below 1.0:

- a new **minor** version (0.2.0) for new features or changed behaviour, including a change that
  makes stored results be made again;
- a **patch** (0.1.1) for fixes that change no behaviour users rely on.

The version is written once, in `pyproject.toml` (`version = "X.Y.Z"`), and in `uv.lock` for the
package itself (`uv lock` updates it). The tag must equal it: CI runs `make tag-check TAG=vX.Y.Z`
on every pushed tag that starts with `v` and fails when the tag and the version differ or
`CHANGELOG.md` has no `## [X.Y.Z]` section.

## Checklist

1. All work for the release is merged; `make check` and `make check-all` are green on the GPU
   machine; `make docs` is green.
2. `make licenses` is green and `THIRD_PARTY.md` is up to date (new dependencies, models, assets).
3. `make history-scan` reports no findings (see below).
4. Set the version in `pyproject.toml`, run `uv lock`, and rename "Unreleased" in `CHANGELOG.md` to
   `## [X.Y.Z] - YYYY-MM-DD` (add an empty "Unreleased" above it). For 0.1.0 this is prepared as
   `## [0.1.0] - unreleased`: replace "unreleased" with the date of the tag, and move anything
   that has since been added under "Unreleased" into it.
5. Write the release notes of the GitHub release from the `CHANGELOG.md` section of the version.
6. Commit, then create the signed tag and push it:

   ```sh
   git tag -s vX.Y.Z -m "Vocatron X.Y.Z"
   git push origin main vX.Y.Z
   ```

7. Check that the `tag-check` job of CI is green, then make the two files of the release from the
   tag and create the GitHub release from it with the notes and these files (see below):

   ```sh
   make release-files REF=vX.Y.Z
   gh release create vX.Y.Z --notes-file notes.md dist/vocatron-X.Y.Z.tar.gz dist/install.sh
   ```

## The release files

Every release carries two files next to its notes (ADR-0064):

- `vocatron-X.Y.Z.tar.gz`, the source of the tag (`git archive`, packed without a name or a time,
  so the same tag always gives the same bytes and the same checksum);
- `install.sh`, the template `install/install.sh` with the version and the SHA-256 of that
  archive written into it.

`make release-files REF=vX.Y.Z` writes both into `dist/` (without `REF` it archives `HEAD`).
The version and the template are read from the ref itself, not from the working tree, so the
script always fits the archive. A ref without `install/install.sh` is refused: tag a release on a
commit that has the script.
The public install command downloads `install.sh` of the *latest* release, so publishing a release
without the two files breaks it, and a newer release is what everyone gets from then on. Before
the first release with these files, and whenever the pins in the template change, run the install
once in a clean container (see `docs/dev/installer.md`).

The pins inside the template are the maintainer's to keep current: uv (the same version as
`[tool.uv] required-version`, a test checks it), ffmpeg (BtbN's month-end builds; the daily builds
are deleted, the month-end ones are kept) and the two Debian packages of fdkaac. Every pin is an
address and a SHA-256; a new one is tried first in a container as described there.

## The history scan

`make history-scan` reads every commit of every ref and reports, by kind, how many commits hold
other projects' names, planning notes, local paths, audio, model or lyrics files outside
`tests/data/demo/`, the local corpus, agent files or secrets, with the commit ids and never the
matched text. Look at a finding with `git show <id>`. If something that must not be public was
committed by accident, the history has to be cleaned before the repository is made public; that is
the maintainer's decision and work, because it rewrites commits.

## Making the repository public

Publishing is a separate step from releasing. When the repository becomes public: enable GitHub
Pages with the source "GitHub Actions" (the workflow `.github/workflows/docs.yml` skips its jobs
while the repository is private and publishes the site on the next push to `main`), and turn on
private vulnerability reporting for `SECURITY.md`.
