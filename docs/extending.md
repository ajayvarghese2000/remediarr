# Extending Remediarr

Keep feature code inside the application. The existing webhook handlers own searches and media operations. Browser views only request actions from the authenticated API.

## Where to make a change

| Responsibility | Module |
| --- | --- |
| Application startup and optional UI registration | `app/main.py`, `app/config.py` |
| Incoming notifications, authentication and normalisation | `app/webhooks/router.py`, `app/webhooks/seerr_payload.py` |
| Quality phrases in reports and replies | `app/webhooks/quality.py` |
| Matching, replacement and episode groups | `app/webhooks/handlers.py`, `app/webhooks/copies.py`, `app/webhooks/episode_groups.py` |
| Connection metadata, read-only probes and TLS | `app/web/services.py`, `app/services/http_client.py` |
| Validation, saved settings and runtime updates | `app/web/settings.py` |
| Authenticated integration endpoints | `app/web/integrations.py` |
| Seerr discovery, connection records and per-service IDs | `app/web/discovery.py`, `app/web/instances.py`, `app/services/arr_instances.py` |
| Callback settings, credential generation and sequential setup | `app/web/webhooks.py` |
| Remote webhook inspection, testing and creation | `app/web/provision.py` |
| Review policy, transitions and reconciliation | `app/web/policy.py`, `activity.py`, `recovery.py` |
| Durable file writes and missing-file search intents | `app/services/storage.py`, `search_journal.py` |
| Administrator account and sessions | `app/web/accounts.py`, `app/web/auth.py` |
| Setup wizard, account forms and API client | `app/web/static/account.js`, `session.js` |
| Admin API and static mount | `app/web/router.py` |
| Navigation, events and shared browser state | `app/web/static/dashboard.js`, `ui.js` |
| Page modules | `overview.js`, `reports.js`, `connections.js`, `instances.js`, `rules.js`, `webhooks.js` |

## Add a service

The `SERVICES` registry is the allowlist for the management API. The browser derives the connection cards, default ports and descriptions from it. Each entry is a frozen `Provider`. Implement the service client in `app/services/` and provide a synchronous `configure_primary(url, key)` adapter that updates its primary client. Add the matching uppercase `_URL` and `_API_KEY` fields to `Settings`. Use a lowercase identifier as the registry key.

For example, a hypothetical optional service with an X-Api-Key status endpoint could register the following entry.

```python
"catalogue": Provider(
    name="Catalogue",
    port=9020,
    description="Library metadata",
    endpoint="/api/status",
    configure=catalogue.configure_primary,
    inspect_response=catalogue.inspect_status,
    optional=True,
),
```

The inspection callback receives parsed JSON. Validate the provider identity and return the version string or `None`. Raise `ValueError` for an unexpected response. Probes never follow redirects or expose response bodies. Add mock responses to `tests/test_web_services.py`. Verify that testing an unsaved address leaves the running client and stored settings unchanged. Use `service_client()` from `app/services/http_client.py` so normal requests and tests share the same certificate verification settings.

## Extend discovery or webhook setup

Use the pair `(service, Seerr server ID)` as the identity everywhere. A display name or list position can change. The dashboard uses keys such as `sonarr/3`. Environment configuration maps the primary server to ID 0 and reads numbered URLs until the first gap.

- For another multi-instance service, register the client in `instances.MANAGERS` and extend the allowed service types and `isManager` in `instances.js`. Keep provider-specific Seerr fields in `discovery.py`. Return public connection data only, re-read credentials during import and test the full selection before persisting changes. Never reuse a saved key for a changed address.
- Keep remote API calls in `provision.py`. A read-only check must not send a test. For creation, accept only a known empty configuration, test the callback, read settings again immediately before saving, then verify the saved result. Preserve disabled, custom and competing connections. The Seerr template fingerprint covers its canonical default JSON. Test upstream changes against a known default fixture before accepting another fingerprint.
- The coordinator serialises setup and checks enabled services one at a time. Release `runtime.lock` before remote tests so callbacks can reach the application. Authenticate test notifications and return before normal processing. Keep API keys, webhook credentials and upstream response bodies out of status messages. Only the explicit authenticated reveal action returns a generated webhook value.
- Use mock transports in `tests/test_web_instances.py` and `tests/test_web_provision.py`. Cover duplicate IDs, masked keys, changed settings during a test, rejected authentication, unexpected response bodies and read-back failures. Verify that repeat setup leaves existing senders untouched.

## Add a page or command

1. Export a view function from a module under `app/web/static/`. It should render from the current state and escape untrusted strings with `esc` from `ui.js`.
2. Import the function into `dashboard.js` and add an entry to `pages`. That registry drives navigation, titles and hash routing. Use an existing group or supply a new group name. Add a path in `icons.js` if needed. Use the shared CSS variables and components.
3. Use a button with `data-action` and handle the event through the delegated dispatcher. Use the shared `api` helper for same-origin requests. Dashboard writes require `X-Remediarr: 1`. The browser sends the HttpOnly session cookie automatically. Keep credentials out of URLs, rendered markup and browser storage.
4. Put new management endpoints on `api` in `app/web/router.py` so they inherit the session check. Validate inputs with a narrow Pydantic model. Return explicit public fields. Hold `runtime.lock` while changing settings or processing a report. Keep outbound network checks bounded.
5. Add a view test to `tests/web-ui.test.mjs` and an authenticated endpoint test to `tests/test_web_ui.py`. No bundler is needed.

## Add a replacement rule

Declare the environment field in `Settings`, its validated UI value in `Rules`, and the two bindings in `rules()` and `apply_rules()`. Add the browser control in `rules.js`. Keep the current default for installations that never enable the feature. Include all inputs that can change the approved action in `inspect_report`'s revision. Test a policy change between display and approval.

Use the verified Seerr issue as the source for media identity. A review ID identifies a server-side snapshot. Never take a deletion target from an approval request. Store an intent before removing media. Mark a search accepted only when its command succeeds. Reconciliation can verify imports and retry missing-file searches through separate paths. Neither path may repeat a destructive action.

Scope pending imports by service and instance before matching a local movie or episode. Include all selected instances in the saved review and restart checks. For a report covering both libraries, test each import order, a duplicate first import and a restart between imports. A numbered callback for a different library must never complete an issue, even with identical local IDs. For grouped replacements, pending keys identify a specific series, season and episode. An issue finishes only after the final outstanding key is confirmed. Retain other reports sharing a key. If changing the pending representation, update persistence and restart tests in the same change.

## Run checks

Run the following commands from the repository root. Tests use fake responses and temporary data. Use a clean checkout without real credentials.

```sh
python -m pip install -r requirements-dev.txt
python -m pytest -q
ruff check --select F app tests
vulture app tests vulture_whitelist.py --exclude app/config.py
node --test tests/web-ui.test.mjs
```

The view tests use Node 22.12 or later. Running the application needs Python only. Use a disposable data directory and a simulated media manager for manual testing. Verify both enabled and disabled startup, an empty activity list, a stale review, a duplicate delivery, and an interrupted search.

The search-only policy, webhook compatibility, issue filters and recovery design were informed by [Seerr-Issues](https://github.com/constructorfleet/seerr-issues). Implementation uses Remediarr's existing Python services and handlers.
