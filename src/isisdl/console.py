from rich.console import Console
from rich.theme import Theme

console = Console(
    highlight=False,
    theme=Theme({"ok": "bold green", "warn": "bold yellow", "err": "bold red", "dim": "grey50", "accent": "bold cyan"}),
)


def success(message: str) -> None:
    console.print(f"[ok]✓[/] {message}")


def warn(message: str) -> None:
    console.print(f"[warn]![/] {message}")


def error(message: str) -> None:
    console.print(f"[err]Error:[/] {message}")
