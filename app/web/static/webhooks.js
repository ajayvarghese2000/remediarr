/**
 * @brief Seerr notifications and import webhook setup.
 */

import { icon, serviceLogo } from "./icons.js";
import { data, esc } from "./ui.js";

const SEERR_TEMPLATE =
{
    notification_type: "{{notification_type}}",
    event: "{{event}}",
    subject: "{{subject}}",
    message: "{{message}}",
    media:
    {
        media_type: "{{media_type}}",
        tmdbId: "{{media_tmdbid}}",
        tvdbId: "{{media_tvdbid}}"
    },
    issue:
    {
        issue_id: "{{issue_id}}",
        issue_type: "{{issue_type}}",
        issue_status: "{{issue_status}}",
        problemSeason: "{{affected_season}}",
        problemEpisode: "{{affected_episode}}"
    },
    comment:
    {
        comment_message: "{{comment_message}}"
    }
};

/**
 * @brief Link a copy button to the displayed text.
 * @param {string} id Target element ID.
 * @param {string} value Webhook URL or JSON payload.
 * @return {string} Text and copy button.
 */
function copyField(id, value)
{
    return `<div class="copy-field">
        <pre id="${id}">${esc(value)}</pre>
        <button class="icon-btn" data-copy="${id}" aria-label="Copy ${id}" title="Copy">${icon("copy", 17)}</button>
    </div>`;
}

/**
 * @brief Build the webhook URLs relative to the dashboard.
 * @return {string} Webhook setup page.
 */
export function webhooks()
{
    const base = new URL("../webhook/", location.href).href;
    const payload = JSON.stringify(SEERR_TEMPLATE, null, 4);
    const header = data.security.header
        ? `Include your configured ${esc(data.security.header)} header on all three webhooks.`
        : "No shared header is configured. Keep these endpoints private. Set WEBHOOK_HEADER_NAME and WEBHOOK_HEADER_VALUE before exposing them to other hosts.";

    let imports = "";
    for (const name of ["radarr", "sonarr"])
    {
        imports += `<div><h3>${esc(data.services[name].name)}</h3>${copyField(name + "-url", base + name)}</div>`;
    }

    return `<div class="stack settings">
        <div class="callout">
            ${icon("shield")}
            <span>${header} ${data.security.signature ? "Seerr must also sign its requests." : ""} Keep webhook credentials separate from your dashboard password and setup code.</span>
        </div>
        <section class="panel">
            <div class="panel-heading">${serviceLogo("seerr")}<h2>Seerr reports</h2></div>
            <div class="stack">
                <p>In Settings → Notifications → Webhooks, choose POST and enable <strong>Issue Reported</strong> and optionally <strong>Issue Reopened</strong>. Keep the default JSON or copy the template below. Use an address reachable from Seerr.</p>
                ${copyField("seerr-url", base + "jellyseerr")}
                <div><h3>JSON payload</h3>${copyField("payload", payload)}</div>
            </div>
        </section>
        <section class="panel">
            <div class="panel-heading"><h2>Import confirmation</h2></div>
            <div class="stack">
                <p>Required when “Wait for an import” is on. In each service, go to Settings → Connect → Add → Webhook. Use POST and select On Import and On Upgrade. Also select On Import Complete in Sonarr if available.</p>
                ${imports}
            </div>
        </section>
    </div>`;
}
