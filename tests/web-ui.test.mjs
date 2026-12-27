/**
 * @brief Dashboard view tests.
 */

import test from "node:test";
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";

// Initialise the document before importing the dashboard modules.
const modal = { open: true, innerHTML: "" };
globalThis.document = { querySelector: selector => selector === "#modal" ? modal : null, querySelectorAll: () => [] };
globalThis.location = { hash: "#overview", href: "http://localhost:8189/ui/" };

const { update, checks, filters, esc, badge, ago } = await import("../app/web/static/ui.js");
const { reports, rows } = await import("../app/web/static/reports.js");
const { overview } = await import("../app/web/static/overview.js");
const { connections, serviceCard, serviceDialog } = await import("../app/web/static/connections.js");
const { importForm, readConnection, readImport, savedServices, updateCandidate } = await import("../app/web/static/instances.js");
const { login, setupAccount, setupServer, setupServices, setupFinish, accountForm } = await import("../app/web/static/account.js");
const { editWebhooks, hookSummary, loadSeerrPayload, showSecret, updateWebhooks, webhooks } = await import("../app/web/static/webhooks.js");
const { rules } = await import("../app/web/static/rules.js");

const base =
{
    services:
    {
        seerr:  { name: "Seerr" },
        sonarr: { name: "Sonarr" },
        radarr: { name: "Radarr" }
    },
    rules: { review: true, issue_types: [1, 2, 3, 4], keywords: {} },
    ready: false,
    activity: [],
    security: {}
};

const hd =
{
    service: "sonarr", id: 0, name: "TV HD", quality: "standard",
    url: "https://tv.local/sonarr", configured: true, enabled: true
};

const uhd = { ...hd, id: 7, name: "TV 4K", quality: "4k", url: "https://tv4k.local" };
const movie = { ...hd, service: "radarr", name: "Movies", url: "http://movies:7878" };

const item =
{
    id: "a1",
    title: 'Movie <img src="injected">',
    category: "Video",
    status: "review",
    issue: 4,
    media: "movie",
    message: "<script>alert(1)</script>",
    updated: 10
};

/**
 * @brief Isolate one input so attributes on adjacent fields cannot satisfy the test.
 * @param {string} html Form markup.
 * @param {string} name Input name.
 * @return {string} Input tag.
 */
function field(html, name)
{
    const tag = html.match(/<input\b[^>]*>/g)?.find(input => input.includes('name="' + name + '"'));
    assert.ok(tag, "Missing field " + name);
    return tag;
}

test("account creation is mandatory and only requests a setup code when needed", () =>
{
    const local = setupAccount();
    const remote = setupAccount(true);

    for (const page of [local, remote])
    {
        assert.match(page, /method="post"/);
        assert.match(field(page, "username"), /\brequired\b/);
        for (const name of ["password", "confirm"])
        {
            const input = field(page, name);
            assert.match(input, /\brequired\b/);
            assert.match(input, /minlength="12"/);
            assert.match(input, /autocomplete="new-password"/);
        }
        assert.doesNotMatch(page, /data-action="setup-(skip|next|done)"/);
    }

    assert.doesNotMatch(local, /name="setup_code"/);
    assert.match(field(remote, "setup_code"), /\brequired\b/);
});

test("sign in uses a password and remembering the session is opt-in", () =>
{
    const page = login();
    assert.match(page, /method="post"/);
    assert.match(field(page, "username"), /\brequired\b/);
    assert.match(field(page, "password"), /autocomplete="current-password"/);
    assert.match(field(page, "password"), /\brequired\b/);
    assert.doesNotMatch(page, /name="(token|setup_code|confirm)"/);

    for (const form of [page, setupAccount()])
    {
        assert.match(field(form, "remember"), /type="checkbox"/);
        assert.doesNotMatch(field(form, "remember"), /\b(checked|required)\b/);
    }
});

test("renaming an account requires the current password but no new password", () =>
{
    const username = '"><img src="injected">';
    const form = accountForm(username);
    assert.ok(field(form, "username").includes(esc(username)));
    assert.doesNotMatch(form, /<img/);
    assert.match(field(form, "current"), /\brequired\b/);
    assert.doesNotMatch(field(form, "password"), /\brequired\b/);
    assert.doesNotMatch(field(form, "confirm"), /\brequired\b/);
});

