/**
 * @brief Dashboard view tests.
 */

import test from "node:test";
import assert from "node:assert/strict";

// Initialise the document before importing the dashboard modules.
const modal = { open: true, innerHTML: "" };
globalThis.document = { querySelector: selector => selector === "#modal" ? modal : null };
globalThis.location = { hash: "#overview", href: "http://localhost:8189/ui/" };

const { update, filters, esc, badge, ago } = await import("../app/web/static/ui.js");
const { reports, rows } = await import("../app/web/static/reports.js");
const { overview } = await import("../app/web/static/overview.js");
const { connections, serviceDialog } = await import("../app/web/static/connections.js");
const { login, setupAccount, setupServices, setupFinish, accountForm } = await import("../app/web/static/account.js");
const { webhooks } = await import("../app/web/static/webhooks.js");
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
