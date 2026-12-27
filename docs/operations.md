# Running Remediarr

Use the [local web UI guide](web-ui.md) for a desktop install. For a server, run **one worker** per deployment. Workers do not share the approval queue or pending imports.

## Docker Compose

Build from this checkout to include the dashboard. Generate separate values for the initial setup code and webhook credential.

```sh
python -c "import secrets; print(secrets.token_urlsafe(32)); print(secrets.token_urlsafe(32))"
```

Create a private `.env` beside the Dockerfile. Put the first value in `WEB_UI_SETUP_CODE` and the second in `WEBHOOK_HEADER_VALUE`. Keep both out of Git. Save this as `compose.yaml` in the same directory.

```yaml
services:
  remediarr:
    build: .
    restart: unless-stopped
    ports:
      - "127.0.0.1:8189:8189"
    environment:
      WEB_UI_ENABLED: "true"
      WEB_UI_SETUP_CODE: ${WEB_UI_SETUP_CODE:?Set WEB_UI_SETUP_CODE in .env}
      WEB_UI_REVIEW: "true"
      SEARCH_ONLY: "true"
      WEBHOOK_HEADER_NAME: Authorization
      WEBHOOK_HEADER_VALUE: ${WEBHOOK_HEADER_VALUE:?Set WEBHOOK_HEADER_VALUE in .env}
    volumes:
      - remediarr-data:/app/data

volumes:
  remediarr-data:
```

