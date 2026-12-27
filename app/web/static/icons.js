/**
 * @brief Dashboard icons and service logos.
 */

const ICONS =
{
    overview: '<rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/><rect x="3" y="14" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/>',
    review:   '<path d="M3 13 6 4h12l3 9v5a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2zM3 13h5l1 3h6l1-3h5"/>',
    activity: '<path d="M2 12h5l3-9 4 18 3-9h5"/>',
    services: '<path d="m14 5 5 5m-5-5-3 3 5 5 3-3m-3-3 5-5M3 21l5-5m-3-2 5 5 3-3-5-5z"/>',
    rules:    '<path d="M3 6h10m4 0h4M3 12h3m4 0h11M3 18h12m4 0h2"/><circle cx="15" cy="6" r="2"/><circle cx="8" cy="12" r="2"/><circle cx="17" cy="18" r="2"/>',
    webhooks: '<path d="M9 9a4.5 4.5 0 1 1 7-1M16 13a4.5 4.5 0 1 1-1 8M11 17a4.5 4.5 0 1 1-7-4M12 6l-5 10m0 1h11m0 0-5-8"/>',
    logout:   '<path d="M9 4H4v16h5m-1-8h13m-5-5 5 5-5 5"/>',
    arrow:    '<path d="M4 12h16m-7-7 7 7-7 7"/>',
    chevron:  '<path d="m9 6 6 6-6 6"/>',
    refresh:  '<path d="M20 10a8 8 0 0 0-14-4L3 9m0-5v5h5M4 14a8 8 0 0 0 14 4l3-3m0 5v-5h-5"/>',
    external: '<path d="M8 16 19 5M9 5h10v10"/>',
    check:    '<path d="m4 12 5 5L20 6"/>',
    clock:    '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
    movie:    '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M3 10h18M10 4l-4 6m11-6-4 6"/>',
    tv:       '<rect x="2" y="5" width="20" height="13" rx="2"/><path d="M8 21h8"/>',
    search:   '<circle cx="10.5" cy="10.5" r="7.5"/><path d="m16 16 5 5"/>',
    x:        '<path d="M6 6l12 12M18 6 6 18"/>',
    menu:     '<path d="M3 6h18M3 12h18M3 18h18"/>',
    copy:     '<rect x="8" y="8" width="12" height="13" rx="2"/><path d="M4 16a2 2 0 0 1-1-2V5a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2"/>',
    lock:     '<rect x="5" y="10" width="14" height="11" rx="2"/><path d="M8 10V7a4 4 0 0 1 8 0v3m-4 4v3"/>',
    alert:    '<path d="m11 4-9 15q-.5 1.5 1 1.5h18q1.5 0 1-1.5L13 4q-1-2-2 0zM12 10v4m0 3v.1"/>',
    plus:     '<path d="M4 12h16M12 4v16"/>',
    shield:   '<path d="M12 2 4 5v6q0 7 8 11 8-4 8-11V5zM8 12l3 3 5-6"/>',
    settings: '<circle cx="12" cy="12" r="3"/><path d="m10 2-1 3-3 .8-2.2-.3-2 3.4 2.2 2.3v2L2 15l2 3.5 3-.5 2 1 1 3h4l1-3 2-1 3 .5 2-3.5-2-2v-2l2-2-2-3.5-3 .5-2-1-1-3z"/>',
    eye:      '<path d="M2 12q10-16 20 0-10 16-20 0z"/><circle cx="12" cy="12" r="3"/>'
};

const LOGOS =
{
    seerr:  '<path fill="#b18aff" d="M2 19C1 6 11 0 21 3c8 2 13 12 9 20-2 4-5 7-9 7v-7l-5 6-1-6-6 5-1-7-6 3z"/><path fill="#5138ad" d="M6 19a10 10 0 1 1 20 0l-2 3-3-3-5 4-4-4-6 3z"/><circle fill="white" cx="13" cy="15" r="2.1"/><circle fill="white" cx="22" cy="15" r="2.1"/>',
    radarr: '<circle cx="16" cy="16" r="14.4" stroke="#dddfe7" stroke-width="2" fill="#2b303d"/><path d="M12 5h6l8 11-8 11h-6l8-11z" fill="#ffce3b"/><path d="M8 8v16l6-8z" fill="#f7f8fc"/>',
    sonarr: '<circle cx="16" cy="16" r="14" fill="#183446" stroke="#dce2ec" stroke-width="2"/><path d="M6 6l20 20M6 26 26 6" stroke="#53d0ea" stroke-width="3"/><circle cx="16" cy="16" r="5.6" fill="#43c5e5" stroke="white" stroke-width="1.6"/>',
    bazarr: '<rect x="2" y="5" width="28" height="22" rx="5" fill="#579ad6"/><path d="M7 16h8m3 0h7M7 21h4m3 0h11" stroke="white" stroke-width="2.5" stroke-linecap="round"/>'
};

/**
 * @brief Scale the icon to the requested pixel size.
 * @param {string} name Icon key.
 * @param {number} size Width and height in pixels.
 * @return {string} Inline SVG.
 */
export function icon(name, size = 19)
{
    const path = Object.hasOwn(ICONS, name) ? ICONS[name] : ICONS.activity;
    const pixels = Number.isFinite(size) ? size : 19;

    return `<svg class="icon" aria-hidden="true" width="${pixels}" height="${pixels}" viewBox="0 0 24 24"
        fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">${path}</svg>`;
}

/**
 * @brief Use the connection icon for services without a logo.
 * @param {string} name Service key.
 * @return {string} Inline SVG.
 */
export function serviceLogo(name)
{
    if (!Object.hasOwn(LOGOS, name))
    {
        return icon("services", 30);
    }

    return `<svg class="service-logo" aria-hidden="true" width="32" height="32" viewBox="0 0 32 32">${LOGOS[name]}</svg>`;
}
