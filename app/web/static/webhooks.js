/**
 * @brief Seerr notifications and import webhook setup.
 */

import { icon, serviceLogo } from "./icons.js";
import { $, data, dialog, esc, notice } from "./ui.js";
import { api } from "./session.js";
import { instanceKey, mapping } from "./instances.js";

/**
 * @brief Link a copy button to the displayed text.
 * @param {string} id Target element ID.
 * @param {string} value Webhook URL or credential.
 * @return {string} Text and copy button.
 */
function copyField(id, value)
{
    return `<div class="copy-field">
        <pre id="${id}">${esc(value)}</pre>
        <button class="icon-btn" data-copy="${id}" aria-label="Copy ${id}" title="Copy">${icon("copy", 17)}</button>
    </div>`;
}

const STATUSES =
{
    ready:   ["online", "Ready"],
    created: ["online", "Created"],
    missing: ["review", "Missing"],
    review:  ["review", "Check manually"],
    error:   ["offline", "Failed"],
    skipped: ["disabled", "Skipped"]
};

/**
 * @brief Suggest the browser's address without the dashboard path or credentials.
 * @return {string} Remediarr base URL.
 */
function suggestedUrl()
{
    const url = new URL("../", location.href);
    return url.origin + url.pathname.replace(/\/$/, "");
}

/**
 * @brief Warn about a local callback without blocking same-host installations.
 * @param {string} value Address entered in the wizard or Webhooks page.
 * @return {string} Guidance for the current host.
 */
function callbackHint(value)
{
    const guidance = "Enter an HTTP or HTTPS address reachable from Seerr and your media managers. Leave off /ui/ and /webhook/.";
    let host;
    try
    {
        host = new URL(value).hostname.replace(/\.$/, "");
    }
    catch
    {
        return guidance;
    }
    if (/^(localhost|127\.\d+\.\d+\.\d+|\[::1\])$/.test(host) || host.endsWith(".localhost"))
    {
        return '<strong class="local-callback">Local address.</strong> Each sender will call its own machine or container. If your services run elsewhere, use a private network address or HTTPS URL they can reach.';
    }
    return guidance;
}

/**
 * @brief Report the number of webhooks created or requiring manual action.
 * @param {object} hooks Results keyed by connection.
 * @return {string} Short summary for the setup wizard and save notifications.
 */
export function hookSummary(hooks = {})
{
    const results = Object.values(hooks);
    const created = results.filter(item => item.status === "created").length;
    const review = results.filter(item => ["error", "review", "missing"].includes(item.status)).length;
    const messages = [];

    if (created)
    {
        messages.push(`${created} created`);
    }
    if (review)
    {
        messages.push(`${review} to check manually`);
    }
    if (messages.length)
    {
        return "Webhooks · " + messages.join(" · ");
    }
    return results.some(item => item.status === "ready") ? "Webhooks ready" : "";
}

/**
 * @brief Share the callback address and consent controls between setup and settings.
 * @param {boolean} setup Show wizard controls.
 * @return {string} Webhook configuration form.
 */
export function webhookForm(setup = false)
{
    const { base_url, automatic, header } = data.security;
    const address = base_url || suggestedUrl();
    const skipLabel = base_url ? "Keep current settings" : "Skip for now";
    const skip = setup ? `<button type="button" class="link" data-action="setup-later">${skipLabel}</button>` : "";
    const submit = setup ? `Save and continue ${icon("arrow", 17)}` : "Save settings";
    const warning = header ? "" : `<div class="callout warning">
        ${icon("shield")}
        <span>Saving enables webhook authentication. Existing senders will need the new header. Reveal it on the Webhooks page after saving.</span>
    </div>`;

    return `<form id="webhook-form" method="post" class="stack">
        <label>Remediarr URL
            <input type="url" name="base_url" value="${esc(address)}" required maxlength="2048" autocomplete="off" spellcheck="false" aria-describedby="callback-hint">
            <small id="callback-hint" aria-live="polite">${callbackHint(address)}</small>
        </label>
        <label class="toggle">
            <span>Set up missing webhooks automatically
                <small>When enabled, saving creates a missing Seerr webhook. Turn on “Wait for an import” to include each media manager. Existing webhooks always stay unchanged.</small>
            </span>
            <input type="checkbox" name="automatic" role="switch" ${automatic ? "checked" : ""}>
        </label>
        ${warning}
        <p class="form-error error" role="alert"></p>
        <small id="webhook-progress" role="status"></small>
        <div class="actions">${skip}<button class="primary">${submit}</button></div>
    </form>`;
}

/**
 * @brief Prevent webhook checks against an address that is still being edited.
 * @param {HTMLFormElement} form Callback settings.
 * @return {void}
 */
