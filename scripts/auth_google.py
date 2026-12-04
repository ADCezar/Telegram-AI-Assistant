"""One-time local OAuth 2.0 helper to generate data/token.json for Google Workspace."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from dotenv import load_dotenv
from google_auth_oauthlib.flow import InstalledAppFlow

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from tools.google_workspace import GOOGLE_SCOPES  # noqa: E402


def main() -> None:
    load_dotenv(ROOT_DIR / ".env", override=False)
    creds_path = ROOT_DIR / os.getenv("GOOGLE_CREDENTIALS_PATH", "data/credentials.json")
    token_path = ROOT_DIR / os.getenv("GOOGLE_TOKEN_PATH", "data/token.json")

    if not creds_path.is_file():
        print(f"ERROR: Missing OAuth client secrets file at: {creds_path}")
        print(
            "Download a Desktop App OAuth client JSON from Google Cloud Console "
            "and save it to data/credentials.json (see README.md Step 5)."
        )
        sys.exit(1)

    flow = InstalledAppFlow.from_client_secrets_file(
        str(creds_path),
        scopes=list(GOOGLE_SCOPES),
    )
    creds = flow.run_local_server(
        port=0,
        access_type="offline",
        prompt="consent",
    )

    token_path.parent.mkdir(parents=True, exist_ok=True)
    token_path.write_text(creds.to_json(), encoding="utf-8")
    if os.name == "posix":
        os.chmod(token_path, 0o600)

    print(f"\nSaved OAuth token to: {token_path}")
    if not creds.refresh_token:
        print(
            "WARNING: No refresh_token was returned. Revoke app access in Google Account "
            "permissions and re-run this script if offline refresh is needed."
        )
    else:
        print("refresh_token present: OK (offline auto-refresh enabled).")

    ssh_target = os.getenv("VM_SSH_TARGET", "<vm-user>@<vm-host>")
    remote_dir = os.getenv("VM_APP_DIR", "/home/<vm-user>/telegram-ai-assistant").rstrip("/")
    print("\nNext step — copy data/token.json securely to your Linux server:")
    print(f'  scp "{token_path}" {ssh_target}:{remote_dir}/data/token.json')
    print(f'  ssh {ssh_target} "chmod 600 {remote_dir}/data/token.json"')


if __name__ == "__main__":
    main()
