/**
 * @brief Issue types, replacement settings and keyword lists.
 */

import { data, esc } from "./ui.js";

const ISSUE_TYPES =
{
    1: "Video",
    2: "Audio",
    3: "Subtitles",
    4: "Other"
};

const KEYWORD_GROUPS =
{
    video:     "Video",
    audio:     "Audio",
    subtitles: "Subtitles",
    wrong:     "Wrong title",
    other:     "Other"
};

/**
 * @brief Set a switch from the stored rule.
 * @param {string} name Rule key.
 * @param {string} title Switch label.
 * @param {string} hint Description.
 * @return {string} Switch markup.
 */
function toggle(name, title, hint)
{
    const checked = data.rules[name] ? "checked" : "";

    return `<label class="toggle">
        <span><strong>${title}</strong><small>${hint}</small></span>
        <input type="checkbox" role="switch" name="${name}" ${checked}>
    </label>`;
}

/**
 * @brief Select reports by Seerr issue type.
 * @return {string} Issue type checkboxes.
 */
function issueTypes()
{
    let html = "";

    for (const [id, label] of Object.entries(ISSUE_TYPES))
    {
        const checked = data.rules.issue_types.includes(Number(id)) ? "checked" : "";
        html += `<label><input type="checkbox" name="issue_types" value="${id}" ${checked}>${label}</label>`;
    }

    return html;
}

/**
 * @brief Populate one set of keyword lists.
 * @param {string} media Movie or TV key prefix.
 * @return {string} Keyword fields.
 */
function keywordLists(media)
{
    const title = media === "movie" ? "Movie" : "TV";
    let html = "";

    for (const [key, label] of Object.entries(KEYWORD_GROUPS))
    {
        const name = media + "_" + key;
        html += `<label>${label}<textarea name="${name}" rows="2" maxlength="2048">${esc(data.rules.keywords[name])}</textarea></label>`;
    }

    return `<details><summary>${title} keywords</summary>${html}</details>`;
}

/**
 * @brief Load the current replacement and notification settings.
 * @return {string} Rules form.
 */
export function rules()
{
    const imports = data.security?.automatic && data.security.base_url
        ? "Saving this option sets up missing import webhooks. Review existing ones in Webhooks."
        : "Configure import webhooks in Webhooks.";

    return `<form id="rules-form" class="stack settings">
        <section class="panel">
            <div class="panel-heading"><h2>Processing</h2></div>
            <div class="issue-types">
                <strong>Accepted issue types</strong>
                <small>Only process these categories from Seerr. Skipped issues stay open.</small>
                <div>${issueTypes()}</div>
            </div>
            ${toggle("search_only", "Search only", "Keep existing files and skip blocklisting. A search may find no upgrade if the current file meets your quality profile.")}
            ${toggle("review", "Require manual approval", "Hold new reports in the review queue. Turning this off lets matching reports trigger file removal automatically.")}
            ${toggle("by_type", "Use Seerr issue type", "Use Video, Audio or Subtitles for replacements. Ignore keyword lists.")}
            ${toggle("manual_other", "Leave Other reports open", "Flag Other reports for manual investigation in Seerr. Leave off to run a search and keep the file.")}
            ${toggle("blocklist", "Blocklist bad releases", "Try to mark the original download as failed before a replacement search.")}
            ${toggle("cleanup_queue", "Remove matching queue items", "During replacement, cancel and blocklist matching in-progress downloads. Leave off to keep ongoing downloads. Search only always skips this.")}
            ${toggle("confirm_import", "Wait for an import", "Keep supported issues open until Sonarr or Radarr confirms the import. " + imports)}
            <label class="toggle">
                <span><strong>Import window in days</strong><small>Stop tracking unconfirmed imports after this many days. The issue stays open.</small></span>
                <input type="number" name="pending_days" min="1" max="90" value="${esc(data.rules.pending_days)}" required>
            </label>
            <label class="toggle">
                <span><strong>Cooldown in seconds</strong><small>Minimum time between actions on the same issue.</small></span>
                <input type="number" name="cooldown" min="0" max="86400" value="${esc(data.rules.cooldown)}" required>
            </label>
            <label class="toggle">
                <span><strong>Replacement cooldown in seconds</strong><small>Prevent a second report from replacing the same movie or episode in the same library. Set to 0 to disable.</small></span>
                <input type="number" name="media_cooldown" min="0" max="86400" value="${esc(data.rules.media_cooldown)}" required>
            </label>
        </section>
        <section class="panel">
            <div class="panel-heading"><h2>Seerr updates</h2></div>
            ${toggle("comment", "Post comments", "Ask which version is affected, repeat the choices for unclear replies and explain actions in Seerr.")}
            ${toggle("close", "Close handled issues", "Ask Seerr to resolve reports after processing.")}
        </section>
        <section class="panel">
            <div class="panel-heading"><h2>Keyword matching</h2></div>
            <div class="keywords">
                <p>Separate phrases with commas. Add “fake” or “bad quality” to Video to request replacements for those reports. Only wrong-title phrases are specific to movies or TV. Other groups match across both lists.</p>
                ${keywordLists("movie")}
                ${keywordLists("tv")}
            </div>
        </section>
        <div class="actions">
            <button type="reset" class="outline">Reset form</button>
            <button class="primary">Save changes</button>
        </div>
    </form>`;
}

/**
 * @brief Validate the issue selection and keyword lists before saving.
 * @param {HTMLFormElement} form Rules form.
 * @return {object} Settings for the rules endpoint.
 */
export function readRules(form)
{
    const values = new FormData(form);
    const result = {};

    // FormData omits unchecked switches.
    for (const [name, value] of Object.entries(data.rules))
    {
        if (typeof value === "boolean")
        {
            result[name] = values.has(name);
        }
        else if (typeof value === "number")
        {
            result[name] = Number(values.get(name));
        }
    }

    result.issue_types = values.getAll("issue_types").map(Number);
    if (!result.issue_types.length)
    {
        throw new Error("Select at least one issue type.");
    }

    result.keywords = {};
    for (const name of Object.keys(data.rules.keywords))
    {
        const value = values.get(name).trim();
        if (!/[^,\s]/.test(value))
        {
            throw new Error("Enter a phrase in each keyword list.");
        }

        result.keywords[name] = value;
    }

    return result;
}