test("service setup can be skipped and the summary reflects saved settings", () =>
{
    update(base);
    assert.match(setupServices(), /data-action="setup-skip"/);
    assert.match(setupServices(), /data-action="setup-next"/);
    assert.match(setupFinish(), /Finish connecting/);
    assert.match(setupFinish(), /delete existing files/);

    const services =
    {
        seerr: { name: "Seerr", configured: true },
        sonarr: { name: "Sonarr", configured: true },
        music: { name: "<Music>", optional: true }
    };
    update({ ...base, ready: true, services, rules: { ...base.rules, search_only: true } });

    const page = setupServices();
    assert.match(page, /data-service="music"/);
    assert.match(page, /&lt;Music&gt;/);

    const summary = setupFinish();
    assert.match(summary, /Seerr, Sonarr/);
    assert.doesNotMatch(summary, /Music|delete existing files/);
    assert.match(summary, /data-action="setup-back"/);
    assert.match(summary, /data-action="setup-done"/);
});

test("saved HTTPS services can be retested and draft tests never submit the form", () =>
{
    const services =
    {
        seerr: { name: "Seerr", configured: true, url: "https://nas.local:8443/seerr", key: "saved-secret" },
        sonarr: { name: "Sonarr", configured: false, url: "", port: 8989 }
    };
    update({ ...base, services });

    const page = connections();
    assert.match(page, /data-action="check-service"[^>]*data-name="seerr"/);
    assert.doesNotMatch(page, /data-action="check-service"[^>]*data-name="sonarr"|saved-secret/);

    for (const name of Object.keys(services))
    {
        serviceDialog(name);
        const form = modal.innerHTML;
        assert.match(form, /<button type="button"[^>]*data-action="test"/);
        assert.match(form, /<button[^>]*>Save<\/button>/);
        assert.match(form, /HTTP or HTTPS/);
        assert.match(field(form, "url"), /type="url"/);
        assert.doesNotMatch(form, /saved-secret/);

        if (services[name].configured)
        {
            assert.ok(field(form, "url").includes(services[name].url));
            assert.doesNotMatch(field(form, "key"), /\brequired\b/);
        }
        else
        {
            assert.match(field(form, "key"), /\brequired\b/);
        }
    }
});

test("first launch and optional integration discovery", () =>
{
    const services = { ...base.services, music: { name: "Music", optional: true } };
    update({ ...base, services });

    assert.match(overview(), /Connect your services/);
    assert.match(connections(), /data-service="music"/);
    assert.match(rules(), /name="search_only"/);
    assert.match(rules(), /name="manual_other"/);
    assert.match(rules(), /name="media_cooldown"/);
    assert.match(webhooks(), /http:\/\/localhost:8189\/webhook\/jellyseerr/);
});

test("review filters and untrusted report content", () =>
{
    const resolved = { ...item, title: "Resolved", status: "imported" };
    update({ ...base, ready: true, activity: [item, resolved] });
    globalThis.location.hash = "#review";

    assert.match(overview(), /1 report needs review/);
    assert.doesNotMatch(reports(), /Resolved|<script>|<img src="injected"/);
    assert.ok(reports().includes(esc(item.title)));

    filters.text = "unmatched";
    assert.match(reports(), /No matching reports/);
    filters.text = "";
});

test("special episodes and empty review states", () =>
{
    globalThis.location.hash = "#review";
    update(base);
    assert.match(reports(), /No reports to review/);

    const special = { ...item, media: "tv", season: 0, episode: 2 };
    assert.match(rows([special]), /S00E02/);
    assert.match(rows([{ ...special, episode: 0 }]), /All seasons/);
});

test("report text and unknown status labels are escaped", () =>
{
    assert.equal(esc(null), "");
    assert.equal(esc(`<&"'>`), "&lt;&amp;&quot;&#39;&gt;");
    assert.match(badge("constructor"), />constructor<\/span>/);
    assert.doesNotMatch(badge('"><img>'), /<img>/);
});