export function editWebhooks(form)
{
    form.dataset.dirty = "true";
    form.querySelector("#callback-hint").innerHTML = callbackHint(form.elements.base_url.value);
    const hint = $("#hook-hint");
    if (hint)
    {
        hint.textContent = "Save your changes before checking webhooks.";
        for (const button of document.querySelectorAll("[data-action=check-hooks], [data-action=setup-hooks]"))
        {
            button.disabled = true;
        }
    }
}

/**
 * @brief Save a confirmed callback, check status or explicitly create missing webhooks.
 * @param {string} action Webhook endpoint.
 * @return {Promise<boolean>} Refresh the active page on success.
 */
export async function updateWebhooks(action)
{
    const form = $("#webhook-form");
    const saving = action === "config";
    if (form.dataset.busy || (!saving && (!data.security.base_url || form.dataset.dirty)))
    {
        return false;
    }

    const body = {};
    if (saving)
    {
        body.base_url = form.elements.base_url.value.trim();
        body.automatic = form.elements.automatic.checked;
    }

    const progress = saving ? $("#webhook-progress") : $("#hook-hint");
    const controls = document.querySelectorAll("#webhook-form input, #webhook-form button, [data-action=check-hooks], [data-action=setup-hooks]");
    form.dataset.busy = "true";
    form.querySelector(".form-error").textContent = "";
    progress.textContent = action === "check" ? "Checking saved connections…" : "Setting up missing webhooks…";
    if (saving && !body.automatic)
    {
        progress.textContent = "Saving callback settings…";
    }
    for (const control of controls)
    {
        control.disabled = true;
    }

    try
    {
        const result = await api("webhooks/" + action, body);
        if (!form.isConnected)
        {
            return false;
        }

        const summary = hookSummary(result.hooks);
        if (saving)
        {
            delete form.dataset.dirty;
            const hint = $("#hook-hint");
            if (hint)
            {
                hint.textContent = summary;
            }
            notice(["Webhook settings saved", summary].filter(Boolean).join(" · "));
        }
        else
        {
            data.hooks = result.hooks;
            notice(summary || "Webhook check complete");
        }
        return true;
    }
    finally
    {
        delete form.dataset.busy;
        progress.textContent = saving ? "" : hookSummary(data?.hooks);
        for (const control of controls)
        {
            const check = ["check-hooks", "setup-hooks"].includes(control.dataset.action);
            control.disabled = check && (!data?.security.base_url || Boolean(form.dataset.dirty));
        }
    }
}

/**
 * @brief Display a generated webhook credential only on explicit request.
 * @param {object} secret Header name and value returned by the reveal endpoint.
 * @return {void}
 */
export function showSecret(secret)
{
    dialog("Webhook authentication", `<div class="stack">
        <p>Copy this header to the sender. Keep the value private.</p>
        <div><h3>Header name</h3>${copyField("header-name", secret.header)}</div>
        <div><h3>Header value</h3>${copyField("header-value", secret.value)}</div>
        <div class="actions"><button class="primary" data-action="close">Done</button></div>
    </div>`);
}

/**
 * @brief Show callback requirements without requesting the secret.
 * @return {string} Manual authentication instructions.
 */
function authentication()
{
    const { header, signature, can_reveal } = data.security;
    let instructions = "Save the Remediarr URL to enable authentication. Keep these endpoints private.";
    if (header)
    {
        const source = can_reveal ? "" : " Use WEBHOOK_HEADER_VALUE from your server settings.";
        instructions = `Include the <strong>${esc(header)}</strong> header on every webhook.${source}`;
    }
    const reveal = can_reveal
        ? `<button class="link" data-action="reveal-secret">${icon("eye", 17)}Reveal header value</button>`
        : "";

    return `<div class="callout">
        ${icon("lock")}
        <div>${instructions} ${signature ? "Seerr must also sign its requests." : ""} ${reveal}</div>
    </div>`;
}

/**
 * @brief Present the last result and the URL for one webhook.
 * @param {string} key Connection key.
 * @param {string} title Service or instance name.
 * @param {string} base Callback root.
 * @param {string} subtitle Optional routing details.
 * @return {string} Status and manual URL.
 */
function hookRow(key, title, base, subtitle = "")
{
    const result = data.hooks?.[key];
    const [style, label] = result && Object.hasOwn(STATUSES, result.status)
        ? STATUSES[result.status] : ["disabled", "Not checked"];
    const path = key === "seerr" ? "jellyseerr" : key;

    return `<div class="hook-row">
        <div class="connection-top">
            ${serviceLogo(key.split("/")[0])}
            <div><h3>${esc(title)}</h3>${subtitle ? `<small>${subtitle}</small>` : ""}</div>
            <span class="badge ${style}"><i class="dot"></i>${label}</span>
        </div>
        ${result?.message ? `<small>${esc(result.message)}</small>` : ""}
        ${copyField(esc(key.replace("/", "-")) + "-url", base + path)}
    </div>`;
}

