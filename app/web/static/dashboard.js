/**
 * @brief Dashboard navigation, service checks and report actions.
 */

import { icon } from "./icons.js";
import { $, ago, checks, data, dialog, esc, filters, modal, notice, shell, update } from "./ui.js";
import { accountForm, brand, login, setupAccount, setupFinish, setupServer, setupServices, setupBlocked } from "./account.js";
import { api, submitAccount } from "./session.js";
import { overview } from "./overview.js";
import { reports, reportDialog, reportList } from "./reports.js";
import { connections, serviceDialog } from "./connections.js";
import { discover, readConnection, readImport, savedServices, updateCandidate } from "./instances.js";
import { rules, readRules } from "./rules.js";
import { editWebhooks, hookSummary, loadSeerrPayload, showSecret, updateWebhooks, webhooks } from "./webhooks.js";

const REFRESH_INTERVAL_MS = 15000;

const pages =
{
    overview: { title: "Overview",     view: overview,    group: "Workspace" },
    review:   { title: "Review queue", view: reports,     group: "Workspace" },
    activity: { title: "Activity",     view: reports,     group: "Workspace" },
    services: { title: "Connections",  view: connections, group: "Configuration" },
    rules:    { title: "Rules",        view: rules,       group: "Configuration" },
    webhooks: { title: "Webhooks",     view: webhooks,    group: "Configuration" }
};

const setupNavigation =
{
    "setup-server": setupServer,
    "setup-later":  setupServices,
    "setup-back":   setupServices,
    "setup-next":   setupFinish
};

let generation = 0;
let lastUpdated;
let refreshing = false;
let queuedRefresh = false;
let setupStep = setupServer;

/**
 * @brief Match the URL fragment to a registered page.
 * @return {string} Active page key.
 */
function page()
{
    const key = location.hash.slice(1);
    return Object.hasOwn(pages, key) ? key : "overview";
}

/**
 * @brief Clear private data and invalidate outstanding view updates.
 * @param {string} message Reason for requesting a new sign in.
 * @return {void}
 */
function signIn(message = "")
{
    generation++;
    setupStep = setupServer;
    queuedRefresh = false;
    resetFilters();
    update(null);
    for (const name of Object.keys(checks))
    {
        delete checks[name];
    }

    modal.close();
    $("#notice").className = "";
    document.title = "Sign in · Remediarr";
    shell.innerHTML = login();
    $(".form-error").textContent = message;
}

/**
 * @brief Resume setup or restore the dashboard from a valid session.
 * @return {Promise<void>}
 */
async function start()
{
    // Discard old launcher links on upgrade.
    if (location.hash.startsWith("#token="))
    {
        history.replaceState(null, "", location.pathname);
    }

    try
    {
        const status = await api("auth/status");
        if (status.setup)
        {
            document.title = "Set up Remediarr";
            shell.innerHTML = status.local_only ? setupBlocked() : setupAccount(status.code_required);
        }
        else if (status.authenticated)
        {
            await refresh();
        }
        else
        {
            signIn();
        }
    }
    catch (error)
    {
        signIn(error.message);
    }
}

/**
 * @brief Build the sidebar from the page registry.
 * @param {string} active Current page key.
 * @return {string} Navigation links grouped in registration order.
 */
function navigation(active)
{
    const groups = new Map();
    const count = data.activity.filter(row => row.status === "review").length;

    for (const [key, item] of Object.entries(pages))
    {
        if (!groups.has(item.group))
        {
            groups.set(item.group, [`<div class="caption">${item.group}</div>`]);
        }

        const current = key === active ? 'aria-current="page"' : "";
        const counter = key === "review" && count ? `<b class="count">${count}</b>` : "";
        groups.get(item.group).push(`<a href="#${key}" ${current}>${icon(key)} ${item.title}${counter}</a>`);
    }

    return Array.from(groups.values()).flat().join("");
}

/**
 * @brief Rebuild the sidebar and selected page.
 * @return {void}
 */
