/* TriageHub: the frame around every page. Loaded after api.js, before each
   page's own script. On login-only pages it sends visitors without a login
   to the login page, asks the API who is logged in, and builds the top menu
   by role. Each page's script starts with: pageReady.then((me) => { ... }) */

// The two menus (decisions 7C-3 and 7D-3). Staff means agent or admin.
const STAFF_MENU = [
  ["Dashboard", "/app/dashboard/"],
  ["Tickets", "/app/tickets/"],
  ["Assistant", "/app/assistant/"],
];
const CUSTOMER_MENU = [
  ["My tickets", "/app/tickets/"],
  ["New ticket", "/app/tickets/new/"],
  ["Assistant", "/app/assistant/"],
];

// Cancel the refresh token on the server (8M, U5), forget both tokens, then
// the login page (decision 7D-4). No "next" here: after a logout, the next
// login starts at the home page. If the server cannot be reached, still log
// out here; the token then simply runs out within a day.
async function logout() {
  const refresh = sessionStorage.getItem(REFRESH_KEY);
  if (refresh) {
    try {
      await fetch(API_BASE + "/auth/logout/", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ refresh: refresh }),
      });
    } catch (error) {
      // Offline or server down: nothing more to do here.
    }
  }
  clearTokens();
  window.location.replace(LOGIN_PAGE);
}

// Fill <nav id="menu">. textContent only, never innerHTML (decision 7-3).
function buildMenu(me) {
  const menu = document.getElementById("menu");
  const items = me.is_support_staff ? STAFF_MENU : CUSTOMER_MENU;
  // The link for this page: the longest address this page starts with, so
  // /app/tickets/new/ marks "New ticket", not "My tickets" (7K).
  const here = window.location.pathname;
  const current = items
    .map(([, href]) => href)
    .filter((href) => here.startsWith(href))
    .sort((a, b) => b.length - a.length)[0];
  for (const [label, href] of items) {
    const link = document.createElement("a");
    link.href = href;
    link.textContent = label;
    if (href === current) {
      link.className = "active";
      link.setAttribute("aria-current", "page");
    }
    menu.append(link);
  }

  const who = document.createElement("span");
  who.className = "who";
  who.textContent = me.username + " \u00b7 " + me.role;
  menu.append(who);

  const button = document.createElement("button");
  button.type = "button";
  button.className = "link-button";
  button.textContent = "Log out";
  button.addEventListener("click", logout);
  menu.append(button);
}

/* Runs once per page. Gives the logged-in account (null on public pages).
   When the page must leave or cannot work, it never settles, so the page's
   own script never starts (decision 7D-2). */
async function startPage() {
  if (document.body.dataset.public === "yes") {
    return null;
  }
  if (!isLoggedIn()) {
    goToLogin();
    return new Promise(() => {});
  }
  try {
    const me = await api("/auth/me/");
    buildMenu(me);
    return me;
  } catch (error) {
    // For example the server is down: say so, and stop here.
    showError(document.getElementById("page-error"), error);
    return new Promise(() => {});
  }
}

const pageReady = startPage();

/* Back and Forward can bring a page back from the browser's memory
   (back/forward cache) without running any script again, so the login
   guard would be skipped, for example after a logout (decision 7D-9).
   Reload such a page, so every check runs again. */
window.addEventListener("pageshow", (event) => {
  if (event.persisted) {
    window.location.reload();
  }
});