Run `docker compose up -d --build` and open [the dashboard](http://127.0.0.1:8189/ui/) on the Docker host. Enter the setup code in the wizard and create your administrator username and password. You can then remove the `WEB_UI_SETUP_CODE` line from both files and run `docker compose up -d` again. For a mounted secret, use `WEB_UI_SETUP_CODE_FILE` with the path inside the container instead of `WEB_UI_SETUP_CODE`.

This example starts with manual review and search-only mode enabled. Settings saved in **Rules** or **Connections** override the corresponding environment defaults. Preserve the volume across upgrades. It holds [credentials and recovery data](web-ui.md#storage-and-recovery).

The published port listens only on the host's loopback interface. Containers on the same Compose network can reach `http://remediarr:8189`. Use that address as **Remediarr URL** if all your senders share the network. Keep admin routes private. Pass additional settings through Compose using `environment` or a private `env_file`.

## HTTPS connections

**Integrations** accept HTTP and HTTPS base URLs, including a path such as `https://media.example.org/sonarr`. Enter the final URL directly. **Test connection** checks the service without following redirects or saving the draft. If you change the address, enter the API key again.

For a private certificate authority, set `REMEDIARR_CA_FILE` to the path of a PEM file containing the trusted CA certificates. In Docker, mount the file read-only and use the path inside the container. For example, add `- ./home-ca.pem:/certs/home-ca.pem:ro` to the service's `volumes` list and `REMEDIARR_CA_FILE: /certs/home-ca.pem` under `environment`. Restart Remediarr. Connection tests and normal service requests verify the certificate and hostname.

**Remote dashboard access** should go through an HTTPS reverse proxy. Preserve the public `Host` and browser `Origin`. Have the proxy set `X-Forwarded-Proto` to `https` and configure Uvicorn's `FORWARDED_ALLOW_IPS` with the trusted proxy address only. Remediarr checks the request origin on dashboard writes and sets the session cookie's `Secure` flag over HTTPS. Use a proxy-aware Uvicorn deployment for this. The local `python -m app.web` launcher disables forwarded headers. Each sender must also trust the certificate on the Remediarr callback URL.

## Headless setup

Run `app.main:app` with `WEB_UI_ENABLED` off and both legacy settings (`WEB_UI_TOKEN` and `WEB_UI_TOKEN_FILE`) unset. The headless service processes matching reports automatically and requires all three primary connections. For a movie-only or TV-only installation, use the dashboard.

Create a private `remediarr.env` with the following values. Replace each placeholder and use base URLs reachable from Remediarr. Legacy `JELLYSEERR_URL` and `JELLYSEERR_API_KEY` aliases also work.

```dotenv
SEERR_URL=http://seerr:5055
SEERR_API_KEY=<seerr-key>
RADARR_URL=http://radarr:7878
RADARR_API_KEY=<radarr-key>
SONARR_URL=http://sonarr:8989
SONARR_API_KEY=<sonarr-key>
WEBHOOK_HEADER_NAME=Authorization
WEBHOOK_HEADER_VALUE=<webhook-credential>
ISSUE_TYPE_AS_BUCKET=true
SEARCH_ONLY=true
```

With [requirements.txt](../requirements.txt) installed, run from the repository root.

```sh
python -m uvicorn app.main:app --env-file remediarr.env --host 127.0.0.1 --port 8189
```

For Docker, remove the `environment` block from the Compose example and use `env_file: [remediarr.env]` in its place. Run `docker compose up -d --build` again. The [example Compose file](../docker-compose.example.yml) points to this fork's `ghcr.io/ajayvarghese2000/remediarr:latest` image. Build locally to run unreleased changes.

> [!WARNING]
> With search-only mode off, Remediarr can delete a file before a replacement is available. Check the affected library, matching rules and backups before enabling replacements.

## Webhooks

### Automatic setup

In the wizard or **Webhooks**, save the base **Remediarr URL** reachable from every sender. Omit `/ui/` and the webhook path. A browser suggestion using `localhost` only works for senders on the same host and network namespace. See [LAN access](web-ui.md#allow-connections-from-other-machines) for a local Python installation.

Saving the URL **enables header authentication immediately**. If you have existing webhooks, read [upgrading](web-ui.md#existing-deployments) before saving. Skipping this step preserves your existing authentication. Automatic setup is on by default once you confirm the URL. It runs when you save the callback settings, save a Seerr or media manager connection, import servers or change **Wait for an import**.

| Action or status | What happens |
| --- | --- |
| **Check status** | Reads the remote settings without changing them or sending a test. **Ready** means the settings match. |
| **Set up missing** | Tests each absent webhook, rechecks the remote settings, saves if still unused and reads back the result. **Created** means verification passed. This button works with automatic setup off. |
| **Check manually** | Inspect the remote configuration. Disabled, customised, masked, conflicting or duplicate webhooks need your decision. Remediarr also flags changes during testing and saves it could not verify. |
| **Skipped** | Import tracking is off. Enable **Wait for an import** in **Rules** to include enabled Sonarr and Radarr servers. |
| **Failed** | Check the service API key, administrator permissions, URL, certificates and return route to Remediarr. Inspect the remote settings before retrying an uncertain save. |

Remediarr checks senders in sequence. It uses only the untouched default webhook slot in Seerr. A custom template counts as configured even if the URL is blank. On a media manager, any existing webhook blocks automatic creation, including one for another application. A matching connection is left in place. Remediarr never deletes remote connections when you disable an instance or turn off import tracking. Avoid editing Seerr's single webhook slot during setup. Another administrator could save a change between the final check and the write.

[![Webhook checks and automatic setup with a matching Seerr webhook](images/webhooks.jpg)](images/webhooks.jpg)

### Connection succeeds but the webhook test fails

A connection test checks whether Remediarr can reach the service. A webhook test goes the other way. If the sender logs `ECONNREFUSED 127.0.0.1:8189`, it tried to reach port 8189 on its own machine or container. The same applies to `localhost` and `::1`.

- On the **same private network**, [listen on the Remediarr host's network address](web-ui.md#allow-connections-from-other-machines) and use that address in the callback URL.
- For **remote services**, use a private network route or an HTTPS reverse proxy that the senders can reach. Forward the `/webhook/` paths and authentication header to Remediarr. Keep `/ui/` private. Your home LAN address alone won't work from a remote server.

Save the reachable base URL under **Webhooks → Remediarr URL**. If automatic setup is off, select **Set up missing**. Update any existing callback URLs manually in the sending services and send a test from each one.

### Manual setup

Use these instructions for headless installations and existing webhooks. Send HTTP `POST` requests to the Remediarr base URL plus the path shown. Use each instance's **Seerr server ID** in place of `{id}`. You can copy the full address for each sender from **Webhooks**.

| Sender | Path | Events |
| --- | --- | --- |
| Seerr or Jellyseerr | `/webhook/jellyseerr` | Issue Reported, Issue Reopened, Issue Comment |
| Radarr | `/webhook/radarr/{id}` | On Import, On Upgrade |
| Sonarr | `/webhook/sonarr/{id}` | On Import, On Upgrade, On Import Complete if available |

1. In Seerr, open **Settings → Notifications → Webhooks**, enable the agent, paste the Seerr webhook URL and select the three issue events above. Seerr sends a POST automatically. **Issue Comment** (`ISSUE_COMMENT`) lets Remediarr read replies to a pending question about HD, 4K or both versions. Unrelated comments do not start a remediation.
2. Keep the default **JSON Payload**. To restore it, use **Webhooks → Manual setup in Seerr → Copy JSON** in Remediarr or open the [default Seerr payload](../app/web/static/seerr-payload.json). Back up any custom template and check which integrations rely on it before replacing it. Paste the JSON into Seerr with the `{{...}}` placeholders intact.
3. For `CONFIRM_REPLACEMENT_IMPORT=true`, use **Settings → Connect → Add → Webhook** on every relevant Radarr and Sonarr instance. Check the URL carefully. The ID tells Remediarr which library imported the file.
4. Supply the same header name and value on all senders. For a generated credential, select **Reveal header value** in **Webhooks**. For a configured credential, use `WEBHOOK_HEADER_NAME` and `WEBHOOK_HEADER_VALUE` from your deployment. For `Authorization`, enter the entire value in Seerr's **Authorization Header** field and add an `Authorization` header under **Advanced → Headers** in each media manager. Include any prefix on both sides.
5. Send a test notification from each service. Tests check routing and authentication without starting a search. Verify the actual server mapping separately using a report with manual approval enabled.

Both header settings must be supplied together. If `WEBHOOK_SHARED_SECRET` is set, Seerr requests must additionally carry an `X-Jellyseerr-Signature` header containing `sha256=<hex HMAC of the raw body>`. Standard Seerr webhooks need a signing proxy for this setup. Remediarr leaves Seerr configuration to you in this mode. Radarr and Sonarr use the shared header only.

## Multiple instances

Save Seerr under **Connections** to discover Radarr and Sonarr servers automatically. Use **Find in Seerr** to refresh the list. Remediarr reads the administrator settings, including each service's numeric ID, name, base path, HTTPS setting and 4K flag. The preview shows whether a key is available. Enter one if Seerr masks it or if you change the address. Select **Test and import selected** to check all selected servers before saving any. Already saved IDs are left alone. Check conflicts in **Connections**.

For manual entries use **Add Radarr** or **Add Sonarr**. Give each server a name, set its **Seerr server ID** and choose **Standard / HD** or **4K**. Use the actual server ID even if the list has gaps. A Radarr and a Sonarr can share the same number. The order of the cards does not determine routing.

| Example library | Seerr ID | Import path |
| --- | --- | --- |
| Sonarr HD | 0 | `/webhook/sonarr/0` |
| Sonarr 4K | 3 | `/webhook/sonarr/3` |
| Radarr HD | 0 | `/webhook/radarr/0` |
| Radarr 4K | 1 | `/webhook/radarr/1` |

The older `/webhook/radarr` and `/webhook/sonarr` paths work for real imports only when exactly one instance of that service is configured and enabled. With multiple instances they return HTTP 409. Change existing senders to numbered paths **before** enabling a second instance. An unknown or disabled ID returns HTTP 404 for an import.

### Routing an issue

If Seerr lists separate HD and 4K servers for a title, viewers can name the affected version in their report or answer a question in the Seerr issue. The following examples use the default phrases.

| What the viewer writes | What Remediarr selects |
| --- | --- |
| “The HD one has no audio” | Standard / HD |
| “It's the 4K one that's broken” | 4K |
| “Both versions are broken” | HD and 4K |
| “Both” in reply to a quality question | HD and 4K |
| “4K works but HD is broken” | No action until the viewer clarifies |

Remediarr asks for a one-word reply and lists **HD**, **4K** and **Both**. If it cannot understand the next human reply, it repeats the choices and leaves the files alone. The same webhook delivery cannot trigger a second reminder. Viewers can still use sentences.

For automatic questions, enable **Rules → Post comments** (`SEERR_COMMENT_ON_ACTION=true`) in Remediarr and **Issue Comment** on the [Seerr webhook](#webhooks). With manual approval on, approve the request for clarification first, then review the proposed action after the reply. Remediarr checks the reply against the current open issue and pending question. Unrelated comments do not start another search.

**Both** requires two distinct server IDs from Seerr and two enabled mappings. It can remove files in both libraries when replacement is enabled. With **Wait for an import** on, each server must confirm its own replacements before the issue can close. If the HD copy arrives first, another HD notification cannot stand in for the 4K import, even if the local movie or episode IDs match. Grouped TV reports wait for every tracked episode on each selected server.

If Seerr identifies only one library, Remediarr uses its mapping. Without server IDs, a single configured library is the only fallback for a single version. Invalid IDs, missing mappings or conflicting quality settings leave the issue open. Finish pending imports before remapping or disabling a library. See [storage and recovery](web-ui.md#storage-and-recovery) for missed events and restarts.

`QUALITY_STANDARD_KEYWORDS` and `QUALITY_4K_KEYWORDS` replace the default phrases. The prompt always accepts `HD`, `4K` and `Both` in replies. With the default keywords, `non-4k` selects the standard copy and `Ultra HD` selects 4K. The audio codec `DTS-HD` does not select a library.

### Environment configuration

The unnumbered URL and key belong to ID 0. Add suffixes `_1`, `_2` and so on **without gaps**, separately for each service. The environment loader stops at the first missing numbered URL. Use the dashboard for nonconsecutive IDs. Keep suffixes aligned with Seerr's numeric IDs.

```dotenv
RADARR_URL_1=http://radarr-4k:7878
RADARR_API_KEY_1=<second-radarr-key>
SONARR_URL_1=http://sonarr-4k:8989
SONARR_API_KEY_1=<second-sonarr-key>
SONARR_HTTP_TIMEOUT_1=60
```

The URL and key determine the connection. The `4k` in a hostname is just a name. Check the quality on dashboard mappings and the server ID in Seerr.

## Rules and notifications

| Setting | Effect |
| --- | --- |
| `ISSUE_TYPES` | Accept a comma-separated list of Seerr types. Video is 1, Audio 2, Subtitles 3 and Other 4. |
| `ISSUE_TYPE_AS_BUCKET` | Use the issue type for matching. Other runs a search by default. Set to `false` for keyword matching. |
| `SEARCH_ONLY` | Keep existing files and skip blocklisting and queue cleanup. Quality profiles can prevent an upgrade. |
| `BLOCKLIST_ON_REPLACE` | Try to block the original release using download history. Another upload of the same content may still match. |
| `CLEANUP_QUEUE` | Cancel and blocklist unambiguous matching downloads during replacement. Shared downloads are skipped. |
| `CONFIRM_REPLACEMENT_IMPORT` | Wait for every selected library to confirm its replacements before closing an issue. Search-only and successful Bazarr actions finish at request time. |
| `SEERR_CLOSE_ISSUES`, `SEERR_COMMENT_ON_ACTION` | Control automatic closure and comments independently. Both default to `true`. |
| `MANUAL_OTHER` | Leave Other reports open for manual investigation. Defaults to off, which runs a search and keeps the file. |
| `REMEDIARR_MEDIA_COOLDOWN_SEC` | Prevent a new report from replacing the same movie or episode on the same server. Defaults to 1,800 seconds from the search. Set to 0 to disable. The timer resets on restart. Pending imports can still accept additional reports. |
| `REMEDIARR_ISSUE_COOLDOWN_SEC` | Limit repeated actions on the same issue. Defaults to 90 seconds. |

In keyword mode, each list replaces its defaults. Only wrong-title phrases are specific to movies or TV. The remaining groups match phrases from either list. If no phrase matches, Remediarr can suggest keywords in a Seerr comment.

```dotenv
MOVIE_VIDEO_KEYWORDS="bad video,black screen,fake,bad quality"
TV_AUDIO_KEYWORDS="no audio,no sound,wrong language"
TV_WRONG_KEYWORDS="wrong episode,incorrect show"
```

**Subtitles.** Set `BAZARR_URL` and `BAZARR_API_KEY` to try Bazarr on the primary Radarr and Sonarr libraries (ID 0). With Bazarr enabled, subtitle replacements on additional instances are skipped to avoid acting on another library. Movie searches use the first language in `BAZARR_SUBTITLE_LANGUAGES` (default `en`). `BAZARR_FORCE_REDOWNLOAD=true` allows deletion of existing movie subtitles in that language. TV reports trigger Bazarr's wanted series subtitle search. If Bazarr cannot handle a report, standard replacement may remove the video file.

**Notifications.** Set `GOTIFY_URL` and `GOTIFY_TOKEN` for Gotify. `GOTIFY_PRIORITY` defaults to 5. Separate multiple `APPRISE_URLS` destinations with a semicolon. Set `DISABLE_STARTUP_NOTIFICATION=true` to suppress the startup health summary. See the [environment reference](../.env.example) for message templates and other options.

## Troubleshooting

| Symptom | Check |
| --- | --- |
| Too many sign-in attempts | After five failed password checks, wait one minute before trying again. |
| Forgotten password | Stop the service and use [password reset](web-ui.md#change-or-reset-your-password) with the existing data directory. |
| Old settings appear after a reset | Check `WEB_UI_DIR`, `.env` and environment variables against the [Windows reset guide](web-ui.md#start-over-on-windows). |
| A clarification reply has no effect | Check the **Issue Comment** webhook, approval queue and [routing examples](#routing-an-issue). |
| HTTPS connection fails | Verify the hostname, certificate chain and [private CA file](#https-connections) from the Remediarr host. |
| No reports appear | Test the webhook from Seerr. Inside a container, `localhost` refers to that container. Only new notifications enter the dashboard. |
| Connection succeeds but webhook test returns 500 | Check the sender log for a refused connection and [verify the callback address](#connection-succeeds-but-the-webhook-test-fails). |
| Webhook returns 401 | Compare the full header value, including any `Bearer ` prefix. Check whether Seerr signing is enabled. |
| Webhook returns 503 | Connect Seerr and at least one enabled media manager, check data-directory permissions and review outstanding reports if all 200 slots are active. |
| Missing media or unconfigured instance | Compare TMDB or TVDB IDs, the selected season and episode, and the [Seerr server ID and quality](#multiple-instances). |
| Webhook returns 409 | Use the numbered callback for that instance. Existing unnumbered URLs need a manual update. |
| No servers found in Seerr | Check administrator access and the server list in Seerr. Use **Add Radarr** or **Add Sonarr** for manual setup. |
| Issue stays open after import | Check `SEERR_CLOSE_ISSUES` and the import webhook on the instance that received the file. Use **Activity → Check imports** in the UI. Headless tracking is lost on restart. |
| Slow startup | `STARTUP_HEALTH_CHECK_RETRIES` defaults to three attempts per service with `STARTUP_HEALTH_CHECK_DELAY` of ten seconds between attempts. |

Set `LOG_LEVEL=DEBUG` and restart for more detail. Remove credentials, request URLs and private report text before sharing logs.

## Endpoints

| Request | Purpose |
| --- | --- |
| `GET /` | Application name and version |
| `GET /health` | Process health |
| `GET /health/detailed` | Sonarr and Radarr instances plus Bazarr. Check the JSON status for `degraded`. |
| `GET /docs` | Interactive API documentation |
| `GET /ui/` | Setup, sign-in and dashboard. Management requests require an authenticated session. |

The [webhook endpoints](#webhooks) accept `POST` requests.
