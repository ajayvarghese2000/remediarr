# Set up Remediarr

Choose the [Python setup](README.md#quick-start) for a desktop installation, [Docker Compose](docs/operations.md#docker-compose) for a server, or the [headless service](docs/operations.md#headless-setup) for automatic processing without the dashboard. The steps below use the dashboard.

## 1. Create your account

Open [the local dashboard](http://127.0.0.1:8189/ui/) or your server's dashboard address. Choose an administrator username and confirm your password. A remote installation also asks for the [setup code](docs/operations.md#docker-compose). Select **Remember me** on a private device to stay signed in for up to 30 days.

The account is required. You can skip the callback and service steps, finish the wizard and come back later.

## 2. Choose a callback address

**Remediarr URL** is the base address **Seerr, Radarr and Sonarr use to reach Remediarr**. Leave off `/ui/` and `/webhook/...`. Use `http://127.0.0.1:8189` only if every sender runs on the same host outside a separate container network. For other setups, see [LAN access](docs/web-ui.md#allow-connections-from-other-machines) or [Docker Compose](docs/operations.md#docker-compose).

- For a **new installation**, confirm the address, leave **Set up missing webhooks automatically** enabled and select **Save and continue**. Remediarr will check each service as you connect it.
- For an **existing installation**, choose **Skip for now** to keep your current authentication unchanged. When you're ready, open **Webhooks** and follow the [upgrade steps](docs/web-ui.md#existing-deployments).

> [!IMPORTANT]
> Saving the address enables header authentication even if automatic setup is off. Any existing sender must supply the header. Remediarr leaves existing webhook configurations alone.

## 3. Connect the services

| Service | Where to find its API key | When to connect it |
| --- | --- | --- |
| Seerr or Jellyseerr | Settings → General | All reports |
| Radarr | Settings → General → Security | Movies |
| Sonarr | Settings → General → Security | TV |
| Bazarr | Settings → General | Optional subtitle searches on the primary libraries |

1. Open **Seerr** in the wizard or under **Connections**. Enter the base URL reachable **from Remediarr**, such as `http://seerr:5055` on a shared Docker network or `https://media.example.org/seerr` behind a proxy. Enter the API key, select **Test connection** and then **Save**. Testing leaves the draft unsaved. For private certificates, see [HTTPS connections](docs/operations.md#https-connections).
2. Saving Seerr opens a list of the Radarr and Sonarr instances it can find. Check their names, Seerr IDs, quality and addresses. If Seerr hides a key or you change a URL, enter the key for that address. Choose **Test and import selected**. Remediarr saves the selection only after every selected server passes its test. Existing entries stay as they are. Use **Find in Seerr** to refresh the list later.
3. For manual setup, choose **Add Radarr** or **Add Sonarr**. Enter the name, [Seerr server ID and quality](docs/operations.md#multiple-instances), URL and API key. Test and save each one. You need at least one enabled media manager. Select **Continue** and **Open dashboard** when ready.

## 4. Test a report without removing media

1. In **Rules**, enable **Require manual approval**, **Search only** and **Use Seerr issue type**. Check that **Video** is selected and choose **Save changes**.
2. In **Webhooks**, save the callback address if you skipped it. Choose **Check status** to inspect the saved connections. **Set up missing** can test and create absent webhooks. If you see **Check manually**, check the sender's settings against the [event and header guide](docs/operations.md#webhooks). Test notifications leave the review queue empty.
3. Report a **Video** issue on a test movie or a specific episode in Seerr. Try “The HD copy freezes after the opening credits.”
4. Open **Review queue** and verify the title, server ID and action. Choose **Dismiss** to finish without starting a search. Dismissal leaves the issue open, so close the test issue in Seerr when finished.

To test [HD and 4K routing](docs/operations.md#routing-an-issue), report a title that exists in two libraries and write “Both versions freeze after the opening credits.” Verify that the review names both servers, then dismiss the report.

## 5. Choose how to handle real reports

**Search only** preserves existing files. Approving a report in this mode still sends a real search request. Your media manager's quality profile determines whether a new release qualifies.

**Replacement** can remove the existing file before a new copy is found. Leave manual approval enabled until you have checked the [processing rules](docs/web-ui.md#processing-rules) and confirmed the correct library is selected.

To track replacements through to import, enable **Wait for an import** in **Rules** and check **Webhooks** for each server. Use **Activity** to follow progress. When both versions need replacing, Remediarr waits for both imports before closing the issue.

## If a report is missing

Check `GET /health/detailed` on the Remediarr host. A successful HTTP response can still report a degraded service. Check the Seerr connection separately in **Connections**. Older Seerr issues do not appear automatically. See [troubleshooting](docs/operations.md#troubleshooting) for webhook errors and pending imports.
