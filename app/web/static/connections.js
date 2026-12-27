/**
 * @brief Service configuration and connection test results.
 */

import { icon, serviceLogo } from "./icons.js";
import { discoverButton, instanceFields, instanceKey, isManager, mapping, savedServices } from "./instances.js";
import { checks, data, dialog, esc } from "./ui.js";

/**
 * @brief Match the service label to its latest test.
 * @param {string} name Connection key.
 * @param {object} service Saved connection.
 * @return {string[]} Status class and label.
 */
function connectionStatus(name, service)
{
    if (service.enabled === false)
    {
        return ["disabled", "Disabled"];
    }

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
 * @param {string} name Connection key.
 * @param {object} service Saved connection.
 * @return {string} Connection test result.
 */
function connectionResult(name, service)
{
    const result = checks[name];

    if (service.enabled === false)
    {
        return "Excluded from routing";
    }

    if (!service.configured)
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
    const instances = (data.instances || []).filter(item => item.service === name);
    const active = instances.filter(item => item.enabled);
    const key = instances.length ? instanceKey(instances[0]) : name;
    let [status, label] = connectionStatus(key, instances[0] || data.services[name]);
    let target = `data-service="${esc(key)}"`;

    if (instances.length > 1)
    {
        const online = active.filter(item => checks[instanceKey(item)]?.ok).length;
        const failed = active.some(item => checks[instanceKey(item)]?.ok === false);
        status = failed ? "offline" : online === active.length ? "online" : "checking";
        label = `${online} of ${active.length} online`;
        if (active.some(item => !item.configured))
        {
            [status, label] = ["disabled", "Needs setup"];
        }
        if (!active.length)
        {
            [status, label] = ["disabled", "Disabled"];
        }
        target = 'data-action="connections"';
    }

    return `<button class="panel service" ${target}>
        ${serviceLogo(name)}
        <span>
            <strong>${esc(data.services[name].name)}</strong>
            <small class="${status}"><i class="dot"></i>${label}</small>
        </span>
        ${icon(status === "disabled" && !instances.length ? "plus" : "chevron", 16)}
    </button>`;
}

/**
 * @brief Show the endpoint and latest test result.
 * @param {Array} entry Connection key and saved connection.
 * @return {string} Connection details and edit button.
 */
function connectionPanel([name, service])
{
    const [status, label] = connectionStatus(name, service);
    const description = service.service ? mapping(service) : esc(service.description);
    const button = service.configured ? "Edit" : "Connect";
    const symbol = service.configured ? "settings" : "plus";
    let testButton = "";

    if (service.configured && service.enabled !== false)
    {
        testButton = `<button type="button" class="outline" data-action="check-service" data-name="${esc(name)}"
            aria-label="Test ${esc(service.name)} connection">Test</button>`;
    }

    return `<section class="panel connection">
        <div class="connection-top">
            ${serviceLogo(service.service || name)}
            <h2>${esc(service.name)}</h2>
            <span class="badge ${status}"><i class="dot"></i>${service.configured ? label : "Not configured"}</span>
        </div>
        <p>${description}${service.optional ? " · Optional" : ""}</p>
        <div class="endpoint">${esc(service.url || "No address saved")}</div>
        <div class="between">
            <small class="${status === "offline" ? "error" : ""}">${esc(connectionResult(name, service))}</small>
            <div class="actions">
                ${name === "seerr" ? discoverButton() : ""}
                ${testButton}
                <button class="outline" data-service="${esc(name)}">${icon(symbol, 16)}${button}</button>
            </div>
        </div>
    </section>`;
}

/**
 * @brief Offer manual configuration alongside discovery.
 * @return {string} Add buttons for registered media managers.
 */
export function addButtons()
{
    return Object.entries(data.services)
        .filter(([name]) => isManager(name))
        .map(([name, service]) => `<button class="outline" data-service="${esc(name)}">${icon("plus", 16)}Add ${esc(service.name)}</button>`)
        .join("");
}

/**
 * @brief List the registered services and their media manager instances.
 * @return {string} Connections page.
 */
export function connections()
{
    const entries = Object.entries(savedServices());
    const panels = entries.filter(([, item]) => !item.service).map(connectionPanel);
    const instances = entries.filter(([, item]) => item.service).map(connectionPanel);

    return `<p class="intro">Connect Seerr to find your media managers, or add them individually.</p>
        <div class="connection-grid">${panels.join("")}</div>
        <div class="between manager-heading">
            <h2>Media managers</h2>
            <div class="actions">${addButtons()}</div>
        </div>
        ${instances.length ? `<div class="connection-grid">${instances.join("")}</div>` : `
            <div class="panel manager-empty">
                <div>${serviceLogo("radarr")}${serviceLogo("sonarr")}</div>
                <strong>Add your first instance</strong>
                <p>Use Radarr for movies and Sonarr for TV. Add separate servers for HD and 4K.</p>
            </div>`}
        <p class="footnote">${icon("lock", 16)}Saved API keys stay on the server. Test an HTTP or HTTPS address before saving.</p>`;
}

/**
 * @brief Edit the connection without returning the saved key.
 * @param {string} name Service key.
 * @return {void}
 */
export function serviceDialog(name)
{
    const [provider] = name.split("/");
    const manager = isManager(provider);
    const registration = data.services[provider];
    const instance = manager ? savedServices()[name] : null;
    const service = manager ? instance || {} : registration;
    const title = esc(registration.name);
    const heading = manager ? (instance ? "Edit " : "Add ") + title : title;
    const placeholder = service.configured ? "Leave blank to keep the saved key" : "Paste API key";
    let disableButton = "";

    if (service.optional && service.configured)
    {
        disableButton = `<button type="button" class="link error" data-action="disconnect" data-name="${esc(name)}">Disable</button>`;
    }

    dialog(`${serviceLogo(provider)} ${heading}`, `<form id="service-form" method="post" data-name="${esc(name)}" class="stack">
        ${manager ? instanceFields(instance) : ""}
        <label>Server URL
            <input type="url" name="url" value="${esc(service.url)}" required placeholder="http://127.0.0.1:${esc(registration.port)}"
                aria-describedby="url-help" autocomplete="off" spellcheck="false" maxlength="2048">
            <small id="url-help">Use HTTP or HTTPS, e.g. https://nas.local/${esc(provider)}</small>
        </label>
        <label>API key
            <input type="password" name="key" data-saved="${Boolean(service.configured)}" placeholder="${placeholder}" ${service.configured ? "" : "required"} maxlength="1024" autocomplete="new-password">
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
