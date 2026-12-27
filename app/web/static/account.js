/**
 * @brief Admin sign in, initial setup and account settings.
 */

import { icon, serviceLogo } from "./icons.js";
import { data, esc } from "./ui.js";

const STEPS = ["Account", "Connections", "Finish"];

const REMEMBER = '<label class="remember"><input type="checkbox" name="remember">Remember me for 30 days</label>';
const FORM_ERROR = '<p class="form-error error" role="alert"></p>';

/**
 * @brief Build the Remediarr logo.
 * @return {string} Logo and application name.
 */
export function brand()
{
    return '<div class="brand"><img src="static/mark.svg" width="32" height="32" alt="">Remediarr</div>';
}

/**
 * @brief Mark the current and completed setup steps.
 * @param {number} step Current step starting at one.
 * @return {string} Progress indicator.
 */
function progress(step)
{
    const items = STEPS.map((label, index) =>
    {
        const number = index + 1;
        const current = number === step ? 'aria-current="step"' : "";
        const complete = number < step;

        return `<li ${current} class="${complete ? "complete" : ""}">
            <span>${complete ? icon("check", 15) : number}</span>${label}
        </li>`;
    });

    return `<ol class="setup-steps" aria-label="Setup progress">${items.join("")}</ol>`;
}

/**
 * @brief Frame the sign in and setup pages.
 * @param {string} title Page heading.
 * @param {string} body Page controls.
 * @param {number} step Setup step, zero for sign in.
 * @return {string} Full page.
 */
function page(title, body, step = 0)
{
    return `<main class="account-page">
        <section class="account-card panel ${step ? "setup" : ""}" aria-labelledby="account-title">
            <div class="account-art">${brand()}</div>
            <div class="account-body">
                ${step ? progress(step) : ""}
                <h1 id="account-title">${title}</h1>
                ${body}
            </div>
        </section>
    </main>`;
}

/**
 * @brief Disable mobile keyboard corrections for usernames.
 * @param {string} username Current username if editing.
 * @return {string} Username field.
 */
function usernameField(username = "")
{
    return `<label>Username
        <input name="username" value="${esc(username)}" autocomplete="username" autocapitalize="none"
            spellcheck="false" maxlength="64" pattern="[^\\s\\x00-\\x1f\\x7f]+" title="Use up to 64 characters without spaces." required autofocus>
    </label>`;
}

/**
 * @brief Allow the existing password to be kept when changing the username.
 * @param {boolean} editing Show optional fields.
 * @return {string} New password and confirmation fields.
 */
function passwordFields(editing = false)
{
    const required = editing ? "" : "required";

    return `<label>${editing ? "New password" : "Password"}
            <input type="password" name="password" autocomplete="new-password" minlength="12"
                maxlength="256" aria-describedby="password-hint" ${required}>
            <small id="password-hint">Use at least 12 characters.${editing ? " Leave blank to keep your password." : ""}</small>
        </label>
        <label>Confirm ${editing ? "new " : ""}password
            <input type="password" name="confirm" autocomplete="new-password" minlength="12" maxlength="256" ${required}>
        </label>`;
}

/**
 * @brief Sign in to an existing installation.
 * @return {string} Sign in page.
 */
export function login()
{
    return page("Sign in", `
        <form id="login-form" method="post" class="stack">
            ${usernameField()}
            <label>Password
                <input type="password" name="password" autocomplete="current-password" maxlength="256" required>
            </label>
            ${REMEMBER}
            ${FORM_ERROR}
            <button class="primary">Sign in ${icon("arrow", 17)}</button>
        </form>`);
}

/**
 * @brief Create the first administrator.
 * @param {boolean} requireCode Request proof of access to the server.
 * @return {string} Account setup page.
 */
