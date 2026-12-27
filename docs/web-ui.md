# Remediarr web UI

Remediarr serves the dashboard and webhooks from one FastAPI process. The administrator account uses Python's built-in SQLite support.

## Run locally

Extract the repository to a writable folder and open a terminal there. Run these commands on first use with Python 3.11 or 3.12. Substitute `python3` if needed.

```powershell
python -m pip install -r requirements.txt
python -m app.web
```

Open [http://127.0.0.1:8189/ui/](http://127.0.0.1:8189/ui/) once Uvicorn has started. This launcher listens only on `127.0.0.1`. If port 8189 is in use, set `APP_PORT`. Press Ctrl+C to stop the server. Next time, run `python -m app.web` from the same folder so Remediarr finds your data.

## Set up the administrator

1. Choose a username of 1 to 64 printable characters without spaces. Enter and confirm a password of 12 to 256 characters. For a remote installation, enter the [server setup code](operations.md#docker-compose) as well. A local installation also asks for the code if you configured one.
2. Choose the services you want to connect. Test each HTTP or HTTPS address with its API key before saving. Leave any service you don't need blank or select **Skip for now** to configure them all later.
3. Select **Continue**, check the summary, then select **Open dashboard**. Return to **Connections** to add or edit services at any time. Processing needs Seerr and at least one of Radarr or Sonarr.

Every dashboard session requires an account, including on the local network. A standard session lasts up to 12 hours and uses a browser session cookie. **Remember me** keeps you signed in for up to 30 days. Use **Sign out** on shared computers.

### Change or reset your password

Open **Account** and enter your current password to change your username or password. Saving the change signs out all sessions.

If you forget the password, stop Remediarr. From the same folder and with the same `WEB_UI_DIR`, run the following command and follow the prompts.

```powershell
python -m app.web --reset-password
```

Restart Remediarr and sign in with the new password. Resetting the password closes all sessions and keeps your username, saved connections, rules and activity.

If you used the [Compose example](operations.md#docker-compose), run these commands from the directory containing `compose.yaml` to reset the same account.

```sh
docker compose stop remediarr
docker compose run --rm remediarr python -m app.web --reset-password
docker compose start remediarr
```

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

Keep your existing `WEB_UI_DIR` when upgrading. The first visit asks you to create an administrator. Your saved connections, rules and activity stay in place.

If you used `WEB_UI_TOKEN` or `WEB_UI_TOKEN_FILE`, the old token enables the UI and serves as the initial setup code. It cannot sign you in or authorise API requests. After creating your account, set `WEB_UI_ENABLED=true` for `app.main:app`, remove the old token setting and restart. The local `python -m app.web` launcher enables the UI automatically.

For servers, see [Docker Compose](operations.md#docker-compose) and [HTTPS connections](operations.md#https-connections). Run a single worker and mount a private writable volume at `/app/data` in Docker. Restart after changing environment variables.

| Setting | Behaviour |
| --- | --- |
| `WEB_UI_ENABLED` | Enable the dashboard on `app.main:app`. Defaults to off for new server installations. |
| `WEB_UI_SETUP_CODE` | Protect first-time account creation. Required for remote setup. Use at least 24 printable ASCII characters without spaces. |
| `REMEDIARR_CA_FILE` | Optional path to a PEM file containing your private CA certificates for integrations. |
| `WEB_UI_DIR` | Private writable directory. Defaults to `data` in the working directory. |
| `WEB_UI_REVIEW` | Hold reports for review. Defaults on for a fresh setup without all the primary credentials. |
| `WEB_UI_PENDING_DAYS` | Stop tracking unconfirmed imports after 1 to 90 days. Defaults to 7. |
| `ISSUE_TYPES` | Comma-separated Seerr type IDs. Video 1, Audio 2, Subtitles 3 and Other 4. All enabled by default. |
| `SEARCH_ONLY` | Keep existing files, bypass blocklisting and queue cleanup, and request a search. Default off. |
| `CLEANUP_QUEUE` | Cancel and blocklist a matching active download during replacement. Default off. Incomplete queues, ambiguous results and shared downloads are skipped. |

API keys, the setup code, webhook header value, webhook shared secret, Gotify token and Apprise URLs support a `_FILE` suffix such as `WEB_UI_SETUP_CODE_FILE`. File-backed values take precedence over inline environment values. Explicit dashboard saves take precedence over deployment defaults. Additional numbered media managers use the environment.

**Webhook authentication is separate.** Set `WEBHOOK_HEADER_NAME` and `WEBHOOK_HEADER_VALUE` and use the same pair on all three webhooks. With Seerr's Authorization field, use `Authorization` as the name and the full value, including any `Bearer ` prefix. Never send your dashboard password or setup code as a webhook credential.

## Storage and recovery

Stop Remediarr before backing up the private data directory. Restrict access to both the live files and the backup.

- `web-auth.db` holds the administrator username, password hash and hashed session identifiers in SQLite. Keep this file when moving the installation. Use the [password reset command](#change-or-reset-your-password) if you lose access.
- `web-ui.json` contains explicitly saved services and rules. API keys are stored as plaintext in this private file. Restrict its filesystem permissions and backups. Stored keys are never returned by the admin API. To restore deployment defaults, stop Remediarr and move this file out of the data directory.
- `web-activity.json` retains up to 200 reports, including comments and media titles. It also preserves pending reviews and eligible import tracking. Active records are protected from eviction. If all 200 are active, new reports receive HTTP 503 until space is available.
- `pending-searches.json` tracks search requests before file removal. On startup the server checks for missing media and retries only the corresponding searches. It does not repeat the deletion or queue removal. An interruption can leave an issue open for manual inspection.

**Activity → Check imports** checks for missed import webhooks. Startup also checks automatically. Reconciliation requires an exact post-request history match, a current file and a matching open Seerr issue. Old imports do not count. Ambiguous multi-instance histories are skipped because local IDs can overlap. Keep import webhooks configured. Expired or interrupted records require manual inspection. A disabled import source, partial history, or a library change can prevent automatic closure.

This is a single-admin, single-process interface. Do not point multiple workers at one data directory. Keep that directory outside the static asset tree. Exclude it and local `.env` files from commits and support archives.
