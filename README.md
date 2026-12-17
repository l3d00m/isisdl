# isisdl

![Tests](https://github.com/l3d00m/isisdl/actions/workflows/tests.yml/badge.svg)

> [!CAUTION]
> **AI-written code.** Almost every change in this fork since upstream 1.3.22 was written by an AI coding assistant
> (Claude) and only lightly reviewed by a human. Treat it as AI slop: it works for me, but expect bugs, keep backups
> of anything you care about, and read the code before trusting it.

A downloading utility for [ISIS](https://isis.tu-berlin.de/) of TU-Berlin. Download all your files and videos from ISIS.

> **Fork, version 2, last maintained December 2026.** The original repository (Emily3403/isisdl) is no longer available and the
> last PyPI release (1.3.21) can no longer log in to ISIS. This fork is based on upstream 1.3.22, includes the login fix
> from [Kreijstal/isisdl](https://github.com/Kreijstal/isisdl) and adds a number of bug fixes.

> [!WARNING]
> **Used isisdl 1.3.22 or older?** Your ISIS access token may have been sent to third-party sites.
> Please [read the security notice](#security-notice-for-users-of-older-versions) and reset the token.

## Installation

Install it as a tool with [uv](https://docs.astral.sh/uv/) (requires Python 3.12 or newer):

```shell
uv tool install git+https://github.com/l3d00m/isisdl
```

Update it later with `uv tool upgrade isisdl`.

Do not install `isisdl` from PyPI or the AUR: those packages are the 1.3.21 release, which cannot log in anymore.

## Usage

```shell
isisdl
```

The first run guides you through a short setup (credentials, what to download, optional systemd timer). After that,
every run synchronizes your files with ISIS.

Additional modes:

- `--help`: Displays a helpful message.
- `--init`: Will guide you through the base configuration.
- `--config`: Will guide you through additional configuration.
- `--sync`: Will synchronize the local database with ISIS.
- `--compress`: Launches `ffmpeg` and compresses videos.
- `--stream`: Launches `isisdl` in streaming mode.
- `--force`: Run even if ISIS seems unreachable.

## Security notice for users of older versions

Versions up to 1.3.22 contained a bug that attached your ISIS access token to every download request, including
requests to external sites linked from your courses (for example YouTube or Google Drive). This was not intended and is
fixed in this fork. Because those sites may have logged the token, reset it once: in ISIS, open Preferences, then
Security keys, and reset the key for the Moodle mobile app.

Older versions also sent usage statistics (username, settings and course IDs) to a server of the original project if you
agreed to telemetry during setup. With the original project gone, this fork removes telemetry and the self-updater
entirely.

## Features

### It is *fast*

Once all files are downloaded it takes about 5s to synchronize your files with ISIS.

### It downloads *everything*

All the files from all of your ISIS courses are found and downloaded. Also, if a link to a file is posted on the ISIS
page, it will get downloaded. This might work depending on the link. Links to Google Drive and TUBCloud supported, and
there is planned support for youtube, prezi, doi and some more libraries.

*Note*: If you have a specific url you would like to have downloaded, feel free to submit an issue.

### Organized like the course page

Files are sorted into one folder per ISIS section (for example `03 Woche 1`), and each file is named after the title
shown in ISIS rather than the uploader's file name. Files downloaded by an older version are moved into this layout on
the next run; nothing is downloaded again.

### Compression of videos

`isisdl` also includes a very convenient frontend for `ffmpeg`.

If you execute `isisdl --compress`, `ffmpeg` will be
executed and compresses all of your downloaded videos into the H265 codec.
Read [here](https://www.boxcast.com/blog/hevc-h.265-vs.-h.264-avc-whats-the-difference) why it is superior to the H264
codec.

The compressed files will be transparently recognized by `isisdl`. This means that you could lose the central
database and be able to recover the files.

### Support for prioritizing downloads

Once you open any file in the `~/isisdl` directory, this download will be prioritized, if it isn't downloaded already.
This is especially useful, if you either don't want to download all video files, but still be able to view them
with `vlc` (see the `--stream` option), or if you want to start watching videos while the download is still running.

## Development

```shell
uv sync
uv run isisdl --help
uv run pytest              # tests that log in need ISISDL_ACTUAL_USERNAME / ISISDL_ACTUAL_PASSWORD
uv run ruff check && uv run ruff format --check && uv run mypy src tests
```

The tests run on Linux and Windows with Python 3.12 to 3.14.
