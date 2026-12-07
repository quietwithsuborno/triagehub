/* TriageHub: the home page. Staff go on to the dashboard (decision 7E-2);
   customers see who is logged in. */

pageReady.then((me) => {
  if (me.is_support_staff) {
    window.location.replace("/app/dashboard/");
    return;
  }
  const welcome = document.getElementById("welcome");
  welcome.textContent = "Logged in as " + me.username + " (" + me.role + ").";
  welcome.classList.remove("muted");
});