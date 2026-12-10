"""Install the checkout's user services and start the web app and daily timer."""

import os
import subprocess
from pathlib import Path

SOURCE = Path(__file__).resolve().parent
ROOT = SOURCE.parent
UNITS = (
    Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "systemd/user"
)


def install() -> None:
    UNITS.mkdir(parents=True, exist_ok=True)
    python = ROOT / ".venv/bin/python"
    if not python.is_file():
        raise SystemExit("Run just setup before installing services.")
    # Unit specifiers are expanded even inside a quoted ExecStart argument.
    directory = str(ROOT).replace("%", "%%")
    executable = (
        str(python).replace("%", "%%").replace("\\", "\\\\").replace('"', '\\"')
    )
    for template in sorted(SOURCE.glob("division-ledger-*")):
        body = (
            template.read_text()
            .replace("@ROOT@", directory)
            .replace("@PYTHON@", f'"{executable}"')
        )
        path = UNITS / template.name
        temp = path.with_suffix(path.suffix + ".next")
        temp.write_text(body)
        temp.replace(path)
    subprocess.run(["systemctl", "--user", "daemon-reload"], check=True)
    subprocess.run(
        [
            "systemctl",
            "--user",
            "enable",
            "--now",
            "division-ledger-sync.timer",
            "division-ledger-web.service",
        ],
        check=True,
    )
    subprocess.run(
        ["systemctl", "--user", "restart", "division-ledger-web.service"], check=True
    )


if __name__ == "__main__":
    install()
