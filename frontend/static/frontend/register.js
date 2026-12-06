/* TriageHub: the sign-up page for new customers. Creates the account, then
   logs in with the same username and password (decision 7D-6). */

const registerForm = document.getElementById("register-form");
const registerButton = document.getElementById("register-button");
const registerError = document.getElementById("register-error");

// Already logged in: no need for a new account.
if (isLoggedIn()) {
  window.location.replace(HOME_PAGE);
}

registerForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  registerError.hidden = true;

  const username = registerForm.username.value.trim();
  const email = registerForm.email.value.trim();
  const password = registerForm.password.value;

  // Checked only here: the API has no "confirm" field. A typo would lock the
  // person out, and there is no password reset yet (decision 7D-6).
  if (password !== registerForm.password2.value) {
    registerError.textContent = "The two passwords do not match.";
    registerError.hidden = false;
    return;
  }

  // Disabled for both requests below, so a double click makes one account.
  registerButton.disabled = true;
  try {
    await api("/auth/register/", {
      method: "POST",
      body: { username: username, email: email, password: password },
      auth: false,
    });
  } catch (error) {
    showError(registerError, error);
    registerButton.disabled = false;
    return;
  }

  // The account exists now; log in with the same details.
  try {
    const tokens = await api("/auth/login/", {
      method: "POST",
      body: { username: username, password: password },
      auth: false,
    });
    saveTokens(tokens.access, tokens.refresh);
    window.location.replace(HOME_PAGE);
  } catch {
    // Rare (for example the speed limit). The account is fine, so the
    // person can log in by hand.
    window.location.replace(LOGIN_PAGE);
  }
});