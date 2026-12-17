#!/usr/bin/env python3
import sys

import isisdl.compress as compress
from isisdl.backend import sync_database
from isisdl.backend.config import config_wizard, init_wizard
from isisdl.backend.request_helper import CourseDownloader
from isisdl.settings import error_text, forbidden_chars, fstype, has_ffmpeg, is_first_time, is_macos, is_online, is_windows, python_executable, working_dir_location
from isisdl.utils import Config, acquire_file_lock_or_exit, args, compare_download_diff, config, database_helper, export_config, generate_error_message, migrate_database
from isisdl.version import __version__


def print_version() -> None:
    print(f"""isisdl version {__version__}

Running on {"MacOS" if is_macos else "Windows" if is_windows else "Linux"}

working directory: {working_dir_location}
python executable: {python_executable}

database_version = {Config.default("database_version")}
has_ffmpeg = {has_ffmpeg!r}
forbidden_chars = {forbidden_chars!r}
fstype = {fstype!r}
""")


def _main() -> None:
    if is_first_time:
        print("""
It seems as if this is your first time executing isisdl. Welcome 💖

I will guide you through a short configuration phase of about 5min.
It is recommended that you read these options carefully.

You may simply press the Enter key to accept the default.

If you wish to re-configure me, run `isisdl --init` or `isisdl --config`.


Please press enter to continue.
""")
        input()
        init_wizard()
        config_wizard()
        sync_database.main()

    elif database_helper.get_database_version() < config.default("database_version"):
        if migrate_database() is False:
            sys.exit(1)

        sys.exit(0)

    elif args.version:
        print_version()
        sys.exit(0)

    acquire_file_lock_or_exit()

    if args.init:
        init_wizard()
        sys.exit(0)

    elif args.config:
        config_wizard()
        sys.exit(0)

    elif not is_windows and args.export_config:
        print("Exporting current configuration ...")
        export_config()
        sys.exit(0)

    elif args.delete_bad_urls:
        print("Deleting bad urls ...")
        database_helper.delete_bad_urls()
        sys.exit(0)

    if not is_online and not args.force:
        print(f"{error_text}Unable to establish an internet connection, giving up.\nTo force download anyway pass the argument --force.")
        sys.exit(1)

    if args.sync:
        sync_database.main()
        sys.exit(0)

    elif args.compress:
        compress.main()
        sys.exit(0)

    elif args.download_diff:
        compare_download_diff()
        sys.exit(0)

    else:
        # Main routine
        CourseDownloader().start()
        print("\nDone! Have a nice day ^.^")


def main() -> None:
    try:
        _main()
    except Exception as ex:
        generate_error_message(ex)


if __name__ == "__main__":
    main()
