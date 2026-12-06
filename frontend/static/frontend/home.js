/* TriageHub: the home page. For now it only says who is logged in. */

pageReady.then((me) => {
  const welcome = document.getElementById("welcome");
  welcome.textContent = "Logged in as " + me.username + " (" + me.role + ").";
  welcome.classList.remove("muted");
});