function layout()
{
    if (!data)
    {
        return;
    }

    if (!data.setup_complete)
    {
        document.title = "Set up Remediarr";
        shell.innerHTML = setupStep();
        return;
    }

    const key = page();
    const title = pages[key].title;
    const controls = key === "rules"
        ? '<button class="primary" form="rules-form">Save changes</button>'
        : `<span id="time"></span><button class="outline" data-action="refresh">${icon("refresh", 16)} Refresh</button>`;

    document.title = title + " · Remediarr";
    shell.innerHTML = `
        <div class="app">
            <aside id="sidebar">
                <a class="home" href="#overview">${brand()}</a>
                <nav>${navigation(key)}</nav>
                <footer>
                    <a href="https://github.com/ajayvarghese2000/remediarr" target="_blank" rel="noopener noreferrer">GitHub ${icon("external", 16)}</a>
                    <button data-action="account">${icon("shield", 17)} Account</button>
                    <button data-action="logout">${icon("logout", 17)} Sign out</button>
                    <div class="version"><span class="dot"></span>Remediarr v${esc(data.version)}</div>
                </footer>
            </aside>
            <button class="scrim" data-action="menu" aria-label="Close navigation"></button>
            <main class="content">
                <header>
                    <button class="mobile icon-btn" data-action="menu" aria-label="Open navigation">${icon("menu", 22)}</button>
                    <h1>${title}</h1>
                    ${controls}
                </header>
                <div id="view"></div>
            </main>
        </div>`;
    paint();
}

/**
 * @brief Refresh the time labels without redrawing the list.
 * @return {void}
 */
function updateTimes()
{
    const time = $("#time");
    if (time)
    {
        time.textContent = "Updated " + ago(lastUpdated).toLowerCase();
    }

    for (const node of document.querySelectorAll(".age[data-updated]"))
    {
        node.textContent = ago(Number(node.dataset.updated));
    }
}

/**
 * @brief Render the selected view.
 * @return {void}
 */
function paint()
{
    $("#view").innerHTML = pages[page()].view();
    updateTimes();
}

/**
 * @brief Test a saved service connection.
 * @param {string} name Registered service key.
 * @return {Promise<void>}
 */
async function checkService(name)
{
    const service = savedServices()[name];
    if (!service.configured || service.enabled === false)
    {
        delete checks[name];
        return;
    }

    const requestGeneration = generation;
    const { url, id, quality, enabled } = service;
    let result;
    try
    {
        result = service.service
            ? await api("instances/test", { service: service.service, id, original_id: id, name: service.name, url, quality, enabled })
            : await api(`services/${name}/test`, { url });
    }
    catch (error)
    {
        if (error.code === 401)
        {
            throw error;
        }
        result = { ok: false, message: error.message };
    }

    // The service address may have changed during the request.
    if (generation === requestGeneration && data && savedServices()[name]?.url === service.url)
    {
        checks[name] = result;
    }
}

/**
 * @brief Update the dashboard from the server.
 * @param {boolean} probe Test connections on demand and at sign in.
 * @return {Promise<void>}
 */
async function refresh(probe = true)
{
    if (refreshing)
    {
        // A save can complete while the previous checks are still running.
        queuedRefresh = true;
        return;
    }

    refreshing = true;
    const requestGeneration = generation;
    const button = $('[data-action="refresh"]');
    if (button)
    {
        button.disabled = true;
    }

    try
    {
        const state = await api("state");
        if (requestGeneration !== generation)
        {
            return;
        }

        const firstLoad = !data;
        const changed = firstLoad || JSON.stringify(state) !== JSON.stringify(data);
        if (firstLoad && !state.setup_complete && state.security.base_url)
        {
            setupStep = setupServices;
        }
        update(state);
        lastUpdated = Date.now() / 1000;

        // Keep unsaved form values and open reports intact.
        const editing = page() === "rules" || $("#webhook-form[data-dirty], #webhook-form[data-busy]") || (modal.open && !$("#discovery"));
        if (firstLoad || !state.setup_complete || !$("#view") || (!editing && (changed || probe)))
        {
            layout();
        }
        else
        {
            updateTimes();
        }

        if (probe && state.setup_complete)
        {
            const services = savedServices();
            for (const key of Object.keys(checks))
            {
                if (!services[key])
                {
                    delete checks[key];
                }
            }
            await Promise.all(Object.keys(services).map(checkService));

            const showChecks = page() === "overview" || page() === "services";
            if (requestGeneration === generation && data?.setup_complete && (!modal.open || $("#discovery")) && showChecks)
            {
                paint();
            }
        }
    }
    catch (error)
    {
        if (requestGeneration !== generation)
        {
            return;
        }
        if (data && error.code !== 401)
        {
            notice(error.message, true);
        }
        else
        {
            signIn(error.message);
        }
    }
    finally
    {
        refreshing = false;
        if (button)
        {
            button.disabled = false;
        }
        if (queuedRefresh)
        {
            queuedRefresh = false;
            refresh();
        }
    }
}

