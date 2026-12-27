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

The published port listens only on the host's loopback interface. Containers on the same Compose network can reach `http://remediarr:8189`. Keep admin routes private. Pass additional settings through Compose using `environment` or a private `env_file`.

## HTTPS connections

**Integrations** accept HTTP and HTTPS base URLs, including a path such as `https://media.example.org/sonarr`. Enter the final URL directly. **Test connection** checks the service without following redirects or saving the draft. If you change the address, enter the API key again.

For a private certificate authority, set `REMEDIARR_CA_FILE` to the path of a PEM file containing the trusted CA certificates. In Docker, mount the file read-only and use the path inside the container. For example, add `- ./home-ca.pem:/certs/home-ca.pem:ro` to the service's `volumes` list and `REMEDIARR_CA_FILE: /certs/home-ca.pem` under `environment`. Restart Remediarr. Connection tests and normal service requests verify the certificate and hostname.

**Remote dashboard access** should go through an HTTPS reverse proxy. Preserve the public `Host` and browser `Origin`. Have the proxy set `X-Forwarded-Proto` to `https` and configure Uvicorn's `FORWARDED_ALLOW_IPS` with the trusted proxy address only. Remediarr checks the request origin on dashboard writes and sets the session cookie's `Secure` flag over HTTPS.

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

For Docker, remove the `environment` block from the Compose example and use `env_file: [remediarr.env]` in its place. Run `docker compose up -d --build` again. For an upstream release, the [example Compose file](../docker-compose.example.yml) uses `ghcr.io/sbcrumb/remediarr:latest`. A published image may have different features and defaults. Build locally to use this branch's search-only setting.

> [!WARNING]
> With search-only mode off, Remediarr can delete a file before a replacement is available. Check the affected library, matching rules and backups before enabling replacements.

## Webhooks

Send HTTP `POST` requests to the reachable Remediarr base URL plus the path below. The historical `jellyseerr` path works for both Seerr and Jellyseerr.

| Sender | Path | Events |
| --- | --- | --- |
| Seerr or Jellyseerr | `/webhook/jellyseerr` | Issue Reported, optionally Issue Reopened |
| Radarr | `/webhook/radarr` | On Import, On Upgrade |
| Sonarr | `/webhook/sonarr` | On Import, On Upgrade, On Import Complete if available |

1. In Seerr, open **Settings → Notifications → Webhooks** and use the standard JSON payload. Leave issue comments disabled. The dashboard's **Webhooks** page also provides a custom template.
2. For `CONFIRM_REPLACEMENT_IMPORT=true`, add a **Webhook** in **Settings → Connect** on every relevant Radarr and Sonarr instance. A grouped TV report waits for all tracked episodes.
3. Set the same header name and value on each sender. In the examples above, enter the exact webhook credential in Seerr's **Authorization** field and add an `Authorization` header under **Advanced → Headers** in each media manager. Include any prefix on both sides.
4. Send a test notification from each service. Tests check routing and authentication without starting a search.

Both `WEBHOOK_HEADER_NAME` and `WEBHOOK_HEADER_VALUE` must be set for header checks. For a Seerr sender that signs requests, `WEBHOOK_SHARED_SECRET` additionally requires an `X-Jellyseerr-Signature` header containing `sha256=<hex HMAC of the raw body>`. The Radarr and Sonarr endpoints check only the shared header.

## Multiple instances

Number each service separately in the order shown under **Seerr → Settings → Services**. The unnumbered URL and key are instance 0. Continue with `_1`, `_2` and so on without gaps. Match the order again after changing services in Seerr.

```dotenv
RADARR_URL_1=http://radarr-4k:7878
RADARR_API_KEY_1=<second-radarr-key>
SONARR_URL_1=http://sonarr-4k:8989
SONARR_API_KEY_1=<second-sonarr-key>
SONARR_HTTP_TIMEOUT_1=60
```

