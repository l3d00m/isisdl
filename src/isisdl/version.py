from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("isisdl")
except PackageNotFoundError:  # e.g. a PyInstaller build without metadata
    __version__ = "unknown"
