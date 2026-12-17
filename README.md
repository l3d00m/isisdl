# isisdl

![Tests](https://github.com/l3d00m/isisdl/actions/workflows/tests.yml/badge.svg)

> **Maintained fork.** The original repository (Emily3403/isisdl) has been deleted and the last PyPI release
> (1.3.21) can no longer log in to ISIS. This fork carries upstream 1.3.22, the login fix from
> [Kreijstal/isisdl](https://github.com/Kreijstal/isisdl), and a set of bug and security fixes. The self-updater
> and telemetry have been removed. If you used an older version, reset your ISIS security keys
> (Preferences, Security keys), because old versions sent the API token to external hosts.

A downloading utility for [ISIS](https://isis.tu-berlin.de/) of TU-Berlin. Download all your files and videos from ISIS.

## Features

### It is *fast*

Once all files are downloaded it takes about 5s to synchronize your files with ISIS.

### It downloads *everything*

All the files from all of your ISIS courses are found and downloaded. Also, if a link to a file is posted on the ISIS
page, it will get downloaded. This might work depending on the link. Links to Google Drive and TUBCloud supported, and
there is planned support for youtube, prezi, doi and some more libraries.

*Note*: If you have a specific url you would like to have downloaded, feel free to submit an issue.

### Compatibility

`isisdl` requires Python 3.12 or newer.

A standalone executable can be built with Nuitka using the scripts in `compile/`.

There are also a variety of tests that ensure everything is working properly across all platforms.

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

## Installation

Install it as a tool with [uv](https://docs.astral.sh/uv/):

```shell
uv tool install git+https://github.com/l3d00m/isisdl
```

Do not install `isisdl` from PyPI or the AUR: those packages are the unmaintained 1.3.21 release, which cannot log in.

### Development

```shell
uv sync
uv run isisdl --help
uv run pytest tests        # tests that log in need ISISDL_ACTUAL_USERNAME / ISISDL_ACTUAL_PASSWORD
./checkCode.sh             # ruff + mypy
```

## Additional options

`isisdl` ships with a few different modes of operating:

- `--help`: Displays a helpful message.
- `--init`: Will guide you through the base configuration.
- `--config`: Will guide you through additional configuration.
- `--sync`: Will synchronize the local database with ISIS.
- `--compress`: Launches `ffmpeg` and compresses videos.
- `--stream`: Launches `isisdl` in streaming mode.
- `--force`: Run even if ISIS seems unreachable.

[//]: # (- `--subscribe`: Subscribes you to *all* publicly available courses)

[//]: # (- `--unsubscribe`: Unsubscribes you from the courses you subscribed to.)

## Future Ideas

### Sharing of compressed videos

Compressed videos could be saved and distributed from a central server. The access would be restricted, so there is no
copyright infringement. If you want to participate in that you can soon™ request access.