test("report times use whole minutes, hours or days", context =>
{
    context.mock.method(Date, "now", () => 100000000);
    assert.equal(ago(100001), "Just now");
    assert.equal(ago(99941), "Just now");
    assert.equal(ago(99940), "1m ago");
    assert.equal(ago(96400), "1h ago");
    assert.equal(ago(13600), "1d ago");
});


test("the server step suggests a callback base and requires explicit confirmation before setup", () =>
{
    const original = location.href;
    try
    {
        location.href = "https://admin:pass@nas.local:8189/apps/remediarr/ui/?key=private#setup";
        update({ ...base, security: { automatic: true } });
        const page = setupServer();
        assert.match(page, /aria-current="step"[^>]*>\s*<span>2<\/span>Server/);
        assert.match(page, /data-action="setup-later"/);
        assert.match(page, /Saving enables webhook authentication/);
        assert.match(page, /Existing webhooks always stay unchanged/);
        assert.match(field(page, "base_url"), /value="https:\/\/nas.local:8189\/apps\/remediarr"/);
        assert.match(field(page, "base_url"), /required/);
        assert.match(field(page, "automatic"), /checked/);
        assert.doesNotMatch(page, /admin:pass|private|setup-hooks|reveal-secret/);

        const settings = webhooks();
        assert.match(settings, /data-action="check-hooks" disabled/);
        assert.match(settings, /data-action="setup-hooks" disabled/);
    }
    finally
    {
        location.href = original;
    }
});

test("HD and 4K servers use separate connection keys including ID zero", () =>
{
    const disabled = { ...uhd, id: 9, name: "Old TV", enabled: false };
    const services = { ...base.services, seerr: { name: "Seerr", configured: true } };
    update({ ...base, services, instances: [hd, movie, uhd, disabled] });
    assert.deepEqual(Object.keys(savedServices()), ["seerr", "sonarr/0", "radarr/0", "sonarr/7", "sonarr/9"]);
    for (const page of [connections(), setupServices()])
    {
        assert.match(page, /data-action="discover"/);
        assert.match(page, /data-service="sonarr"/);
        assert.match(page, /data-service="radarr"/);
        assert.match(page, /data-service="sonarr\/0"/);
        assert.match(page, /data-service="radarr\/0"/);
        assert.match(page, /4K · Seerr ID 7/);
        assert.match(page, /Disabled/);
    }
    assert.doesNotMatch(connections(), /data-name="sonarr\/9"/);
    assert.doesNotMatch(setupFinish(), /Old TV/);
    assert.match(serviceCard("radarr"), /data-service="radarr\/0"/);
    checks["sonarr/0"] = { ok: true };
    checks["sonarr/7"] = { ok: false };
    assert.match(serviceCard("sonarr"), /data-action="connections"/);
    assert.match(serviceCard("sonarr"), /1 of 2 online/);
    delete checks["sonarr/0"];
    delete checks["sonarr/7"];
});

test("instance edits preserve the original ID on remap and never render saved keys", () =>
{
    update({ ...base, instances: [{ ...hd, key: "hidden-key" }, uhd] });
    serviceDialog("sonarr/0");
    const edit = modal.innerHTML;
    assert.doesNotMatch(edit, /hidden-key/);
    assert.match(field(edit, "id"), /value="0"/);
    assert.match(field(edit, "name"), /value="TV HD"/);
    assert.match(field(edit, "enabled"), /checked/);
    assert.doesNotMatch(field(edit, "key"), /required/);

    serviceDialog("sonarr/7");
    assert.match(modal.innerHTML, /value="4k" selected/);
    serviceDialog("sonarr");
    assert.match(field(modal.innerHTML, "key"), /required/);
    assert.match(field(modal.innerHTML, "id"), /required/);
    assert.doesNotMatch(modal.innerHTML, /tv4k|TV HD/);

    const form =
    {
        dataset: { name: "sonarr/0" },
        elements:
        {
            enabled: { checked: false }, id: { value: "8" }, quality: { value: "4k" },
            name: { value: "Cinema" }, url: { value: " https://tv.local/sonarr " }, key: { value: "" }
        }
    };
    assert.deepEqual(readConnection(form),
    {
        service: "sonarr", original_id: 0, id: 8, quality: "4k",
        name: "Cinema", url: hd.url, key: "", enabled: false
    });
    form.dataset.name = "sonarr";
    assert.equal(Object.hasOwn(readConnection(form), "original_id"), false);
});

