<h1 align="center">
  <img src="app/web/static/mark.svg" alt="" width="32" height="32">
  Remediarr
</h1>

<p align="center">
  <strong>Turn Seerr reports into replacement searches for movies and TV episodes.</strong>
</p>

<p align="center">
  <a href="#quick-start">Quick start</a> ·
  <a href="#setup-wizard">Setup wizard</a> ·
  <a href="#your-first-report">Your first report</a> ·
  <a href="docs/web-ui.md">Web UI</a> ·
  <a href="docs/operations.md#docker-compose">Docker</a> ·
  <a href="docs/operations.md">Configuration</a> ·
  <a href="#contributing">Contributing</a>
</p>

[![Remediarr dashboard with two reports awaiting review, service connections, recent activity and a breakdown by issue type](docs/images/overview.jpg)](docs/images/overview.jpg)

When a movie turns out to be a trailer or an episode has no sound, viewers can flag it in **Seerr** or **Jellyseerr**. Remediarr finds the affected movie in **Radarr** or episode in **Sonarr**. Review each report in the dashboard or let your rules handle it automatically.

## Quick start

From the repository root, run these commands with Python 3.11 or 3.12. On Linux and macOS, use `python3` if needed.

```powershell
python -m pip install -r requirements.txt
python -m app.web
```

