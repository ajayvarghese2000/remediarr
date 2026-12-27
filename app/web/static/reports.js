/**
 * @brief Report filters, review queue and approval controls.
 */

import { icon } from "./icons.js";
import { ago, badge, data, dialog, esc, filters, labels } from "./ui.js";

const PAGE_SIZE = 10;
const MEDIA_TYPES = { movie: "Movies", tv: "TV shows" };

/**
 * @brief Format the affected movie, season or episode.
 * @param {object} row Report from the activity log.
 * @return {string} Media type or episode reference.
 */
function mediaLabel(row)
{
    if (row.media !== "tv")
    {
        return row.media === "movie" ? "Movie" : "Media";
    }

    if (row.season === null)
    {
        return "TV show";
    }

    // Season 0 contains specials. Only S00E00 refers to all seasons.
    if (!row.episode)
    {
        return row.season === 0 ? "All seasons" : `Season ${row.season} · All episodes`;
    }

    const season = String(row.season).padStart(2, "0");
    const episode = String(row.episode).padStart(2, "0");

    return `S${season}E${episode}`;
}

/**
 * @brief List the reports in display order.
 * @param {object[]} items Reports to display.
 * @param {boolean} compact Omit the message on the overview.
 * @return {string} Report rows.
 */
export function rows(items, compact = false)
{
    let html = "";

    for (const row of items)
    {
        const tv = row.media === "tv";
        const message = compact ? "" : `<span class="message">${esc(row.message || row.detail)}</span>`;

        html += `<button class="row" data-row="${esc(row.id)}">
            <span class="tile ${tv ? "tv" : ""}">${icon(tv ? "tv" : "movie", 20)}</span>
            <span class="title">
                <strong>${esc(row.title)}</strong>
                <small>${esc(mediaLabel(row))} <span>·</span> ${esc(row.category)}</small>
            </span>
            ${message}
            ${badge(row.status)}
            <span class="age" data-updated="${esc(row.updated)}">${ago(row.updated)}</span>
            ${icon("chevron", 15)}
        </button>`;
    }

    return `<div class="rows ${compact ? "compact" : ""}">${html}</div>`;
}

/**
 * @brief Filter the activity log before pagination.
 * @return {object[]} Reports matching the current page and filters.
 */
function matching()
{
    const review = location.hash === "#review";
    const term = filters.text.trim().toLowerCase();

    return data.activity.filter(row =>
    {
        if (review && row.status !== "review")
        {
            return false;
        }

        if (filters.status && row.status !== filters.status)
        {
            return false;
        }

        if (filters.media && row.media !== filters.media)
        {
            return false;
        }

        if (!term)
        {
            return true;
        }

        const fields = [row.title, row.category, row.message, "#" + row.issue, mediaLabel(row)];
        return fields.join(" ").toLowerCase().includes(term);
    });
}

/**
 * @brief Distinguish an empty queue from a search with no matches.
 * @return {string} Empty list message and available action.
 */
function emptyList()
{
    if (filters.text || filters.status || filters.media)
    {
        return `<div class="empty">${icon("search", 32)}
            <h2>No matching reports</h2>
            <button class="link" data-action="clear">Clear filters</button>
        </div>`;
    }

    if (location.hash === "#review")
    {
        return `<div class="empty">${icon("review", 32)}
            <h2>No reports to review</h2>
            <p>Reports you need to approve will appear here.</p>
            <a href="#rules">Manage review rules</a>
        </div>`;
    }

    return `<div class="empty">${icon("activity", 32)}
        <h2>No activity yet</h2>
        <p>Remediarr records new reports as they arrive from Seerr.</p>
        <a href="#webhooks">Set up webhooks</a>
    </div>`;
}

/**
 * @brief Limit results to the selected page.
 * @return {string} Current page of reports and navigation buttons.
 */
