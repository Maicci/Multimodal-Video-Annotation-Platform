"""Generate private, project-specific credentials without printing them."""

import os
from pathlib import Path
import secrets


def main() -> None:
    path = Path(__file__).with_name(".env")
    values = {
        "STUDY_ADMIN_EMAIL": "admin@study.invalid",
        "STUDY_ADMIN_PASSWORD": secrets.token_hex(18),
        "STUDY_DB_PASSWORD": secrets.token_hex(32),
        "STUDY_PG_PASSWORD": secrets.token_hex(32),
        "STUDY_JWT_KEY": secrets.token_hex(48),
    }
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        raise SystemExit("study/.env already exists. Keep the existing credentials.") from None
    with os.fdopen(fd, "w", encoding="utf-8") as file:
        for name, value in values.items():
            file.write(f"{name}={value}\n")


if __name__ == "__main__":
    main()
