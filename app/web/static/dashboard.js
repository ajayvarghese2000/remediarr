/**
 * @brief Dashboard navigation, service checks and report actions.
 */

import { icon } from "./icons.js";
import { $, ago, checks, data, esc, filters, modal, notice, shell, update } from "./ui.js";
import { overview } from "./overview.js";
import { reports, reportDialog, reportList } from "./reports.js";
import { connections, serviceDialog } from "./connections.js";
import { rules, readRules } from "./rules.js";
import { webhooks } from "./webhooks.js";

const REFRESH_INTERVAL_MS = 15000;
const TOKEN_KEY = "remediarr.token";

const pages =
{
    overview: { title: "Overview",     view: overview,    group: "Workspace" },
    review:   { title: "Review queue", view: reports,     group: "Workspace" },
    activity: { title: "Activity",     view: reports,     group: "Workspace" },
    services: { title: "Connections",  view: connections, group: "Configuration" },
    rules:    { title: "Rules",        view: rules,       group: "Configuration" },
    webhooks: { title: "Webhooks",     view: webhooks,    group: "Configuration" }
};

let token = readToken();
let lastUpdated;
let refreshing = false;
let queuedRefresh = false;

/**
 * @brief Read the admin token for this tab.
 * @return {string} Token from the launcher link or the current tab.
 */
function readToken()
{
    const params = new URLSearchParams(location.hash.slice(1));

    if (params.has("token"))
    {
        // Remove the token before the user can copy the dashboard URL.
        history.replaceState(null, "", location.pathname);
        return params.get("token");
    }

    return sessionStorage.getItem(TOKEN_KEY) || "";
}

/**
 * @brief Send an authenticated dashboard request.
 * @param {string} path Endpoint relative to /ui/api/.
 * @param {object} [body] JSON request body.
 * @param {string} [method] HTTP method.
 * @return {Promise<object>} Decoded server response.
 */
async function api(path, body, method = body === undefined ? "GET" : "POST")
{
    const requestToken = token;
    const response = await fetch("api/" + path,
    {
        method,
        headers:
        {
            "Authorization": "Bearer " + requestToken,
            "Content-Type": "application/json"
        },
        body: JSON.stringify(body),
        cache: "no-store",
        redirect: "error"
    });

    if (response.status === 401)
    {
        if (requestToken === token)
        {
            signIn("The admin token is invalid or has changed.");
        }
        throw new Error("Sign in to continue.");
    }

    const result = await response.json().catch(() => ({}));
    if (!response.ok)
    {
        const message = typeof result.detail === "string" ? result.detail : "The request failed. Check the server logs.";
        const error = new Error(message);
        error.code = response.status;
        throw error;
    }

    return result;
}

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
 * @brief Build the Remediarr logo.
 * @return {string} Logo and application name.
 */
function brand()
{
    return '<div class="brand"><img src="static/mark.svg" width="32" height="32" alt="">Remediarr</div>';
}

/**
 * @brief Clear the current session and display the login form.
 * @param {string} error Optional sign-in error.
 * @return {void}
 */
