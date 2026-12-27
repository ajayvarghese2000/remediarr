"""Start the local dashboard or reset its administrator password."""

import argparse
import os
from getpass import getpass

import uvicorn
from dotenv import load_dotenv


def main() -> None:
    parser = argparse.ArgumentParser(description="Remediarr dashboard")
    parser.add_argument(
        "--reset-password", action="store_true", help="Reset the administrator password and exit"
    )
    parser.add_argument("--host", help="Listen on this address (default 127.0.0.1)")
    args = parser.parse_args()

    # Settings are loaded when app.config is imported.
    load_dotenv(".env")
    os.environ["WEB_UI_ENABLED"] = "true"
    from app.config import cfg

    if args.reset_password:
        from app.web.accounts import AccountStore, check_password

        store = AccountStore(cfg.WEB_UI_DIR)
        account = store.account()
        if not account:
            parser.error("Create your administrator account in the setup wizard first.")

        print(f"Reset password for {account.username}")
        password = getpass("New password: ")
        try:
            check_password(password, getpass("Confirm password: "))
        except ValueError as exc:
            parser.error(str(exc))
        store.reset(password)
        print("Password updated. All devices have been signed out.")
        return

    cfg.APP_HOST = args.host or cfg.WEB_UI_HOST
    host = {"0.0.0.0": "127.0.0.1", "::": "::1"}.get(cfg.APP_HOST, cfg.APP_HOST)
    if ":" in host:
        host = f"[{host}]"
    print(f"\nOpen http://{host}:{cfg.APP_PORT}/ui/ in your browser.\n", flush=True)
    uvicorn.run("app.main:app", host=cfg.APP_HOST, port=cfg.APP_PORT, proxy_headers=False)


if __name__ == "__main__":
    main()
