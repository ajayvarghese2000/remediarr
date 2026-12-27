# Remediarr web UI

The dashboard runs in the same FastAPI process as the webhooks. Python 3.11 or 3.12 is sufficient. There is no separate front-end build, web server or database.

## Run locally

Extract the repository to a writable folder and open a terminal there. Install the requirements on first use and after changes to `requirements.txt`. To start the server again, run the last command for your platform.

On Windows, open PowerShell and use `py -3.11` or `py -3.12` for the installed Python version.

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m app.web
```

On Linux or macOS, run the following commands from the repository root.

```sh
python3.11 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m app.web
```

Wait for Uvicorn to start, then open the private link printed in the terminal. The web server binds only to 127.0.0.1. The default address is [http://127.0.0.1:8189/ui/](http://127.0.0.1:8189/ui/). Stop it with Ctrl+C. If you already run a Remediarr process on this port, stop that process first or set a different `APP_PORT`.

Without an explicit admin token, `python -m app.web` generates a random one each time. The link contains this token in a URL fragment. The browser removes the fragment and keeps the token in session storage for the tab. Sign out to clear it. Anyone with the link can administer this instance. Keep the terminal output private.

## Connect your library

1. Open **Connections**. Enter the base URL and API key for Seerr, then Radarr for movies, Sonarr for TV, or both. Use **Test connection** before saving. The test reads a status or identity endpoint. Use the address reachable from the Remediarr host. A container's localhost may point to a different machine from your browser.
2. In **Rules**, leave **Require manual approval** enabled while testing. New, unconfigured installations use Seerr issue types by default. Existing configured deployments retain their configured behaviour. With keyword matching selected, add phrases such as `fake` and `bad quality` to Video.
3. Choose **Search only** to keep existing media. Radarr and Sonarr can refuse a replacement if the current file satisfies the quality profile. Standard replacement can delete the existing file before a new copy is available. Blocklisting depends on matching download history. It cannot identify every repost of the same file.
4. In **Webhooks**, copy the Seerr URL into Seerr's webhook notifications. Select **Issue Reported** and optionally **Issue Reopened**. The standard payload works. The page also provides a compatible template. Do not subscribe to comment notifications.
5. To keep issues open until import, enable **Wait for an import** and use the URLs on the Webhooks page to configure each media manager's import and upgrade notifications. A test notification is a no-op. It checks routing and webhook authentication without triggering a search.
6. In Seerr, open a title and report a video issue. Choose a specific episode or season for TV. Open **Review queue** in Remediarr, read the action and select **Approve** or **Dismiss**. Dismissal leaves the Seerr issue open. Confirming approval processes the verified issue once. A changed issue or rule may require another review.

The dashboard begins recording when webhooks arrive. It does not import older Seerr tickets. **Handled** means the action ran. **Imported** requires a matching confirmation. Search-only and successful Bazarr subtitle actions do not wait for a video import. An unscoped whole-show report never triggers a series-wide deletion in UI mode.

## Processing rules

The example below uses manual approval, blocklisting and import confirmation for replacements. **Search only is off** in this example. Turn it on to preserve current media while testing. Select **Save changes** to apply the rules. If a pending report's action changes, Remediarr asks you to review it again.

[![Rules for issue types, search mode, manual approval, blocklisting, queue cleanup and import confirmation](images/rules.jpg)](images/rules.jpg)

See [rules and notifications](operations.md#rules-and-notifications) for the corresponding environment variables and keyword examples.

## Existing deployments

The normal `app.main:app` entry point keeps the UI disabled until `WEB_UI_TOKEN` is set. The original root JSON, OpenAPI and health endpoints retain their paths. Use a single worker. The existing Dockerfile copies the UI along with the app. Build this branch locally to use these changes. For Docker, mount a writable private volume at `/app/data`. Restart after changing environment variables.

Generate a permanent admin token with `python -c "import secrets; print(secrets.token_urlsafe(32))"`. Set it in the process environment or private local `.env`. A permanent token is entered on the sign-in page. Do not expose the port directly to the public internet. Use HTTPS and access controls if allowing remote access.

| Setting | Behaviour |
| --- | --- |
| `WEB_UI_TOKEN` | Enables authenticated admin APIs. Use at least 24 printable ASCII characters without spaces. |
| `WEB_UI_DIR` | Private writable directory. Defaults to `data` in the working directory. |
| `WEB_UI_REVIEW` | Hold reports for review. Defaults on for a fresh setup without all the primary credentials. |
| `WEB_UI_PENDING_DAYS` | Stop tracking unconfirmed imports after 1 to 90 days. Defaults to 7. |
| `ISSUE_TYPES` | Comma-separated Seerr type IDs. Video 1, Audio 2, Subtitles 3 and Other 4. All enabled by default. |
| `SEARCH_ONLY` | Keep existing files, bypass blocklisting and queue cleanup, and request a search. Default off. |
| `CLEANUP_QUEUE` | Cancel and blocklist a matching active download during replacement. Default off. Incomplete queues, ambiguous results and shared downloads are skipped. |

API keys, the admin token, webhook header value, webhook shared secret, Gotify token and Apprise URLs support a `_FILE` suffix such as `RADARR_API_KEY_FILE`. File-backed values take precedence over inline environment values. Explicit dashboard saves take precedence over those deployment defaults. Additional numbered media managers remain configured through the environment.

**Webhook authentication is separate.** The admin token protects dashboard APIs only. For service-to-service requests, set `WEBHOOK_HEADER_NAME` and `WEBHOOK_HEADER_VALUE` and use the same pair on all three webhooks. With Seerr's Authorization field, use `Authorization` as the name and the full value, including any `Bearer ` prefix. Keep webhook credentials distinct from the UI token.

## Storage and recovery

- `web-ui.json` contains explicitly saved services and rules. API keys are stored as plaintext in this private file. Restrict its filesystem permissions and backups. Stored keys are never returned by the admin API. To restore deployment defaults, stop Remediarr and move this file out of the data directory.
- `web-activity.json` retains up to 200 reports, including comments and media titles. It also preserves pending reviews and eligible import tracking. Active records are protected from eviction. If all 200 are active, new reports receive HTTP 503 until space is available.
- `pending-searches.json` tracks search requests before file removal. On startup the server checks for missing media and retries only the corresponding searches. It does not repeat the deletion or queue removal. An interruption can leave an issue open for manual inspection.

**Activity → Check imports** checks for missed import webhooks. Startup also checks automatically. Reconciliation requires an exact post-request history match, a current file and a matching open Seerr issue. Old imports do not count. Ambiguous multi-instance histories are skipped because local IDs can overlap. Keep import webhooks configured. Expired or interrupted records require manual inspection. A disabled import source, partial history, or a library change can prevent automatic closure.

This is a single-admin, single-process interface. Do not point multiple workers at one data directory. Keep that directory outside the static asset tree. Exclude it and local `.env` files from commits and support archives.
