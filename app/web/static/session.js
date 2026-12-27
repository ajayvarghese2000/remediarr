/**
 * @brief Send a dashboard request with the current session cookie.
 * @param {string} path Endpoint relative to /ui/api/.
 * @param {object} [body] JSON request body.
 * @param {string} [method] HTTP method.
 * @return {Promise<object>} Decoded server response.
 */
export async function api(path, body, method = body === undefined ? "GET" : "POST")
{
    const response = await fetch("api/" + path,
    {
        method,
        credentials: "same-origin",
        headers:
        {
            "X-Remediarr": "1",
            "Content-Type": "application/json"
        },
        body: JSON.stringify(body),
        cache: "no-store",
        redirect: "error"
    });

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
 * @brief Validate an account form and send the credentials once.
 * @param {HTMLFormElement} form Sign in, setup or account form.
 * @return {Promise<object>} Server acknowledgement.
 */
export async function submitAccount(form)
{
    const values = Object.fromEntries(new FormData(form));
    if (form.elements.remember)
    {
        values.remember = form.elements.remember.checked;
    }

    if (form.elements.confirm && values.password !== values.confirm)
    {
        form.elements.confirm.focus();
        throw new Error("The passwords do not match.");
    }

    const action = form.id.replace("-form", "");
    return api("auth/" + action, values);
}
