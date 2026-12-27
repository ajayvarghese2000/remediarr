# Remediarr web UI

Remediarr serves the dashboard and webhooks from one FastAPI process. The administrator account uses Python's built-in SQLite support.

## Run locally

Extract the repository to a writable folder and open a terminal there. Run these commands on first use with Python 3.11 or 3.12. Substitute `python3` if needed.

```powershell
python -m pip install -r requirements.txt
python -m app.web
```

Open [http://127.0.0.1:8189/ui/](http://127.0.0.1:8189/ui/) once Uvicorn has started. The launcher listens on `127.0.0.1` by default. If port 8189 is in use, set `APP_PORT`. Press Ctrl+C to stop the server. Next time, run `python -m app.web` from the same folder so Remediarr finds your data.

## Set up the administrator

1. Choose a username of 1 to 64 printable characters without spaces. Enter and confirm a password of 12 to 256 characters. For a remote installation, enter the [server setup code](operations.md#docker-compose) as well. A local installation also asks for the code if you configured one.
2. Confirm the **Remediarr URL** reachable from your senders, or use **Skip for now**. Saving the address enables webhook authentication. The automatic setup switch starts on. See [existing deployments](#existing-deployments) before saving if you've already set up webhooks.
3. Test and save Seerr. Review the media managers discovered in Seerr, select the ones to use and choose **Test and import selected**. You can also add servers manually or choose **Skip for now**.
4. Choose **Continue**, check the summary and select **Open dashboard**. Processing needs Seerr and at least one enabled Radarr or Sonarr instance.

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

## Allow connections from other machines

Create the administrator account locally first. To let services on your private network send webhooks, stop Remediarr with Ctrl+C and restart it from the same directory.

```powershell
python -m app.web --host 0.0.0.0
```

This listens on **all IPv4 interfaces**. Limit port 8189 to trusted hosts in your firewall. You can bind a specific local address instead. Set `WEB_UI_HOST` in `.env` to keep the setting across restarts. The command-line `--host` takes priority.

In **Webhooks**, set **Remediarr URL** to an address your senders can reach, such as `http://192.168.1.20:8189` on a trusted LAN or `https://media.example.org/remediarr` through a private proxy. Use the actual host address in place of `0.0.0.0`. Keep the dashboard and endpoints private and use [HTTPS](operations.md#https-connections) across networks. If you need to create the first account remotely, configure `WEB_UI_SETUP_CODE` before starting the server.

## Connect your library

1. Open **Connections**. Test and save Seerr to see its media managers, or select **Find in Seerr** to scan again. Select the servers to import. **Add Radarr** and **Add Sonarr** let you enter or maintain [separate HD and 4K connections](operations.md#multiple-instances). The **Enabled** switch pauses use of a saved server. Use addresses reachable from the Remediarr host.
2. In **Rules**, leave **Require manual approval** on while testing. New, unconfigured installations use Seerr issue types by default. Existing installations keep their configured behaviour. In keyword mode, add phrases such as `fake` and `bad quality` to Video.
3. Choose **Search only** to keep existing media. Radarr and Sonarr can refuse a replacement if the current file satisfies the quality profile. Standard replacement can delete the existing file before a new copy is available. Blocklisting depends on matching download history.
4. Open **Webhooks** and check the callback address. Use **Check status** for a read-only check or **Set up missing** to test and create new connections. If the API test passes but the webhook fails, [check the return route](operations.md#connection-succeeds-but-the-webhook-test-fails). Follow the [manual instructions](operations.md#manual-setup) for disabled, customised or conflicting webhooks. Enable **Wait for an import** in **Rules** to include each enabled media manager.
5. Report a video issue in Seerr. For TV, choose a specific episode or season. For separate HD and 4K libraries, try “It’s the 4K one that’s broken” or “Both versions are broken.” See [how to answer in Seerr](operations.md#routing-an-issue) if the initial report leaves the version unclear. Open **Review queue**, verify the selected servers and action and select **Approve** or **Dismiss**. Dismissal leaves the Seerr issue open. A change to the report, rules or target library may require another review.

[![Connections with separate Radarr and Sonarr servers for HD and 4K](images/connections.jpg)](images/connections.jpg)

The dashboard begins recording when webhooks arrive. It does not import older Seerr tickets. **Handled** means the action ran. **Imported** requires a matching confirmation for every tracked replacement, including both libraries when the viewer selected **Both**. Search-only and successful Bazarr subtitle actions do not wait for a video import. An unscoped whole-show report never triggers a series-wide deletion in UI mode.

## Processing rules

The example below uses manual approval, blocklisting and import confirmation for replacements. **Search only is off** in this example. Turn it on to preserve current media while testing. Select **Save changes** to apply the rules. If a pending report's action changes, Remediarr asks you to review it again.

[![Rules for issue types, search mode, manual approval, blocklisting, queue cleanup and import confirmation](images/rules.jpg)](images/rules.jpg)

**Leave Other reports open** lets you investigate those reports in Seerr without running a search. It is off by default. **Replacement cooldown** protects the same movie or episode across different issues on one server. It starts when a replacement search succeeds. If a second report overlaps a recently replaced file, the issue stays open.

See [rules and notifications](operations.md#rules-and-notifications) for the corresponding environment variables and keyword examples.

## Existing deployments

Keep your existing `WEB_UI_DIR` when upgrading. If you already have an administrator, sign in as usual. Otherwise, create one on your first visit. Your saved connections, rules and activity stay in place.

- **Upgrading or skipping this step** leaves webhook authentication and remote settings unchanged until you save a callback address.
- **Saving the callback address** enables webhook authentication. Remediarr uses your existing `WEBHOOK_HEADER_NAME` and `WEBHOOK_HEADER_VALUE` together, or generates a private `Authorization` value if neither is set. The header is required immediately, even with automatic setup off. Choose **Reveal header value** to copy a generated credential. The dashboard cannot reveal a credential supplied by the environment. Keep both variables set across restarts when using your own header. If they go missing, Remediarr stops at startup to keep your webhooks protected.
- **Existing senders** must include the same header. Existing webhook URLs and event subscriptions require manual changes, even if the webhook is disabled. Use the [numbered import URLs](operations.md#webhooks) before adding a second instance of a service. Keep automatic setup off if you want to inspect everything first.

If you used `WEB_UI_TOKEN` or `WEB_UI_TOKEN_FILE`, the old token enables the UI and serves as the initial setup code. It cannot sign you in or authorise API requests. After creating your account, set `WEB_UI_ENABLED=true` for `app.main:app`, remove the old token setting and restart. The local `python -m app.web` launcher enables the UI automatically.

For servers, see [Docker Compose](operations.md#docker-compose) and [HTTPS connections](operations.md#https-connections). Run a single worker and mount a private writable volume at `/app/data` in Docker. Restart after changing environment variables.

| Setting | Behaviour |
| --- | --- |
| `WEB_UI_ENABLED` | Enable the dashboard on `app.main:app`. Defaults to off for new server installations. |
| `WEB_UI_HOST` | Bind address for `python -m app.web`. Defaults to `127.0.0.1`. |
| `WEB_UI_SETUP_CODE` | Protect first-time account creation. Required for remote setup. Use at least 24 printable ASCII characters without spaces. |
| `REMEDIARR_CA_FILE` | Optional path to a PEM file containing your private CA certificates for integrations. |
| `WEB_UI_DIR` | Private writable directory. Defaults to `data` in the working directory. |
| `WEB_UI_REVIEW` | Hold reports for review. Defaults on for a fresh setup without all the primary credentials. |
| `WEB_UI_PENDING_DAYS` | Stop tracking unconfirmed imports after 1 to 90 days. Defaults to 7. |
| `ISSUE_TYPES` | Comma-separated Seerr type IDs. Video 1, Audio 2, Subtitles 3 and Other 4. All enabled by default. |
| `SEARCH_ONLY` | Keep existing files, bypass blocklisting and queue cleanup, and request a search. Default off. |
| `CLEANUP_QUEUE` | Cancel and blocklist a matching active download during replacement. Default off. Incomplete queues, ambiguous results and shared downloads are skipped. |

API keys, the setup code, webhook header value, webhook shared secret, Gotify token and Apprise URLs support a `_FILE` suffix such as `WEB_UI_SETUP_CODE_FILE`. File-backed values take precedence over inline environment values. Explicit dashboard saves take precedence over deployment defaults. Numbered environment entries remain available alongside dashboard instances. An explicit environment webhook header takes precedence over a generated credential.

**Webhook authentication is separate.** Use the same header on all webhooks. For an `Authorization` header, paste the full value into Seerr's **Authorization Header** field, including any `Bearer ` prefix. Never send your dashboard password or setup code as a webhook credential.

## Storage and recovery

By default, `python -m app.web` saves the files below in `data` under the directory where you ran the command. Set `WEB_UI_DIR` to change that location. Stop Remediarr before backing up the private data directory. Restrict access to both the live files and the backup.

- `web-auth.db` holds the administrator username, password hash and hashed session identifiers in SQLite. Keep this file when moving the installation. Use the [password reset command](#change-or-reset-your-password) if you lose access.
- `web-ui.json` contains saved services, instance mappings, rules and callback settings. It stores API keys and any generated webhook credential in plaintext. Restrict its filesystem permissions and backups. The dashboard never returns stored service API keys. To restore deployment defaults, stop Remediarr and move this file out of the data directory.
- `web-activity.json` retains up to 200 reports, including comments and media titles. It also preserves pending reviews, outstanding quality questions and eligible import tracking. Active records are protected from eviction. If all 200 are active, new reports receive HTTP 503 until space is available.
- `pending-searches.json` tracks search requests before file removal. On startup the server checks for missing media and retries only the corresponding searches. It does not repeat the deletion or queue removal. An interruption can leave an issue open for manual inspection.

**Activity → Check imports** checks for missed import webhooks. Startup also checks automatically. Reconciliation requires an exact post-request history match, a current file and a matching open Seerr issue. Old imports do not count. Checks use the originating instance, even when local movie or episode IDs overlap. Older records without an instance ID can resume only against a matching, single ID 0 library. Keep import webhooks configured. Expired or interrupted records require manual inspection. A disabled import source, partial history, or a library change can prevent automatic closure.

This is a single-admin, single-process interface. Do not point multiple workers at one data directory. Keep that directory outside the static asset tree. Exclude it and local `.env` files from commits and support archives.

## Start over on Windows

For a forgotten password, use [password reset](#change-or-reset-your-password) to keep your account and settings. A full reset starts the setup wizard with an empty review queue and no pending searches. Finish outstanding work first.

1. Stop Remediarr with **Ctrl+C**. Open PowerShell in the directory where you normally run `python -m app.web`.
2. Check which data directory the launcher uses. This prints only the path.

   ```powershell
   python -c "import os; from pathlib import Path; from dotenv import load_dotenv; load_dotenv('.env'); print(Path(os.getenv('WEB_UI_DIR', 'data')).resolve())"
   ```

3. For the default layout, run the block below. It moves `.\data` and the optional `.env` into a timestamped folder under your Windows user profile. Keep this folder outside the repository. If you use a custom directory, replace `.\data` with its full path. Only move a directory dedicated to Remediarr. For a shared directory, move just the [Remediarr files](#storage-and-recovery). Keep backups private because they contain credentials.

   ```powershell
   & {
       $ErrorActionPreference = 'Stop'
       $backup = Join-Path $HOME ('Remediarr-backup-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
       New-Item -ItemType Directory -Path $backup
       foreach ($item in '.\data', '.\.env') {
           if (Test-Path -LiteralPath $item) {
               Move-Item -LiteralPath $item -Destination $backup
           }
       }
   }
   ```

4. Check for Remediarr variables set separately in PowerShell, Windows or a service manager. They still apply without `.env`, including `WEB_UI_DIR`, API keys, `WEBHOOK_HEADER_*` and `*_FILE` references. Clear unwanted overrides before restarting.

   ```powershell
   python -m app.web --host 127.0.0.1
   ```

5. Open [the local dashboard](http://127.0.0.1:8189/ui/) and create a new account. If your services run elsewhere, [restore LAN access](#allow-connections-from-other-machines) after setup. Remote webhooks in Seerr, Radarr and Sonarr survive the reset. If you generate a new header, use **Webhooks → Reveal header value** and update existing senders manually. Run **Check status** before enabling automatic processing.

To undo the reset, stop Remediarr, move the new data aside and restore the backed-up files to their original locations. Restore any previous environment settings and matching webhook headers before restarting.
