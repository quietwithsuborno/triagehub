/* TriageHub: the login page. Sends the form to the login API, keeps the
   tokens, then goes to the page the visitor wanted (decision 7D-5). */

const loginForm = document.getElementById("login-form");
const loginButton = document.getElementById("login-button");
const loginError = document.getElementById("login-error");

// "?next=..." from the address, if it is a page of our own app; else home.
const nextPage = safeNext(new URLSearchParams(window.location.search).get("next"));

// Already logged in (for example Back after logging in): skip the form.
if (isLoggedIn()) {
  window.location.replace(nextPage);
}

loginForm.addEventListener("submit", async (event) => {
  // Stop the browser's own submit; this script sends the data instead.
  event.preventDefault();
  loginError.hidden = true;
  // Disabled while waiting, so a double click sends only one login.
  loginButton.disabled = true;
  try {
    const tokens = await api("/auth/login/", {
      method: "POST",
      body: {
        // A stray space around the username is a typing slip, not a name.
        // The password is sent exactly as typed.
        username: loginForm.username.value.trim(),
        password: loginForm.password.value,
      },
      auth: false,
    });
    saveTokens(tokens.access, tokens.refresh);
    // replace(): Back from the next page does not return to this form.
    window.location.replace(nextPage);
  } catch (error) {
    showError(loginError, error);
    loginButton.disabled = false;
  }
});