function signIn(error = "")
{
    token = "";
    sessionStorage.removeItem(TOKEN_KEY);
    update(null);
    for (const name of Object.keys(checks))
    {
        delete checks[name];
    }

    modal.close();
    shell.innerHTML = `
        <main class="login">
            <section class="panel login-card">
                <div class="login-art">${brand()}</div>
                <form id="login-form" class="stack">
                    <div>
                        <h1>Admin sign in</h1>
                        <p>Enter the token set in WEB_UI_TOKEN or open the private link printed at startup.</p>
                    </div>
                    <label>Admin token<input type="password" name="token" required autocomplete="current-password" autofocus></label>
                    <p class="error" role="alert">${esc(error)}</p>
                    <button class="primary">Sign in ${icon("arrow")}</button>
                </form>
            </section>
        </main>`;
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
                    <a href="https://github.com/sbcrumb/remediarr" target="_blank" rel="noopener noreferrer">GitHub ${icon("external", 16)}</a>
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
    const service = data.services[name];
    if (!service.configured)
    {
        delete checks[name];
        return;
    }

    const activeToken = token;
    const result = await api(`services/${name}/test`, { url: service.url });

    // The service address may have changed during the request.
    if (token === activeToken && data?.services[name]?.url === service.url)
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
    if (!token)
    {
        return;
    }
    if (refreshing)
    {
        // A save can complete while the previous checks are still running.
        queuedRefresh = true;
        return;
    }

    refreshing = true;
    const activeToken = token;
    const button = $('[data-action="refresh"]');
    if (button)
    {
        button.disabled = true;
    }

    try
    {
        const state = await api("state");
        if (activeToken !== token)
        {
            return;
        }

        const firstLoad = !data;
        const changed = firstLoad || JSON.stringify(state) !== JSON.stringify(data);
        update(state);
        lastUpdated = Date.now() / 1000;
        sessionStorage.setItem(TOKEN_KEY, token);

        // Keep unsaved form values and open reports intact.
        if (firstLoad || (!modal.open && page() !== "rules" && (changed || probe)))
        {
            layout();
        }
        else
        {
            updateTimes();
        }

        if (probe)
        {
            await Promise.all(Object.keys(data.services).map(checkService));

            if (data && !modal.open && (page() === "overview" || page() === "services"))
            {
                paint();
            }
        }
    }
    catch (error)
    {
        if (activeToken !== token)
        {
            return;
        }
        if (data)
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
        // A stale review must be reopened with the new action.
        if (error.code === 409 && modal.querySelector("[data-id]"))
        {
            modal.close();
            await refresh(false);
        }

        const output = modal.open && modal.querySelector(".test-result, .error[role=alert]");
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
 * @brief Test or save the selected service.
 * @param {HTMLFormElement} form Connection details.
 * @param {boolean} test Check credentials without saving.
 * @return {Promise<void>}
 */
async function saveService(form, test)
{
    const name = form.dataset.name;
    const values = Object.fromEntries(new FormData(form));
    values.url = values.url.trim();

    const output = form.querySelector(".test-result");
    output.className = "test-result";
    output.textContent = test ? "Testing connection…" : "Saving…";

    const action = test ? "test" : "save";
    const result = await api(`services/${name}/${action}`, values);
    if (test)
    {
        if (!form.isConnected || form.url.value.trim() !== values.url || form.key.value !== values.key)
        {
            return;
        }
        output.classList.add(result.ok ? "success" : "error");
        output.textContent = result.ok ? `Connected in ${result.ms} ms` : result.message;
        return;
    }

    if (form.isConnected)
    {
        modal.close();
    }

    delete checks[name];
    notice(data.services[name].name + " settings saved");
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

    await api("rules", next);
    data.rules = next;
    paint();
    notice("Rules saved");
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

        case "logout":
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

    if (target.closest("#service-form"))
    {
        $(".test-result").textContent = "";
    }
});

document.addEventListener("submit", event =>
{
    event.preventDefault();
    const form = event.target;

    run(event.submitter, async () =>
    {
        switch (form.id)
        {
            case "login-form":
                token = form.elements.token.value.trim();
                await refresh();
                break;

            case "service-form":
                await saveService(form, false);
                break;

            case "rules-form":
                await saveRules(form);
                break;
        }
    });
});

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

modal.addEventListener("close", () => modal.replaceChildren());

setInterval(() =>
{
    if (!data || document.hidden || modal.open || page() === "rules")
    {
        return;
    }

    if (!document.activeElement?.closest("input, select, textarea"))
    {
        refresh(false);
    }
}, REFRESH_INTERVAL_MS);

if (token)
{
    refresh();
}
else
{
    signIn();
}
