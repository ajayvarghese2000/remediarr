/**
 * @brief Media manager identity, connection drafts and Seerr discovery.
 */

import { $, data, dialog, esc, modal } from "./ui.js";
import { api } from "./session.js";
import { icon, serviceLogo } from "./icons.js";

/**
 * @brief Identify providers which use a Seerr server ID.
 * @param {string} name Service key.
 * @return {boolean} Whether the service supports multiple instances.
 */
export function isManager(name)
{
    return name === "radarr" || name === "sonarr";
}

/**
 * @brief Keep test results and callbacks separate when two services use the same ID.
 * @param {object} instance Saved or discovered media manager.
 * @return {string} Unique connection key.
 */
export function instanceKey(instance)
{
    return instance.service + "/" + instance.id;
}

/**
 * @brief Expand media managers into their saved instances.
 * @return {object} Connections keyed by provider or provider and Seerr ID.
 */
export function savedServices()
{
    const services = {};
    for (const [name, service] of Object.entries(data.services))
    {
        if (!isManager(name) || !data.instances)
        {
            services[name] = service;
        }
    }
    for (const instance of data.instances || [])
    {
        services[instanceKey(instance)] = instance;
    }
    return services;
}

/**
 * @brief Show the mapping used to select an instance.
 * @param {object} instance Saved or discovered media manager.
 * @return {string} Connection subtitle.
 */
export function mapping(instance)
{
    const quality = instance.quality === "4k" ? "4K" : "Standard / HD";
    return `${esc(data.services[instance.service].name)} · ${quality} · Seerr ID ${esc(instance.id)}`;
}

/**
 * @brief Add routing options to a media manager connection.
 * @param {object} [instance] Existing instance, omitted when adding a server.
 * @return {string} Instance fields.
 */
export function instanceFields(instance)
{
    return `<label>Instance name
            <input name="name" value="${esc(instance?.name)}" maxlength="100" required placeholder="Living room HD">
        </label>
        <div>
            <div class="instance-fields">
                <label>Seerr server ID
                    <input type="number" name="id" min="0" max="2147483647" step="1" value="${esc(instance?.id)}" placeholder="0" required>
                </label>
                <label>Quality
                    <select name="quality">
                        <option value="standard">Standard / HD</option>
                        <option value="4k" ${instance?.quality === "4k" ? "selected" : ""}>4K</option>
                    </select>
                </label>
            </div>
            <small>Use the server ID and quality from Seerr. Import from Seerr to fill these in automatically.</small>
        </div>
        <label class="toggle">
            <span>Enabled<small>Use this instance to handle reports.</small></span>
            <input type="checkbox" role="switch" name="enabled" ${instance?.enabled === false ? "" : "checked"}>
        </label>`;
}

/**
 * @brief Convert a service form into a connection test or save request.
 * @param {HTMLFormElement} form Service editor.
 * @return {object} Current draft with the original ID on edits.
 */
export function readConnection(form)
{
    const fields = form.elements;
    const values = { url: fields.url.value.trim(), key: fields.key.value };
    const [service, original] = form.dataset.name.split("/");

    if (isManager(service))
    {
        values.service = service;
        values.id = Number(fields.id.value);
        values.name = fields.name.value;
        values.quality = fields.quality.value;
        values.enabled = fields.enabled.checked;
        if (original !== undefined)
        {
            values.original_id = Number(original);
        }
    }
    return values;
}

/**
 * @brief Offer discovery only after saving Seerr credentials.
 * @return {string} Discovery action.
 */
export function discoverButton()
{
    if (!data.services.seerr?.configured)
    {
        return "";
    }
    return `<button class="outline" data-action="discover">${icon("search", 16)}Find in Seerr</button>`;
}

/**
 * @brief Require fresh credentials when a discovered address changes.
 * @param {HTMLFieldSetElement} row One discovered instance.
 * @return {void}
 */
export function updateCandidate(row)
{
    const { selected, url, key } = row.elements;
    url.disabled = key.disabled = !selected.checked;
    key.required = row.dataset.hasKey !== "true" || url.value.trim() !== url.defaultValue;
    key.placeholder = key.required ? "Paste API key" : "Use the key from Seerr";
}