/**
 * @brief Prevent repeat clicks while a request is pending.
 * @param {HTMLButtonElement|null} button Control to lock during the request.
 * @param {Function} operation Form submission or dashboard action.
 * @return {Promise<void>}
 */
async function run(button, operation)
{
    if (button?.disabled)
    {
        return;
    }
    if (button)
    {
        button.disabled = true;
    }

    try
    {
        await operation();
    }
    catch (error)
    {
        if (error.code === 401 && data)
        {
            signIn(error.message);
            return;
        }
        if (error.code === 409 && $("#setup-form"))
        {
            signIn(error.message);
            return;
        }

        // A stale review must be reopened with the new action.
        if (error.code === 409 && modal.querySelector("[data-id]"))
        {
            modal.close();
            await refresh(false);
        }

        const output = modal.open ? modal.querySelector(".test-result, .error[role=alert]") : $(".form-error");
        if (output)
        {
            output.textContent = error.message;
            output.classList.add("error");
        }
        else
        {
            notice(error.message, true);
        }
    }
    finally
    {
        if (button)
        {
            button.disabled = false;
        }
    }
}

/**
 * @brief Check that a result still belongs to the current draft.
 * @param {HTMLFormElement} form Connection details.
 * @param {object} values Submitted connection details.
 * @return {boolean} True if all fields are unchanged.
 */
function matchesDraft(form, values)
{
    return form.isConnected && modal.open && JSON.stringify(readConnection(form)) === JSON.stringify(values);
}

/**
 * @brief Test or save the selected service.
 * @param {HTMLFormElement} form Connection details.
 * @param {boolean} test Check credentials without saving.
 * @return {Promise<void>}
 */
async function saveService(form, test)
{
    const name = form.dataset.name;
    const values = readConnection(form);
    const path = values.service ? "instances" : "services/" + name;
    const requestGeneration = generation;

    const output = form.querySelector(".test-result");
    output.className = "test-result";
    output.textContent = test ? "Testing connection…" : "Saving…";

    const action = test ? "test" : "save";
    let result;
    try
    {
        result = await api(path + "/" + action, values);
    }
    catch (error)
    {
        // A test can finish after the user has edited or closed the form.
        if (error.code === 401 || !test || matchesDraft(form, values))
        {
            throw error;
        }
        return;
    }

    if (test)
    {
        if (!matchesDraft(form, values))
        {
            return;
        }
        output.classList.add(result.ok ? "success" : "error");
        output.textContent = result.ok ? `Connected in ${result.ms} ms` : result.message;
        return;
    }

    if (!data || requestGeneration !== generation)
    {
        return;
    }

    delete checks[name];
    const saved = (values.name || data.services[name].name) + " settings saved";
    const summary = hookSummary(result.hooks);
    if (name === "seerr" && modal.open && form.isConnected)
    {
        await Promise.all([discover([saved, summary].filter(Boolean).join(" · ")), refresh()]);
        return;
    }
    if (form.isConnected)
    {
        modal.close();
    }
    notice([saved, summary].filter(Boolean).join(" · "));
    await refresh();
}

