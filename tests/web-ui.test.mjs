/**
 * @brief Dashboard view tests.
 */

import test from "node:test";
import assert from "node:assert/strict";

// Initialise the document before importing the dashboard modules.
globalThis.document = { querySelector: () => null };
globalThis.location = { hash: "#overview", href: "http://localhost:8189/ui/" };

const { update, filters, esc, badge, ago } = await import("../app/web/static/ui.js");
const { reports, rows } = await import("../app/web/static/reports.js");
const { overview } = await import("../app/web/static/overview.js");
const { connections } = await import("../app/web/static/connections.js");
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
