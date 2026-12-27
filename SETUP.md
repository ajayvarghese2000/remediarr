# Set up Remediarr

Choose the [Python setup](README.md#quick-start) for a desktop installation, [Docker Compose](docs/operations.md#docker-compose) for a server, or the [headless service](docs/operations.md#headless-setup) for automatic processing without the dashboard. The steps below use the dashboard.

## 1. Find the API keys

| Service | Where to look | When to connect it |
| --- | --- | --- |
| Seerr or Jellyseerr | Settings → General | All installations |
| Radarr | Settings → General → Security | Movies |
| Sonarr | Settings → General → Security | TV |
| Bazarr | Settings → General | Optional subtitle searches |

Treat API keys as passwords. The dashboard's admin token and your [webhook credential](docs/operations.md#webhooks) serve different purposes. Use separate values for each.

## 2. Connect the services

Open **Connections** in Remediarr. Enter the base URL and API key for Seerr and each media manager. Select **Test connection**, then **Save**. A successful test alone leaves your saved settings unchanged.

Use a URL that the Remediarr process can reach. If everything runs directly on the same computer, a typical Seerr address is `http://127.0.0.1:5055`. On a shared Compose network it might be `http://seerr:5055`. Inside a container, `localhost` points back to that container.

## 3. Run a test without removing media

1. In **Rules**, enable **Require manual approval**, **Search only** and **Use Seerr issue type**. Check that **Video** is selected and choose **Save changes**.
2. In **Webhooks**, copy the Seerr endpoint. Both Seerr and Jellyseerr use `/webhook/jellyseerr`.
3. In Seerr, open **Settings → Notifications → Webhooks**. Use the copied URL, the **POST** method and the default payload. Select **Issue Reported** and leave comment notifications off. If you configured a webhook header, [set it on each sender](docs/operations.md#webhooks).
4. Send a test notification and save the webhook. Test events check routing and authentication. They do not appear in the review queue.
5. Report a **Video** issue on a test movie or a specific episode in Seerr. Try “The video freezes after the opening credits.”
6. Open **Review queue** and verify the title and action. Choose **Dismiss** to end the test without starting a search. Dismissal leaves the issue open, so close the test issue in Seerr when finished.

## 4. Choose how to handle real reports

**Search only** preserves existing files. Approving a report in this mode still sends a real search request. Your media manager's quality profile determines whether a new release qualifies.

**Replacement** can remove the existing file before a new copy is found. Leave manual approval enabled until you have checked the [processing rules](docs/web-ui.md#processing-rules) and confirmed the correct library is selected. For standard and 4K copies, see [multiple instances](docs/operations.md#multiple-instances).

To track a replacement through to import, configure On Import and On Upgrade on each media manager, then enable **Wait for an import**. Use **Activity** to follow progress.

## If a report is missing

Check `GET /health/detailed` on the Remediarr host. A successful HTTP response can still report a degraded service. Check the Seerr connection separately in **Connections**. Older Seerr issues do not appear automatically. See [troubleshooting](docs/operations.md#troubleshooting) for webhook errors and pending imports.