/**
 * @brief Show the address and routing details before the administrator opts in.
 * @param {object} instance Discovered media manager.
 * @return {string} Import selection or existing instance label.
 */
function candidate(instance)
{
    const existing = instance.existing || instance.conflict;
    const saved = instance.conflict ? "Check saved mapping" : "Already saved";
    const style = instance.conflict ? "attention" : "success";
    const hint = instance.has_key ? "Key available in Seerr" : "API key required";
    const fields = existing ? "" : `<div class="candidate-fields">
        <label>Server URL
            <input disabled type="url" name="url" value="${esc(instance.url)}" required maxlength="2048" autocomplete="off" spellcheck="false">
        </label>
        <label>API key
            <input disabled type="password" name="key" maxlength="1024" autocomplete="new-password">
            <small>Enter the API key if you change the address.</small>
        </label>
    </div>`;

    return `<fieldset class="candidate" data-service="${esc(instance.service)}" data-server-id="${esc(instance.id)}" data-has-key="${Boolean(instance.has_key)}">
        <label class="candidate-title">
            ${serviceLogo(instance.service)}
            <span>
                <strong>${esc(instance.name)}</strong>
                <small>${mapping(instance)}</small>
                <small>${esc(instance.url)}</small>
                <small class="${existing ? style : ""}">${existing ? saved : hint}</small>
            </span>
            ${existing ? icon(instance.conflict ? "alert" : "check", 17) : '<input type="checkbox" name="selected">'}
        </label>
        ${fields}
    </fieldset>`;
}

/**
 * @brief Read Seerr without keeping an unsaved selection outside the dialog.
 * @param {string} summary Automatic setup results after a Seerr save.
 * @return {Promise<void>}
 */
export async function discover(summary = "")
{
    const title = `${serviceLogo("seerr")} Find in Seerr`;
    dialog(title, `<div id="discovery" class="stack">
        <p role="status" class="test-result">Looking for Radarr and Sonarr instances…</p>
    </div>`);
    const preview = $("#discovery");
    let result;
    try
    {
        result = await api("discover", {});
    }
    catch (error)
    {
        if (error.code === 401 || (modal.open && preview.isConnected))
        {
            throw error;
        }
        return;
    }

    if (modal.open && preview.isConnected)
    {
        const note = summary ? `<div class="callout">${esc(summary)}</div>` : "";
        dialog(title, `<div id="discovery">${note}${importForm(result)}</div>`);
    }
}

/**
 * @brief Preview discovered servers without exposing their keys.
 * @param {object} result Discovery response.
 * @return {string} Import dialog body.
 */
export function importForm(result)
{
    const { instances, errors } = result;
    const canImport = instances.some(instance => !instance.existing && !instance.conflict);
    const empty = instances.length ? "Review your existing connections below." : "No instances found.";
    const hint = canImport ? "Choose the servers to test and import. Existing connections stay unchanged." : empty;

    return `<form id="import-form" method="post" class="stack">
        <p>${hint}</p>
        ${instances.some(item => item.conflict) ? "<p>Some saved IDs have a different address or quality in Seerr. Check these in Connections before making changes.</p>" : ""}
        ${errors.map(message => `<small class="error">${esc(message)}</small>`).join("")}
        ${instances.map(candidate).join("")}
        <p class="test-result" role="status"></p>
        <div class="actions">
            <button type="button" class="link" data-action="close">${canImport ? "Cancel" : "Close"}</button>
            ${canImport ? '<button class="primary">Test and import selected</button>' : ""}
        </div>
    </form>`;
}

/**
 * @brief Submit only selected IDs and explicitly entered keys.
 * @param {HTMLFormElement} form Import preview.
 * @return {object} Instance import request.
 */
export function readImport(form)
{
    const instances = [];
    for (const row of form.querySelectorAll(".candidate"))
    {
        const { selected, url, key } = row.elements;
        if (!selected?.checked)
        {
            continue;
        }

        const instance = { service: row.dataset.service, id: Number(row.dataset.serverId), url: url.value.trim() };
        if (key.value)
        {
            instance.key = key.value;
        }
        instances.push(instance);
    }
    if (!instances.length)
    {
        throw new Error("Choose at least one instance to import.");
    }
    if (instances.length > 64)
    {
        throw new Error("Import up to 64 instances at a time.");
    }
    return { instances };
}
