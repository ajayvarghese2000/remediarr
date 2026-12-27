/**
 * @brief Service status, recent reports and issue breakdown.
 */

import { icon } from "./icons.js";
import { checks, data } from "./ui.js";
import { rows } from "./reports.js";
import { serviceCard } from "./connections.js";

const RECENT_REPORTS = 6;
const ISSUE_COLOURS =
{
    Video:     "#b69bff",
    Audio:     "#72d7ce",
    Subtitles: "#ffbd89",
    Other:     "#6f7894"
};

const RULE_LABELS =
{
    review:         "Review reports",
    search_only:    "Search only",
    blocklist:      "Blocklist release",
    confirm_import: "Confirm import",
    close:          "Close issues"
};

/**
 * @brief Select the next action from the outstanding reports and service checks.
 * @return {string} Overview banner.
 */
function banner()
{
    const queue = data.activity.filter(row => row.status === "review").length;
    const failed = Object.values(checks).filter(result => !result.ok).length;
    const pending = data.activity.filter(row => row.status === "waiting").length;

    let mode = data.rules.review ? "Manual review" : "Automatic";
    let title = "You're all caught up";
    let next = "activity";
    let action = "View activity";

    if (data.rules.search_only)
    {
        mode += " · Search only";
    }

    if (!data.ready)
    {
        title = "Connect your services";
        next = "services";
        action = "Set up connections";
    }
    else if (queue)
    {
        title = queue === 1 ? "1 report needs review" : `${queue} reports need review`;
        next = "review";
        action = "Review reports";
    }
    else if (failed)
    {
        title = failed === 1 ? "1 service is offline" : `${failed} services are offline`;
        next = "services";
        action = "Check connections";
    }
    else if (pending)
    {
        title = pending === 1 ? "1 import pending" : `${pending} imports pending`;
    }
    else if (!data.activity.length)
    {
        title = "Ready for reports";
        next = "webhooks";
        action = "Set up webhooks";
    }

    return `<section class="hero">
        <a href="#rules" class="mode">${icon(data.rules.review ? "shield" : "activity", 16)}${mode} ${icon("chevron", 13)}</a>
        <h2>${title}</h2>
        <a class="primary btn" href="#${next}">${action} ${icon("arrow", 17)}</a>
    </section>`;
}

/**
 * @brief Show setup instructions until the first report arrives.
 * @return {string} Overview page.
 */
export function overview()
{
    const recent = data.activity.slice(0, RECENT_REPORTS);
    const services = Object.keys(data.services).map(serviceCard);

    return `${banner()}
        <section class="service-grid">${services.join("")}</section>
        <div class="columns">
            <section class="panel">
                <div class="panel-heading">
                    <h2>Recent activity</h2>
                    <a href="#activity">View all ${icon("arrow", 15)}</a>
                </div>
                ${recent.length ? rows(recent, true) : gettingStarted()}
            </section>
            <section class="panel breakdown">
                ${recent.length ? breakdown() : policy()}
            </section>
        </div>`;
}

/**
 * @brief Mark the service setup step once the required connections are saved.
 * @return {string} Setup checklist.
 */
function gettingStarted()
{
    const steps =
    [
        ["services", "Connect Seerr and a media manager", "Use Radarr for movies, Sonarr for TV, or both."],
        ["rules", "Choose your replacement rules", "Decide which issues need your approval."],
        ["webhooks", "Send reports to Remediarr", "Check webhook status and set up any missing connections."]
    ];

    let links = "";
    for (const [index, [key, title, hint]] of steps.entries())
    {
        const connected = ["ready", "created"].includes(data.hooks?.seerr?.status);
        const done = (key === "services" && data.ready) || (key === "webhooks" && connected);

        links += `<a href="#${key}">
            <span class="step ${done ? "done" : ""}">${done ? icon("check", 16) : index + 1}</span>
            <span><strong>${title}</strong><small>${hint}</small></span>
            ${icon("chevron", 16)}
        </a>`;
    }

    return `<div class="onboard"><p>Your first report will appear here. To get started, follow these steps.</p>${links}</div>`;
}

/**
 * @brief Show which replacement rules are enabled.
 * @return {string} Rule summary.
 */
function policy()
{
    let summary = "";

    for (const [key, name] of Object.entries(RULE_LABELS))
    {
        const enabled = data.rules[key];
        summary += `<div>${name}<b class="${enabled ? "enabled" : ""}">${enabled ? "On" : "Off"}</b></div>`;
    }

    return `<div class="panel-heading"><h2>Current rules</h2><a href="#rules">Edit ${icon("arrow", 15)}</a></div>
        <div class="summary">${summary}</div>`;
}

/**
 * @brief Count reports by issue type and plot each share of the total.
 * @return {string} Breakdown chart and legend.
 */
function breakdown()
{
    const total = data.activity.length;
    const counts = {};

    for (const row of data.activity)
    {
        const group = Object.hasOwn(ISSUE_COLOURS, row.category) ? row.category : "Other";
        counts[group] = (counts[group] || 0) + 1;
    }

    let offset = 0;
    let arcs = "";
    let legend = "";

    for (const [name, colour] of Object.entries(ISSUE_COLOURS))
    {
        const count = counts[name] || 0;

        if (count)
        {
            // Reserve 4% of each segment for the gap between colours.
            const fraction = 100 * count / total;
            const length = count === total ? 100 : fraction * 0.96;

            arcs += `<circle cx="80" cy="80" r="69" stroke="${colour}" pathLength="100"
                stroke-dasharray="${length} 100" stroke-dashoffset="-${offset}" />`;
            offset += fraction;
        }

        legend += `<div>
            <svg width="10" height="10"><circle cx="5" cy="5" r="4.5" fill="${colour}"/></svg>
            ${name}<b>${count}</b>
        </div>`;
    }

    return `<div class="panel-heading"><h2>Issue breakdown</h2></div>
        <div class="ring">
            <svg viewBox="0 0 160 160" fill="none" stroke-width="13" aria-hidden="true">${arcs}</svg>
            <div><strong>${total}</strong><small>${total === 1 ? "Report" : "Reports"}</small></div>
        </div>
        <div class="legend">${legend}</div>`;
}