export function reportList()
{
    const list = matching();

    if (!list.length)
    {
        return emptyList();
    }

    // Approving the last entry can remove a page from the review queue.
    const lastPage = Math.floor((list.length - 1) / PAGE_SIZE);
    const first = Math.min(filters.page, lastPage) * PAGE_SIZE;
    const end = Math.min(first + PAGE_SIZE, list.length);

    return rows(list.slice(first, end)) + `<div class="pagination">
        <span>${first + 1}–${end} of ${list.length}</span>
        <button class="outline" data-action="prev" ${first ? "" : "disabled"}>Previous</button>
        <button class="outline" data-action="next" ${end < list.length ? "" : "disabled"}>Next</button>
    </div>`;
}

/**
 * @brief Keep the active filter selected when the list refreshes.
 * @param {string} name Filter key.
 * @param {object} options Available values and labels.
 * @param {string} label Label for an unrestricted search.
 * @return {string} Filter dropdown.
 */
function selectFilter(name, options, label)
{
    let html = `<option value="">${esc(label)}</option>`;

    for (const [key, title] of Object.entries(options))
    {
        const selected = key === filters[name] ? "selected" : "";
        html += `<option value="${esc(key)}" ${selected}>${esc(title)}</option>`;
    }

    return `<select aria-label="${esc(label)}" data-filter="${esc(name)}">${html}</select>`;
}

/**
 * @brief Show import checks only for pending activity.
 * @return {string} Review queue or activity page.
 */
export function reports()
{
    const review = location.hash === "#review";
    const intro = review
        ? "Review incoming reports before Remediarr acts. Dismissing a report leaves the issue open in Seerr."
        : "The latest 200 reports received by Remediarr. Select a report to see what happened.";

    let checkImports = "";
    if (!review && data.activity.some(row => row.status === "waiting"))
    {
        checkImports = '<button class="outline" data-action="reconcile">Check imports</button>';
    }

    return `<p class="intro">${intro}</p>
        <section class="panel">
            <div class="toolbar">
                ${checkImports}
                <div class="search">${icon("search", 18)}
                    <input type="search" placeholder="Search title, issue or comment" aria-label="Search reports" value="${esc(filters.text)}">
                </div>
                ${selectFilter("media", MEDIA_TYPES, "All media")}
                ${review ? "" : selectFilter("status", labels, "All statuses")}
            </div>
            <div id="results">${reportList()}</div>
        </section>`;
}

/**
 * @brief Show report details or request confirmation before approval.
 * @param {string} id Report ID.
 * @param {boolean} confirm Show the final approval step.
 * @return {void}
 */
export function reportDialog(id, confirm = false)
{
    const row = data.activity.find(item => item.id === id);
    if (!row)
    {
        return;
    }

    const review = row.status === "review";
    const created = new Date(row.created * 1000).toLocaleString();
    let actions = '<button class="outline" data-action="close">Close</button>';
    let prompt = "";

    if (review && confirm)
    {
        prompt = "<p>Continue with the current rules? This action cannot be undone from the dashboard.</p>";
        actions = `<button class="outline" data-row="${esc(id)}">Back</button>
            <button class="primary" data-action="approve" data-id="${esc(id)}">Confirm approval</button>`;
    }
    else if (review)
    {
        actions = `<button class="outline" data-action="dismiss" data-id="${esc(id)}">Dismiss</button>
            <button class="primary" data-action="confirm" data-id="${esc(id)}">Approve ${icon("arrow", 16)}</button>`;
    }

    if (row.remaining)
    {
        const unit = row.remaining === 1 ? "import" : "imports";
        prompt += `<p>${esc(row.remaining)} ${unit} still pending.</p>`;
    }

    dialog(`Report #${esc(row.issue)}`, `<div class="stack">
        <div>
            ${badge(row.status)}
            <h2 class="detail-title">${esc(row.title)}</h2>
            <p>${esc(mediaLabel(row))} · ${esc(row.category)} · ${esc(created)}</p>
        </div>
        <div><h3>Report</h3><p class="quote">${esc(row.message || "No comment provided.")}</p></div>
        <div class="callout ${review ? "warning" : ""}">
            ${icon(review ? "alert" : "activity")}<span>${esc(row.detail)}</span>
        </div>
        ${prompt}
        <p class="error" role="alert"></p>
        <div class="actions">${actions}</div>
    </div>`);
}