test("Seerr previews exclude existing mappings and escape untrusted labels and errors", () =>
{
    update({ ...base, instances: [movie, uhd] });
    const page = importForm(
    {
        instances:
        [
            { ...hd, has_key: false, name: "<img>", key: "sensitive" },
            { ...movie, existing: true },
            { ...uhd, existing: true, conflict: true }
        ],
        errors: ["Cannot connect <script>"]
    });
    assert.equal(page.match(/name="selected"/g).length, 1);
    assert.doesNotMatch(field(page, "selected"), /checked/);
    assert.match(page, /API key required/);
    assert.match(page, /Check saved mapping/);
    assert.match(page, /Already saved/);
    assert.match(page, /&lt;img&gt;/);
    assert.match(page, /Cannot connect &lt;script&gt;/);
    assert.doesNotMatch(page, /<script>|<img>|sensitive/);
    assert.doesNotMatch(importForm({ instances: [], errors: [] }), /Test and import selected/);
});

test("import requests contain only selected IDs and manually supplied credentials", () =>
{
    const row =
    {
        dataset: { service: "sonarr", serverId: "0", hasKey: "true" },
        elements:
        {
            selected: { checked: false },
            url: { value: hd.url, defaultValue: hd.url },
            key: { value: "" }
        }
    };
    const form = { querySelectorAll: () => [{ elements: {} }, row] };
    updateCandidate(row);
    assert.equal(row.elements.url.disabled, true);
    assert.throws(() => readImport(form), /Choose at least one/);

    row.elements.selected.checked = true;
    updateCandidate(row);
    assert.equal(row.elements.url.disabled, false);
    assert.equal(row.elements.key.required, false);
    assert.deepEqual(readImport(form), { instances: [{ service: "sonarr", id: 0, url: hd.url }] });

    row.elements.url.value = "https://replacement.local";
    updateCandidate(row);
    assert.equal(row.elements.key.required, true);
    row.elements.key.value = "manual";
    assert.deepEqual(readImport(form), { instances: [{ service: "sonarr", id: 0, url: "https://replacement.local", key: "manual" }] });

    row.elements.url.value = hd.url;
    row.dataset.hasKey = "false";
    updateCandidate(row);
    assert.equal(row.elements.key.required, true);
});

test("webhook status, manual URLs and explicit secret reveal are scoped to enabled instances", () =>
{
    const hooks =
    {
        seerr: { status: "created" },
        "radarr/0": { status: "review", message: "Existing <webhook>" },
        "sonarr/0": { status: "error", message: "Connection failed" },
        "sonarr/7": { status: "ready" }
    };
    const security =
    {
        header: "Authorization", can_reveal: true, base_url: "https://nas.local/remediarr", automatic: false,
        secret: "private-credential"
    };
    update({ ...base, hooks, security, instances: [hd, uhd, movie, { ...hd, id: 4, enabled: false }] });
    const page = webhooks();
    assert.doesNotMatch(page, /private-credential|sonarr\/4|localhost:8189|Existing <webhook>/);
    assert.match(page, /Existing &lt;webhook&gt;/);
    assert.match(page, /Check manually/);
    assert.match(page, /Issue Comment/);
    assert.match(page, /data-action="reveal-secret"/);
    assert.doesNotMatch(field(page, "automatic"), /checked/);
    assert.match(hookSummary(hooks), /1 created/);
    assert.match(hookSummary(hooks), /2 to check/);
    for (const path of ["jellyseerr", "sonarr/0", "sonarr/7", "radarr/0"])
    {
        assert.ok(page.includes(security.base_url + "/webhook/" + path));
    }

    showSecret({ header: "Authorization", value: "<temporary>" });
    assert.match(modal.innerHTML, /&lt;temporary&gt;/);
    assert.match(modal.innerHTML, /data-copy="header-value"/);
    update({ ...base, security: { ...security, can_reveal: false } });
    assert.doesNotMatch(webhooks(), /reveal-secret|private-credential/);
    assert.match(webhooks(), /WEBHOOK_HEADER_VALUE/);
});