export function setupAccount(requireCode = false)
{
    const code = requireCode ? `<label>Setup code
        <input name="setup_code" type="password" autocomplete="one-time-code" required>
        <small>Enter WEB_UI_SETUP_CODE from your server settings. For upgrades, use your previous admin token.</small>
    </label>` : "";

    return page("Create your admin account", `
        <form id="setup-form" method="post" class="stack">
            ${usernameField()}
            ${passwordFields()}
            ${code}
            ${REMEMBER}
            ${FORM_ERROR}
            <button class="primary">Create account ${icon("arrow", 17)}</button>
        </form>`, 1);
}

/**
 * @brief Open the regular connection editor for each registered service.
 * @return {string} Service setup page.
 */
export function setupServices()
{
    const services = Object.entries(data.services).map(([name, service]) =>
    {
        const status = service.configured ? "Saved" : "Set up";
        const hint = service.optional ? " · Optional" : "";

        return `<button class="setup-service" data-service="${esc(name)}">
            ${serviceLogo(name)}
            <span>
                <strong>${esc(service.name)}</strong>
                <small>${esc(service.description)}${hint}</small>
            </span>
            <span class="${service.configured ? "success" : "link"}">${status}${icon("chevron", 15)}</span>
        </button>`;
    });

    return page("Connect your services", `
        <p>Connect Seerr and at least one media manager. Test each connection before saving, or set it up later.</p>
        <div class="setup-list">${services.join("")}</div>
        <div class="actions">
            <button class="link" data-action="setup-skip">Skip for now</button>
            <button class="primary" data-action="setup-next">Continue ${icon("arrow", 17)}</button>
        </div>`, 2);
}

/**
 * @brief Summarise saved connections and the next steps for receiving reports.
 * @return {string} Final setup page.
 */
export function setupFinish()
{
    const saved = Object.values(data.services).filter(service => service.configured);
    const names = saved.map(service => service.name).join(", ");
    const connections = data.ready ? "Saved connections" : "Finish connecting your services";
    const hint = data.ready ? "" : "Open Connections to set up Seerr and a media manager.";
    const review = data.rules.review ? "Reports need your approval." : "Reports are processed automatically.";
    const search = data.rules.search_only ? "Search only keeps existing files." : "Replacements can delete existing files.";

    return page("Your account is ready", `
        <div class="setup-list">
            <div class="setup-summary">
                ${icon("services", 20)}
                <div>
                    <strong>${connections}</strong>
                    <small>${esc(names)}</small>
                    <small>${hint}</small>
                </div>
            </div>
            <div class="setup-summary">
                ${icon("rules", 20)}
                <div><strong>Check your rules</strong><small>${review} ${search}</small></div>
            </div>
            <div class="setup-summary">
                ${icon("webhooks", 20)}
                <div><strong>Send reports from Seerr</strong><small>Open Webhooks and copy the Remediarr URL into Seerr’s notification settings.</small></div>
            </div>
        </div>
        <div class="actions">
            <button class="link" data-action="setup-back">Back</button>
            <button class="primary" data-action="setup-done">Open dashboard ${icon("arrow", 17)}</button>
        </div>`, 3);
}

/**
 * @brief Update the signed-in administrator.
 * @param {string} username Current username.
 * @return {string} Account dialog contents.
 */
export function accountForm(username)
{
    return `<form id="account-form" method="post" class="stack">
        ${usernameField(username)}
        <label>Current password
            <input type="password" name="current" autocomplete="current-password" maxlength="256" required>
        </label>
        ${passwordFields(true)}
        <p>Saving changes signs you out on all devices.</p>
        ${FORM_ERROR}
        <div class="actions">
            <button type="button" class="link" data-action="close">Cancel</button>
            <button class="primary">Save changes</button>
        </div>
    </form>`;
}

/**
 * @brief Explain how to enable initial setup from a remote computer.
 * @return {string} Remote setup instructions.
 */
export function setupBlocked()
{
    return page("Finish setup on the server", `
        <p>Open Remediarr at 127.0.0.1 on the server to create your administrator account.</p>
        <p>For remote setup, configure WEB_UI_SETUP_CODE on the server and restart Remediarr.</p>`);
}
