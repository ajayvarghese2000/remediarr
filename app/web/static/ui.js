/**
 * @brief Shared dashboard state and controls.
 */

import { icon } from "./icons.js";

const NOTICE_DURATION_MS = 4200;
const entities =
{
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#39;"
};

export const labels =
{
    review:      "Needs review",
    processing:  "Processing",
    waiting:     "Import pending",
    handled:     "Handled",
    imported:    "Imported",
    ignored:     "Skipped",
    dismissed:   "Dismissed",
    interrupted: "Interrupted",
    failed:      "Failed"
};

export const shell = document.querySelector("#shell");
export const modal = document.querySelector("#modal");
export const checks = {};
export const filters = { text: "", status: "", media: "", page: 0 };

export let data = null;
let noticeTimer;

/**
 * @brief Find an element in the dashboard.
 * @param {string} selector CSS selector.
 * @return {Element|null} First matching element.
 */
export function $(selector)
{
    return document.querySelector(selector);
}

/**
 * @brief Set the state shared by the dashboard pages.
 * @param {object|null} next Dashboard state, cleared on sign out.
 * @return {void}
 */
export function update(next)
{
    data = next;
}

/**
 * @brief Escape text inserted into the page.
 * @param {unknown} value Text from a report or service.
 * @return {string} Text escaped for HTML and quoted attributes.
 */
export function esc(value)
{
    return String(value ?? "").replace(/[&<>"']/g, character => entities[character]);
}

/**
 * @brief Calculate the age of a report.
 * @param {number} unix Last update time in seconds.
 * @return {string} Elapsed time in the largest whole unit.
 */
export function ago(unix)
{
    const seconds = Math.floor(Date.now() / 1000 - unix);

    if (seconds < 60)
    {
        return "Just now";
    }
    if (seconds < 3600)
    {
        return Math.floor(seconds / 60) + "m ago";
    }
    if (seconds < 86400)
    {
        return Math.floor(seconds / 3600) + "h ago";
    }

    return Math.floor(seconds / 86400) + "d ago";
}

/**
 * @brief Display a temporary status message.
 * @param {string} text Message to display.
 * @param {boolean} error Apply the error colour.
 * @return {void}
 */
export function notice(text, error = false)
{
    const element = $("#notice");
    element.textContent = text;
    element.className = error ? "error visible" : "visible";

    // An earlier timeout must not clear the current message.
    clearTimeout(noticeTimer);
    noticeTimer = setTimeout(() =>
    {
        element.className = "";
    }, NOTICE_DURATION_MS);
}

/**
 * @brief Format the report status.
 * @param {string} status Report status from the API.
 * @return {string} Status badge HTML.
 */
export function badge(status)
{
    const label = Object.hasOwn(labels, status) ? labels[status] : status;
    return `<span class="badge ${esc(status)}"><i class="dot"></i>${esc(label)}</span>`;
}

/**
 * @brief Open or replace the current dialog.
 * @param {string} title Heading HTML, including any service icon.
 * @param {string} body Dialog content with user input already escaped.
 * @return {void}
 */
export function dialog(title, body)
{
    modal.innerHTML = `
        <div class="panel-heading">
            <h2 id="modal-title">${title}</h2>
            <button class="icon-btn" data-action="close" aria-label="Close">${icon("x", 21)}</button>
        </div>
        ${body}`;

    if (!modal.open)
    {
        modal.showModal();
    }
}