test("the wizard and webhook editor explain loopback without blocking local servers", () =>
{
    for (const host of ["localhost", "127.0.0.1", "127.1.2.3", "[::1]"])
    {
        update({ ...base, security: { base_url: "http://" + host + ":8189" } });
        for (const page of [setupServer(), webhooks()])
        {
            assert.match(page, /Local address\./);
            assert.doesNotMatch(field(page, "base_url"), /disabled/);
        }
    }
    const hint = {};
    const form = { dataset: {}, querySelector: () => hint, elements: { base_url: { value: "http://localhost" } } };
    editWebhooks(form);
    assert.match(hint.innerHTML, /own machine or container/);
    form.elements.base_url.value = "https://127.0.0.1.example.org/remediarr";
    editWebhooks(form);
    assert.doesNotMatch(hint.innerHTML, /Local address/);
});

test("manual Seerr setup loads the complete copyable template on demand", async context =>
{
    update(base);
    const page = webhooks();
    assert.match(page, /id="manual-seerr"/);
    assert.match(page, /data-copy="seerr-payload" disabled/);
    assert.match(page, /<pre id="seerr-payload"/);
    assert.match(page, /Copy JSON/);
    const button = { disabled: true };
    const preview = {};
    const panel =
    {
        dataset: {},
        open: false,
        querySelector: selector => selector === "#seerr-payload" ? preview : button
    };
    const asset = new URL("../app/web/static/seerr-payload.json", import.meta.url);
    const payload = await readFile(asset, "utf8");
    const requests = [];
    context.mock.method(globalThis, "fetch", async url =>
    {
        requests.push(url.href);
        return new Response(requests.length === 1 ? "<html>Unavailable</html>" : payload);
    });

    await loadSeerrPayload(panel);
    assert.equal(requests.length, 0);
    panel.open = true;
    await loadSeerrPayload(panel);
    assert.ok(button.disabled);
    assert.match(preview.textContent, /retry/);
    await Promise.all([loadSeerrPayload(panel), loadSeerrPayload(panel)]);
    assert.equal(button.disabled, false);
    assert.deepEqual(JSON.parse(preview.textContent), JSON.parse(payload));
    assert.match(preview.textContent, /{{comment_message}}/);
    await loadSeerrPayload(panel);
    assert.deepEqual(requests, [asset.href, asset.href]);
});

test("a callback draft blocks checks and setup until the URL has been saved", async context =>
{
    const security = { base_url: "https://existing", automatic: true };
    update({ ...base, security, hooks: {} });
    const calls = [];
    const form =
    {
        isConnected: true,
        dataset: {},
        elements: { base_url: { value: " https://new " }, automatic: { checked: false } },
        querySelector: () => ({})
    };
    const actions = ["check-hooks", "setup-hooks"].map(action => ({ dataset: { action } }));
    context.mock.method(document, "querySelector", selector => selector === "#webhook-form" ? form : {});
    context.mock.method(document, "querySelectorAll", () => actions);
    context.mock.method(globalThis, "setTimeout", () => 0);
    context.mock.method(globalThis, "fetch", async (path, options) =>
    {
        assert.ok(actions.every(button => button.disabled));
        calls.push([path, options.method, JSON.parse(options.body)]);
        return { ok: true, json: async () => ({ ok: true, hooks: {} }) };
    });

    editWebhooks(form);
    assert.ok(actions.every(button => button.disabled));
    assert.equal(await updateWebhooks("check"), false);
    assert.equal(await updateWebhooks("setup"), false);
    assert.deepEqual(calls, []);

    assert.equal(await updateWebhooks("config"), true);
    assert.ok(actions.every(button => !button.disabled));
    assert.equal(await updateWebhooks("check"), true);
    assert.deepEqual(calls,
    [
        ["api/webhooks/config", "POST", { base_url: "https://new", automatic: false }],
        ["api/webhooks/check", "POST", {}]
    ]);
    assert.equal(await updateWebhooks("setup"), true);
    assert.deepEqual(calls.at(-1), ["api/webhooks/setup", "POST", {}]);
});
