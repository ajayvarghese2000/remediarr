"""Run the dashboard locally with python -m app.web."""

import os
import secrets
from urllib.parse import quote

import uvicorn
from dotenv import load_dotenv


def main() -> None:
    load_dotenv(".env")

    # Keep a configured token across restarts.
    temporary = not (os.getenv("WEB_UI_TOKEN") or os.getenv("WEB_UI_TOKEN_FILE"))
    if temporary:
        os.environ["WEB_UI_TOKEN"] = secrets.token_urlsafe(32)

    # Settings are read when app.config is imported.
    from app.config import cfg

    port = cfg.APP_PORT
    url = f"http://127.0.0.1:{port}/ui/"
    if temporary:
        url += "#token=" + quote(cfg.WEB_UI_TOKEN, safe="")

    print(f"\nOpen this link once Remediarr starts. Keep it private.\n{url}\n", flush=True)
    uvicorn.run("app.main:app", host="127.0.0.1", port=port, proxy_headers=False)


if __name__ == "__main__":
    main()
