/**
 * @brief Service configuration and connection test results.
 */

import { icon, serviceLogo } from "./icons.js";
import { checks, data, dialog, esc } from "./ui.js";

/**
 * @brief Match the service label to its latest test.
 * @param {string} name Service key.
 * @return {string[]} Status class and label.
 */
function connectionStatus(name)
{
    const service = data.services[name];

    if (!service.configured)
    {
        return ["disabled", service.optional ? "Optional" : "Set up"];
    }

    if (!checks[name])
    {
        return ["checking", "Checking…"];
    }

    return checks[name].ok ? ["online", "Connected"] : ["offline", "Unavailable"];
}

/**
 * @brief Show the test error or the version and response time.
 * @param {string} name Service key.
 * @return {string} Connection test result.
 */
function connectionResult(name)
{
    const result = checks[name];

    if (!data.services[name].configured)
    {
        return "API key required";
    }

    if (!result)
    {
        return "Testing…";
    }

    if (!result.ok)
    {
        return result.message;
    }

    const version = result.version ? "v" + result.version.replace(/^v/, "") + " · " : "";
    return version + result.ms + " ms";
}

/**
 * @brief Show the service status on the overview.
 * @param {string} name Service key.
 * @return {string} Service button for the overview.
 */
export function serviceCard(name)
{
    const [status, label] = connectionStatus(name);

    return `<button class="panel service" data-service="${esc(name)}">
        ${serviceLogo(name)}
        <span>
            <strong>${esc(data.services[name].name)}</strong>
            <small class="${status}"><i class="dot"></i>${label}</small>
        </span>
        ${icon(status === "disabled" ? "plus" : "chevron", 16)}
    </button>`;
}

/**
 * @brief Show the endpoint and latest test result.
 * @param {string} name Service key.
 * @return {string} Connection details and edit button.
 */
function connectionPanel(name)
{
    const service = data.services[name];
    const [status, label] = connectionStatus(name);
    const button = service.configured ? "Edit" : "Connect";
    const symbol = service.configured ? "settings" : "plus";
    let testButton = "";

    if (service.configured)
    {
        testButton = `<button type="button" class="outline" data-action="check-service" data-name="${esc(name)}"
            aria-label="Test ${esc(service.name)} connection">Test</button>`;
    }

    return `<section class="panel connection">
        <div class="connection-top">
            ${serviceLogo(name)}
            <h2>${esc(service.name)}</h2>
            <span class="badge ${status}"><i class="dot"></i>${service.configured ? label : "Not configured"}</span>
        </div>
        <p>${esc(service.description)}${service.optional ? " · Optional" : ""}</p>
        <div class="endpoint">${esc(service.url || "No address saved")}</div>
        <div class="between">
            <small class="${status === "offline" ? "error" : ""}">${esc(connectionResult(name))}</small>
            <div class="actions">
                ${testButton}
                <button class="outline" data-service="${esc(name)}">${icon(symbol, 16)}${button}</button>
            </div>
        </div>
    </section>`;
}

/**
 * @brief List the registered services.
 * @return {string} Connections page.
 */
export function connections()
{
    const panels = Object.keys(data.services).map(connectionPanel);

    return `<p class="intro">Connect Seerr and at least one of Radarr or Sonarr. Test an HTTP or HTTPS address before saving the connection.</p>
        <div class="connection-grid">${panels.join("")}</div>
        <p class="footnote">${icon("lock", 16)}Saved API keys stay on the server. Additional Radarr and Sonarr instances use your existing environment settings.</p>`;
}

/**
 * @brief Edit the connection without returning the saved key.
 * @param {string} name Service key.
 * @return {void}
 */
export function serviceDialog(name)
{
    const service = data.services[name];
    const title = esc(service.name);
    const placeholder = service.configured ? "Leave blank to keep the saved key" : "Paste API key";
    let disableButton = "";

    if (service.optional && service.configured)
    {
        disableButton = `<button type="button" class="link error" data-action="disconnect" data-name="${esc(name)}">Disable</button>`;
    }

    dialog(`${serviceLogo(name)} ${title}`, `<form id="service-form" method="post" data-name="${esc(name)}" class="stack">
        <label>Server URL
            <input type="url" name="url" value="${esc(service.url)}" required placeholder="http://127.0.0.1:${esc(service.port)}"
                aria-describedby="url-help" autocomplete="off" spellcheck="false" maxlength="2048">
            <small id="url-help">Use HTTP or HTTPS, e.g. https://nas.local/${esc(name)}</small>
        </label>
        <label>API key
            <input type="password" name="key" placeholder="${placeholder}" ${service.configured ? "" : "required"} maxlength="1024" autocomplete="new-password">
        </label>
        <small>Find the key in ${title} under Settings → General. Enter it again if you change the URL.</small>
        <p role="status" class="test-result">Testing won't save these settings.</p>
        <div class="actions">
            ${disableButton}
            <button type="button" class="outline" data-action="test">Test connection</button>
            <button class="primary">Save</button>
        </div>
    </form>`);
}