/**
 * @brief Import explicitly selected servers after the server tests them.
 * @param {HTMLFormElement} form Discovery preview.
 * @return {Promise<void>}
 */
async function importInstances(form)
{
    const values = readImport(form);
    const requestGeneration = generation;
    const status = form.querySelector(".test-result");
    status.className = "test-result";
    status.textContent = "Testing selected instances…";
    const result = await api("instances/import", values);

    if (requestGeneration !== generation)
    {
        return;
    }
    if (form.isConnected)
    {
        modal.close();
    }
    notice(["Instances imported", hookSummary(result.hooks)].filter(Boolean).join(" · "));
    await refresh();
}

/**
 * @brief Confirm automatic file removal before saving the rules.
 * @param {HTMLFormElement} form Replacement rules.
 * @return {Promise<void>}
 */
async function saveRules(form)
{
    const next = readRules(form);
    const automaticReplacement = !next.review && !next.search_only;

    if (automaticReplacement && (data.rules.review || data.rules.search_only))
    {
        if (!window.confirm("New reports will run automatically and may delete media before a replacement is found. Continue?"))
        {
            return;
        }
    }

    const result = await api("rules", next);
    if (data)
    {
        data.rules = next;
        data.hooks = result.hooks || data.hooks;
        paint();
        notice(["Rules saved", hookSummary(result.hooks)].filter(Boolean).join(" · "));
    }
}

/**
 * @brief Copy a webhook setting to the clipboard.
 * @param {string} id Element containing a webhook URL or payload.
 * @return {Promise<void>}
 */
async function copyText(id)
{
    const element = document.getElementById(id);

    try
    {
        await navigator.clipboard.writeText(element.textContent);
        notice("Copied to clipboard");
    }
    catch
    {
        window.getSelection().selectAllChildren(element);
        notice("Text selected. Use your keyboard to copy.");
    }
}

/**
 * @brief Clear the activity and review filters.
 * @return {void}
 */
function resetFilters()
{
    filters.text = "";
    filters.status = "";
    filters.media = "";
    filters.page = 0;
}

/**
 * @brief Run the command assigned to a dashboard button.
 * @param {DOMStringMap} options Data attributes of the selected control.
 * @return {Promise<void>}
 */
async function handleAction(options)
{
    const { action, id, name } = options;
    if (Object.hasOwn(setupNavigation, action))
    {
        setupStep = setupNavigation[action];
        layout();
        window.scrollTo(0, 0);
        return;
    }

    switch (action)
    {
        case "refresh":
            await refresh();
            break;

        case "reconcile":
        {
            const result = await api("reconcile", {});
            notice(`${result.confirmed} confirmed · ${result.waiting} waiting · ${result.expired} expired · ${result.errors} errors`);
            await refresh(false);
            break;
        }

        case "account":
            dialog("Account", accountForm(data.username));
            break;

        case "setup-skip":
        case "setup-done":
            await api("auth/complete", {});
            setupStep = setupServer;
            update(null);
            await refresh();
            break;

        case "check-service":
            await checkService(name);
            if (data && checks[name] && savedServices()[name])
            {
                const result = checks[name];
                notice(savedServices()[name].name + " · " + result.message, !result.ok);
                if (page() === "services")
                {
                    paint();
                }
            }
            break;

        case "connections":
            location.hash = "services";
            break;

        case "discover":
            await discover();
            break;

        case "check-hooks":
        case "setup-hooks":
            if (await updateWebhooks(action === "setup-hooks" ? "setup" : "check"))
            {
                paint();
            }
            break;

        case "reveal-secret":
        {
            const form = $("#webhook-form");
            const secret = await api("webhooks/secret", {});
            if (form.isConnected && !modal.open)
            {
                showSecret(secret);
            }
            break;
        }

        case "logout":
            await api("auth/logout", {});
            signIn();
            break;

        case "menu":
            $(".app").classList.toggle("expanded");
            break;

        case "close":
            modal.close();
            break;

        case "confirm":
            reportDialog(id, true);
            break;

        case "test":
        {
            const form = $("#service-form");
            if (form.reportValidity())
            {
                await saveService(form, true);
            }
            break;
        }

        case "disconnect":
            if (!window.confirm("Disable this integration? This can change how Remediarr handles replacements."))
            {
                return;
            }
            await api(`services/${name}`, undefined, "DELETE");
            modal.close();
            notice("Integration disabled");
            await refresh();
            break;

        case "approve":
        case "dismiss":
        {
            const result = await api(`reports/${id}/${action}`, {});
            if (modal.querySelector("[data-id]")?.dataset.id === id)
            {
                modal.close();
            }
            notice(result.detail);
            await refresh(false);
            break;
        }

        case "clear":
            resetFilters();
            paint();
            break;

        case "prev":
        case "next":
            filters.page = Math.max(0, filters.page + (action === "next" ? 1 : -1));
            $("#results").innerHTML = reportList();
            window.scrollTo(0, 0);
            break;
    }
}

