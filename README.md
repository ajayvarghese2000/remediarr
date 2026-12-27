<h1 align="center">
  <img src="app/web/static/mark.svg" alt="" width="32" height="32">
  Remediarr
</h1>

<p align="center">
  <strong>Turn Seerr reports into replacement searches for movies and TV episodes.</strong>
</p>

<p align="center">
  <a href="#quick-start">Quick start</a> ·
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

Open [http://127.0.0.1:8189/ui/](http://127.0.0.1:8189/ui/) and create your administrator username and password. You can connect your library in the setup wizard or skip ahead and use **Connections** later.

Keep the terminal open while Remediarr runs. Next time, run `python -m app.web`. If Seerr runs on another machine or in a container, see [LAN access](docs/web-ui.md#allow-connections-from-other-machines) or [Docker Compose](docs/operations.md#docker-compose).

For automatic processing without the dashboard, follow the [headless setup guide](docs/operations.md#headless-setup).

## Your first report

1. In the wizard or **Webhooks**, confirm the **Remediarr URL** that Seerr can reach. Leave **Set up missing webhooks automatically** on to create missing connections. Saving enables webhook authentication. If you already have webhooks, [check the upgrade steps](docs/web-ui.md#existing-deployments) first.
2. Test and save **Seerr**. Remediarr lists the Radarr and Sonarr servers it finds. Select the ones you want and choose **Test and import selected**, or [add them manually](SETUP.md#3-connect-the-services). You can connect separate HD and 4K servers.
3. In **Rules**, enable **Require manual approval**, **Search only** and **Use Seerr issue type** while testing. In **Webhooks**, choose **Check status**. [Review any existing webhooks](docs/operations.md#webhooks) in the sending service.
4. Report a **Video** problem in Seerr. If you have two copies, specify the affected one, for example “Movie X freezes at 02:15 on 4K.” Check the selected libraries in **Review queue**. **Dismiss** leaves the issue open in Seerr without changing any files.

If a report leaves the version unclear, Remediarr can [ask in Seerr](docs/operations.md#routing-an-issue). Viewers can reply “It's the 4K one that's broken” or “Both versions have no sound.” Choosing **Both** targets the HD and 4K libraries separately.

| Test a connection | Review a report |
| :---: | :---: |
| [![Seerr connection test with a successful response and a hidden API key](docs/images/connection.jpg)](docs/images/connection.jpg) | [![Report for both HD and 4K copies of Interstellar with the two affected Radarr libraries shown before approval.](docs/images/approval.jpg)](docs/images/approval.jpg) |

*Screenshots use sample reports. The approval example shows replacement mode with Search only switched off.*

> [!WARNING]
> **Replacement can delete the current file before a new copy is available.** Search only keeps the existing file, but Radarr or Sonarr may skip the search result if it does not qualify as an upgrade.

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
