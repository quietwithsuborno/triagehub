/* TriageHub: shared code for talking to the API. Every page loads this file.
   Pages call api("/tickets/") and get the data back; this file adds the login
   token, renews it when it runs out, and turns errors into readable messages. */

const API_BASE = "/api/v1";
const LOGIN_PAGE = "/app/login/";
// Where to go after login when there is no safe "next" page.
const HOME_PAGE = "/app/";

// Tokens live in sessionStorage, so closing the tab logs out (decision 7-3).
const ACCESS_KEY = "triagehub.access";
const REFRESH_KEY = "triagehub.refresh";

function saveTokens(access, refresh) {
  sessionStorage.setItem(ACCESS_KEY, access);
  // Refreshing gives only a new access token, so keep the old refresh token.
  if (refresh) {
    sessionStorage.setItem(REFRESH_KEY, refresh);
  }
}

function clearTokens() {
  sessionStorage.removeItem(ACCESS_KEY);
  sessionStorage.removeItem(REFRESH_KEY);
}

function isLoggedIn() {
  return sessionStorage.getItem(REFRESH_KEY) !== null;
}

/* Where to go after login. Only a page of our own app is allowed (decision
   7D-5); anything else, like "https://evil.com" or "//evil.com", goes home.
   URL() reads the address the way the browser would, so tricks like
   "/app/../admin/" are seen for what they are. */
function safeNext(next) {
  if (!next) {
    return HOME_PAGE;
  }
  try {
    const url = new URL(next, window.location.origin);
    if (url.origin === window.location.origin && url.pathname.startsWith("/app/")) {
      return url.pathname + url.search + url.hash;
    }
  } catch {
    // Not an address at all.
  }
  return HOME_PAGE;
}

/* Go to the login page and remember this page, so login can come back here.
   replace(), not href: the old page leaves the history, so Back on the login
   page does not bounce between the two pages. */
function goToLogin() {
  const here = window.location.pathname + window.location.search;
  window.location.replace(LOGIN_PAGE + "?next=" + encodeURIComponent(here));
}

// An API error with its HTTP status (0 means the server could not be reached).
class ApiError extends Error {
  constructor(status, message, data) {
    super(message);
    this.status = status;
    this.data = data;
  }
}

// Used only when the server's answer has no message of its own.
const STATUS_MESSAGES = {
  400: "Please check the form and try again.",
  403: "You do not have permission to do this.",
  404: "Not found. It may have been deleted.",
  429: "Too many requests. Please wait a minute and try again.",
  500: "Something went wrong on the server.",
  503: "The AI is not available right now. Please try again in a moment.",
};

function errorMessage(status, data) {
  // Our API usually explains the problem in "detail".
  if (data && typeof data.detail === "string") {
    return data.detail;
  }
  // Form errors come per field: {"title": ["This field is required."]}.
  if (data && typeof data === "object") {
    const parts = [];
    for (const [field, value] of Object.entries(data)) {
      const text = Array.isArray(value) ? value.join(" ") : String(value);
      parts.push(field === "non_field_errors" ? text : field + ": " + text);
    }
    if (parts.length > 0) {
      return parts.join(" ");
    }
  }
  return STATUS_MESSAGES[status] || "Something went wrong (error " + status + ").";
}

// The answer as data, or null when it is empty (204) or not JSON.
async function readBody(response) {
  const text = await response.text();
  if (!text) {
    return null;
  }
  try {
    return JSON.parse(text);
  } catch {
    return null;
  }
}

// One request, with the access token when there is one and auth is on.
async function send(path, method, body, auth) {
  const headers = {};
  const access = sessionStorage.getItem(ACCESS_KEY);
  if (auth && access) {
    headers["Authorization"] = "Bearer " + access;
  }
  if (body !== undefined) {
    headers["Content-Type"] = "application/json";
  }
  try {
    return await fetch(API_BASE + path, {
      method: method,
      headers: headers,
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    throw new ApiError(0, "Cannot reach the server. Check that Docker is running.", null);
  }
}

// When several requests get 401 together, they share one refresh.
let refreshPromise = null;

function refreshAccess() {
  if (refreshPromise === null) {
    refreshPromise = (async () => {
      const refresh = sessionStorage.getItem(REFRESH_KEY);
      if (!refresh) {
        return false;
      }
      // Plain fetch, not api(): a failed refresh must not try to refresh again.
      const response = await fetch(API_BASE + "/auth/refresh/", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ refresh: refresh }),
      });
      if (!response.ok) {
        return false;
      }
      const data = await response.json();
      saveTokens(data.access);
      return true;
    })().finally(() => {
      refreshPromise = null;
    });
  }
  return refreshPromise;
}

/* Call the API and return the answer's data.
   api("/tickets/")                                   GET
   api("/tickets/", { method: "POST", body: {...} })  send data
   api("/auth/login/", { ..., auth: false })          no token, no refresh
   Throws ApiError when the answer is not a success. */
async function api(path, { method = "GET", body, auth = true } = {}) {
  let response = await send(path, method, body, auth);

  // Access token ran out: get a new one, then try once more.
  if (auth && response.status === 401 && (await refreshAccess())) {
    response = await send(path, method, body, auth);
  }

  // Still 401: the login is over (refresh token ran out, or account disabled).
  // The page is leaving, so never settle: no error flashes on screen first.
  if (auth && response.status === 401) {
    clearTokens();
    goToLogin();
    return new Promise(() => {});
  }

  const data = await readBody(response);
  if (!response.ok) {
    throw new ApiError(response.status, errorMessage(response.status, data), data);
  }
  return data;
}

// Show an error in an element. textContent, never innerHTML (decision 7-3).
function showError(element, error) {
  if (error instanceof ApiError) {
    element.textContent = error.message;
  } else {
    console.error(error);
    element.textContent = "Something went wrong. Please reload the page.";
  }
  element.hidden = false;
}