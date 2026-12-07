/* TriageHub: the home page only sends people on: staff to the dashboard
   (decision 7E-2), customers to their own tickets (decision 7F-4). */

pageReady.then((me) => {
  window.location.replace(me.is_support_staff ? "/app/dashboard/" : "/app/tickets/");
});