Open [http://127.0.0.1:8189/ui/](http://127.0.0.1:8189/ui/) to start the [setup wizard](#setup-wizard). Keep the terminal open while Remediarr runs. Next time, run `python -m app.web` from the same folder.

If Seerr runs on another machine or in a container, see [LAN access](docs/web-ui.md#allow-connections-from-other-machines) or [Docker Compose](docs/operations.md#docker-compose). For automatic processing without the dashboard, follow the [headless setup guide](docs/operations.md#headless-setup).

## Setup wizard

**Connect Seerr once and Remediarr automatically discovers your Radarr and Sonarr instances.** In this example, one Seerr API key connects two Radarr and two Sonarr servers with separate HD and 4K libraries.

### 1. Create your account and confirm the server URL

Choose an administrator username and a password of at least 12 characters. Remote setup also asks for the [setup code](docs/web-ui.md#set-up-the-administrator). Once you have an account, you can skip the remaining steps and return to them later.

Enter the **Remediarr URL** that Seerr, Radarr and Sonarr can reach. Leave off `/ui/` and `/webhook/`. For a new installation, leave **Set up missing webhooks automatically** on and select **Save and continue**.

> [!IMPORTANT]
> Already using webhooks? Choose **Skip for now** and [check the upgrade steps](docs/web-ui.md#existing-deployments). Saving the URL enables header authentication even if automatic setup is off. Remediarr leaves existing webhooks unchanged.

| Create your admin account | Confirm the Remediarr URL |
| :---: | :---: |
| [![First-run account screen with a username and masked password](docs/images/setup/account.png)](docs/images/setup/account.png) | [![HTTPS callback address with automatic webhook setup enabled](docs/images/setup/server.png)](docs/images/setup/server.png) |

### 2. Connect Seerr

Choose **Seerr** and enter its URL and API key. You'll find the key in Seerr under **Settings → General**. Select **Test connection**. Once the test succeeds, choose **Save**.

| Choose Seerr | Test the connection before saving |
| :---: | :---: |
| [![Connections step showing Seerr and the optional Bazarr service](docs/images/setup/connections.png)](docs/images/setup/connections.png) | [![Successful Seerr connection test with a masked API key and the Save button](docs/images/setup/seerr-test.png)](docs/images/setup/seerr-test.png) |

### 3. Import your Radarr and Sonarr servers

The list opens automatically with each server's name, address, Seerr ID and quality. Remediarr uses the API keys from Seerr when available. If Seerr hides a key or you change an address, enter the key for that server.

Tick the servers you want and choose **Test and import selected**. Remediarr saves the selection only once every server passes its test.

| Found automatically in Seerr | All four servers connected |
| :---: | :---: |
| [![Two Radarr and two Sonarr instances discovered in Seerr with all four API keys available](docs/images/setup/discovery.png)](docs/images/setup/discovery.png) | [![Cinema, Cinema UHD, Series and Series UHD saved with their HD and 4K settings](docs/images/setup/imported.png)](docs/images/setup/imported.png) |

Select **Continue**, check the summary and choose **Open dashboard**. To add another server later, go to **Connections → Find in Seerr** or [add it manually](SETUP.md#3-connect-the-services).

<details>
<summary><strong>View the full selection and setup summary</strong></summary>

Each selected server shows its address and whether Remediarr can use the key from Seerr.

<a href="docs/images/setup/selection.png"><img src="docs/images/setup/selection.png" width="460" alt="All four servers selected with addresses filled in and API keys supplied by Seerr"></a>

The final screen lists your saved connections, approval settings and webhook status.

<a href="docs/images/setup/finish.png"><img src="docs/images/setup/finish.png" width="520" alt="Setup summary with all four media servers, manual approval enabled and the Seerr webhook ready"></a>

</details>

With automatic setup enabled, Remediarr tests and creates a missing Seerr webhook. Turn on **Rules → Wait for an import** to include [import webhooks](docs/operations.md#webhooks) for each Radarr and Sonarr server.

## Your first report

1. In **Rules**, enable **Require manual approval**, **Search only** and **Use Seerr issue type**. Make sure **Video** is selected and choose **Save changes**.
2. In **Webhooks**, choose **Check status**. [Review any existing webhooks](docs/operations.md#webhooks) in the sending service.
3. Report a **Video** problem on a movie or episode in Seerr. If you have two copies, specify which one, for example “The 4K copy freezes at 02:15.”
4. Open **Review queue** and check the title, library and proposed action. Choose **Dismiss** to finish the test without starting a search or changing any files. The issue stays open in Seerr.

If a report leaves the version unclear, Remediarr can [ask in Seerr](docs/operations.md#routing-an-issue). Viewers can reply “It's the 4K one that's broken” or “Both versions have no sound.” Choosing **Both** targets the HD and 4K libraries separately.

> [!WARNING]
> **Replacement can delete the current file before a new copy is available.** Approving a report with **Search only** enabled keeps the existing file and starts a real search. Radarr or Sonarr may skip results that don't qualify as an upgrade.

The sample report below shows **replacement mode** with **Search only** off. Both copies of *Interstellar* were reported, so the review shows the two affected Radarr libraries.

<a href="docs/images/approval.jpg"><img src="docs/images/approval.jpg" width="480" alt="Reviewing the HD and 4K copies of Interstellar before approving or dismissing a replacement"></a>

## Replacement rules

| What you want to do | What to choose in Rules |
| --- | --- |
| Review requests before changing files | Enable **Require manual approval**. Fresh, unconfigured web installs start this way. |
| Identify a fake or poor-quality release | Use the **Video** issue type, or switch to keyword matching and add `fake` and `bad quality` to Video. |
| Avoid downloading the same release again | Enable **Blocklist bad releases** in replacement mode. Remediarr needs a matching entry in download history. |
| Keep the issue open until a replacement arrives | Enable **Wait for an import** and configure [import webhooks](docs/operations.md#webhooks) on each media manager. For **Both**, the issue stays open until both libraries confirm every tracked import. |
| Keep Other reports open for investigation | Enable **Leave Other reports open**. By default Remediarr runs a search and keeps the existing file. |
| Prevent a second report from replacing the same copy | Set **Replacement cooldown** in seconds. The default is 30 minutes per library. |
| Try a subtitle fix first | Connect **Bazarr** for the primary libraries (ID 0). If Bazarr fails there, Remediarr can fall back to replacing the video. |

## Track the result

**Activity** records new reports as they arrive. **Handled** means the action ran. **Imported** means Remediarr confirmed a replacement. If a webhook was missed, use **Check imports** to compare pending reports with recent library history.

[![Activity for movies and TV, showing reports that need review, are waiting for import, have imported or were handled](docs/images/activity.jpg)](docs/images/activity.jpg)

## Documentation

| Guide | Covers |
| --- | --- |
| [First installation](SETUP.md) | Finding API keys, connecting services and testing without deleting media |
| [Web UI](docs/web-ui.md) | Local startup, admin access, rules, saved settings and [starting over](docs/web-ui.md#start-over-on-windows) |
| [Server setup](docs/operations.md) | Docker Compose, headless operation, webhook authentication, multiple libraries and notifications |
| [Environment settings](.env.example) | Deployment defaults, keyword lists and message templates |
| [Troubleshooting](docs/operations.md#troubleshooting) | Missing reports, failed connections and issues that stay open |

## Contributing

The dashboard runs inside Remediarr's FastAPI application. The [contributor guide](docs/extending.md) explains how to register a service, add a page, extend a replacement rule and run the tests.

Start feature branches from `main` and target **`main`** when opening a pull request against this fork. Include tests for changes in behaviour and update [.env.example](.env.example) for new settings. Remediarr is under active development. Check the [release notes](https://github.com/ajayvarghese2000/remediarr/releases) before upgrading.

[Original Remediarr project](https://github.com/sbcrumb/remediarr) · [Sponsor SBCrumb](https://github.com/sponsors/sbcrumb) · [Other ways to support Remediarr](FUNDING.yml)