document.addEventListener("input", event =>
{
    const target = event.target;
    if (target.type === "search" || target.dataset.filter)
    {
        const field = target.type === "search" ? "text" : target.dataset.filter;
        filters[field] = target.value;
        filters.page = 0;
        $("#results").innerHTML = reportList();
    }

    const service = target.closest("#service-form");
    if (service)
    {
        const { url, key } = service.elements;
        key.required = !url.defaultValue || url.value.trim() !== url.defaultValue || key.dataset.saved !== "true";
        $(".test-result").textContent = "";
    }

    const row = target.closest(".candidate");
    if (row)
    {
        updateCandidate(row);
    }

    const form = target.closest("#webhook-form");
    if (form)
    {
        editWebhooks(form);
    }
});

document.addEventListener("submit", event =>
{
    event.preventDefault();
    const form = event.target;

    run(event.submitter, async () =>
    {
        switch (form.getAttribute("id"))
        {
            case "login-form":
            case "setup-form":
            case "account-form":
                form.querySelector(".form-error").textContent = "";
                await submitAccount(form);
                form.reset();
                if (form.id === "account-form")
                {
                    signIn();
                    notice("Account updated. Sign in again.");
                }
                else
                {
                    generation++;
                    await refresh();
                }
                break;

            case "service-form":
                await saveService(form, false);
                break;

            case "import-form":
                await importInstances(form);
                break;

            case "webhook-form":
                if (await updateWebhooks("config"))
                {
                    if (!data.setup_complete)
                    {
                        setupStep = setupServices;
                    }
                    await refresh(false);
                }
                break;

            case "rules-form":
                await saveRules(form);
                break;
        }
    });
});

document.addEventListener("toggle", event =>
{
    if (event.target.id === "manual-seerr")
    {
        loadSeerrPayload(event.target);
    }
}, true);

document.addEventListener("click", event =>
{
    const button = event.target.closest("button, a");
    if (!button)
    {
        return;
    }

    if (button.matches("nav a, .home"))
    {
        $(".app").classList.remove("expanded");
        return;
    }

    const { row, service, copy, action } = button.dataset;
    if (row)
    {
        reportDialog(row);
    }
    else if (service)
    {
        serviceDialog(service);
    }
    else if (copy)
    {
        run(button, () => copyText(copy));
    }
    else if (action)
    {
        run(button, () => handleAction(button.dataset));
    }
});

window.addEventListener("hashchange", () =>
{
    modal.close();
    resetFilters();
    layout();
    window.scrollTo(0, 0);
});

document.addEventListener("keydown", event =>
{
    if (event.key === "Escape")
    {
        $(".app")?.classList.remove("expanded");
    }
});

modal.addEventListener("close", () =>
{
    if (!modal.open)
    {
        modal.replaceChildren();
    }
});

setInterval(() =>
{
    if (!data?.setup_complete || document.hidden || modal.open || page() === "rules" || $("#webhook-form[data-dirty], #webhook-form[data-busy], .manual[open]"))
    {
        return;
    }

    if (!document.activeElement?.closest("input, select, textarea"))
    {
        refresh(false);
    }
}, REFRESH_INTERVAL_MS);

start();