If both standard and 4K copies exist, include `standard` or `4k` in the original report. Configure alternative terms with `QUALITY_STANDARD_KEYWORDS` and `QUALITY_4K_KEYWORDS`. Ambiguous reports stay open. A comment alone does not trigger the issue webhooks above.

Live import matching uses local movie or episode identifiers. These can overlap across instances. Avoid simultaneous replacements with overlapping IDs. Automatic recovery skips ambiguous multi-instance histories after a restart.

## Rules and notifications

| Setting | Effect |
| --- | --- |
| `ISSUE_TYPES` | Accept a comma-separated list of Seerr types. Video is 1, Audio 2, Subtitles 3 and Other 4. |
| `ISSUE_TYPE_AS_BUCKET` | Use the issue type for matching. Other requests a search only. Set to `false` for keyword matching. |
| `SEARCH_ONLY` | Keep existing files and skip blocklisting and queue cleanup. Quality profiles can prevent an upgrade. |
| `BLOCKLIST_ON_REPLACE` | Try to block the original release using download history. Another upload of the same content may still match. |
| `CLEANUP_QUEUE` | Cancel and blocklist unambiguous matching downloads during replacement. Shared downloads are skipped. |
| `CONFIRM_REPLACEMENT_IMPORT` | Wait for the relevant import webhook before closing a replacement issue. Search-only and successful Bazarr actions finish at request time. |
| `SEERR_CLOSE_ISSUES`, `SEERR_COMMENT_ON_ACTION` | Control automatic closure and comments independently. Both default to `true`. |
| `REMEDIARR_ISSUE_COOLDOWN_SEC` | Limit repeated actions on the same issue. Defaults to 90 seconds. |

In keyword mode, each list replaces its defaults. Only wrong-title phrases are specific to movies or TV. The remaining groups match phrases from either list. If no phrase matches, Remediarr can suggest keywords in a Seerr comment.

```dotenv
MOVIE_VIDEO_KEYWORDS="bad video,black screen,fake,bad quality"
TV_AUDIO_KEYWORDS="no audio,no sound,wrong language"
TV_WRONG_KEYWORDS="wrong episode,incorrect show"
```

**Subtitles.** Set `BAZARR_URL` and `BAZARR_API_KEY` to try Bazarr first. Movie searches use the first language in `BAZARR_SUBTITLE_LANGUAGES` (default `en`). `BAZARR_FORCE_REDOWNLOAD=true` allows deletion of existing movie subtitles in that language. TV reports trigger Bazarr's wanted series subtitle search. If Bazarr cannot handle a report, standard replacement may remove the video file.

**Notifications.** Set `GOTIFY_URL` and `GOTIFY_TOKEN` for Gotify. `GOTIFY_PRIORITY` defaults to 5. Separate multiple `APPRISE_URLS` destinations with a semicolon. Set `DISABLE_STARTUP_NOTIFICATION=true` to suppress the startup health summary. See the [environment reference](../.env.example) for message templates and other options.

## Troubleshooting

| Symptom | Check |
| --- | --- |
| Too many sign-in attempts | After five failed password checks, wait one minute before trying again. |
| Forgotten password | Stop the service and use [password reset](web-ui.md#change-or-reset-your-password) with the existing data directory. |
| HTTPS connection fails | Verify the hostname, certificate chain and [private CA file](#https-connections) from the Remediarr host. |
| No reports appear | Test the webhook from Seerr. Inside a container, `localhost` refers to that container. Only new notifications enter the dashboard. |
| Webhook returns 401 | Compare the full header value, including any `Bearer ` prefix. Check whether Seerr signing is enabled. |
| Webhook returns 503 | Complete the primary connections, check data-directory permissions and review outstanding reports if all 200 slots are active. |
| Missing media or unconfigured instance | Compare TMDB or TVDB IDs, the selected season and episode, and the [service order](#multiple-instances). |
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

The three [webhook endpoints](#webhooks) accept `POST` requests.
