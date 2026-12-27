# Set up Remediarr

Choose the [Python setup](README.md#quick-start) for a desktop installation, [Docker Compose](docs/operations.md#docker-compose) for a server, or the [headless service](docs/operations.md#headless-setup) for automatic processing without the dashboard. The steps below use the dashboard.

## 1. Create your account

Open [the local dashboard](http://127.0.0.1:8189/ui/) or your server's dashboard address. Choose an administrator username and confirm your password. A remote installation also asks for the [setup code](docs/operations.md#docker-compose). Select **Remember me** on a private device to stay signed in for up to 30 days.

The account is required. You can skip any of the services, finish the wizard and return to **Connections** later.

## 2. Connect the services

| Service | Where to look | When to connect it |
| --- | --- | --- |
| Seerr or Jellyseerr | Settings → General | All reports |
| Radarr | Settings → General → Security | Movies |
| Sonarr | Settings → General → Security | TV |
| Bazarr | Settings → General | Optional subtitle searches |

Use separate credentials for your dashboard account, API keys and [webhooks](docs/operations.md#webhooks).

1. Select a service in the wizard or under **Connections**. Enter its base URL and API key. Use the address reachable from the Remediarr host. Examples include `http://127.0.0.1:5055` on the same machine, `http://seerr:5055` on a shared Docker network or `https://media.example.org/seerr` behind a proxy.
2. Choose **Test connection**. You can correct and retest the values without saving them. For private HTTPS certificates, see [HTTPS connections](docs/operations.md#https-connections).
3. Choose **Save** when ready. Repeat for Seerr and at least one media manager. To check a saved connection later, select **Test** on its card.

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