/**
 * @brief Load the bundled template only when the Seerr instructions are opened.
 * @param {HTMLDetailsElement} details Manual setup panel.
 * @return {Promise<void>}
 */
export async function loadSeerrPayload(details)
{
    const button = details.querySelector("[data-copy=seerr-payload]");
    if (!details.open || !button.disabled || details.dataset.loading)
    {
        return;
    }

    const preview = details.querySelector("#seerr-payload");
    details.dataset.loading = "true";
    preview.textContent = "Loading JSON…";
    try
    {
        const response = await fetch(new URL("./seerr-payload.json", import.meta.url), { redirect: "error" });
        if (!response.ok)
        {
            throw new Error();
        }
        const template = await response.json();
        if (!template?.["{{issue}}"]?.issue_id || !template["{{comment}}"]?.comment_message)
        {
            throw new Error();
        }
        preview.textContent = JSON.stringify(template, null, 4);
        button.disabled = false;
    }
    catch
    {
        preview.textContent = "Could not load the template. Reopen this section to retry or use Reset to Default in Seerr.";
    }
    finally
    {
        delete details.dataset.loading;
    }
}

/**
 * @brief Review webhook status, create missing entries or copy individual URLs.
 * @return {string} Webhook setup page.
 */
export function webhooks()
{
    const base = (data.security.base_url || suggestedUrl()).replace(/\/$/, "") + "/webhook/";
    const instances = (data.instances || []).filter(item => item.enabled && item.configured);
    const imports = instances.map(item => hookRow(instanceKey(item), item.name, base, mapping(item)));
    const disabled = data.security.base_url ? "" : "disabled";
    const hint = data.rules.confirm_import
        ? "Remediarr waits for an import before closing supported reports."
        : "Import webhooks are optional. Enable “Wait for an import” in Rules to include them in setup.";

    return `<div class="stack settings">
        <section class="panel">
            <div class="panel-heading">${icon("webhooks")}<h2>Callback settings</h2></div>
            ${webhookForm()}
        </section>
        <section class="panel">
            <div class="panel-heading"><h2>Webhook status</h2></div>
            <div class="stack">
                <div>
                    <p>Check saved connections without making changes. Setup only creates missing webhooks. Review existing settings in each service.</p>
                    <div class="between">
                        <small id="hook-hint" role="status">${disabled ? "Save the Remediarr URL to begin. These URLs are suggestions." : esc(hookSummary(data.hooks))}</small>
                        <div class="actions">
                            <button class="outline" data-action="check-hooks" ${disabled}>${icon("refresh", 16)}Check status</button>
                            <button class="primary" data-action="setup-hooks" ${disabled}>Set up missing</button>
                        </div>
                    </div>
                </div>
                ${authentication()}
                ${hookRow("seerr", "Seerr", base)}
                <details class="manual" id="manual-seerr">
                    <summary>Manual setup in Seerr</summary>
                    <ol>
                        <li>Open <strong>Settings → Notifications → Webhooks</strong> in Seerr. Enable the agent and paste the URL above.</li>
                        <li>Paste the header value into <strong>Authorization Header</strong>. For a different header name, use <strong>Custom Headers</strong> instead.</li>
                        <li>Select <strong>Issue Reported</strong>, <strong>Issue Reopened</strong> and <strong>Issue Comment</strong> so viewers can reply HD, 4K or Both.</li>
                        <li>Keep the default <strong>JSON Payload</strong>, then test and save the webhook.</li>
                    </ol>
                    <div class="between">
                        <h3>Default JSON payload</h3>
                        <button type="button" class="link" data-copy="seerr-payload" disabled>${icon("copy", 16)}Copy JSON</button>
                    </div>
                    <p>To restore the default, back up any custom payload first. Paste this JSON into Seerr with the placeholders unchanged.</p>
                    <div class="copy-field"><pre id="seerr-payload" tabindex="0" aria-label="Default Seerr JSON payload"></pre></div>
                </details>
                <div><h2>Import confirmation</h2><p>${hint}</p></div>
                ${imports.join("") || '<small>Connect an enabled Radarr or Sonarr instance to see its URL.</small>'}
                ${imports.length ? `<details class="manual">
                    <summary>Manual setup in Radarr and Sonarr</summary>
                    <p>In Settings → Connect → Add → Webhook, paste the URL for that instance and add its authentication header. Use POST and select On Import and On Upgrade. Select On Import Complete in Sonarr when available.</p>
                </details>` : ""}
            </div>
        </section>
    </div>`;
}
