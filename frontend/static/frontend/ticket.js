/* TriageHub: one ticket's page. Reads the ticket, its comments and its history
   from the API; what a customer may not see (internal notes, some history)
   the API never sends (decision 7H-1). */

const TICKET_ID = Number(document.getElementById("ticket-page").dataset.ticketId);
const TICKET_API = "/tickets/" + TICKET_ID + "/";

// A new element with an optional class and text (always textContent).
function make(tag, className, text) {
  const element = document.createElement(tag);
  if (className) {
    element.className = className;
  }
  if (text !== undefined) {
    element.textContent = text;
  }
  return element;
}

// One "name ... value" line, like the dashboard's facts.
function addFact(box, name, value) {
  const row = make("div", "fact");
  row.append(make("span", "", name), make("span", "bar-count", value));
  box.append(row);
}

// The assignee's name from the staff list; someone not in it was made inactive
// later (6H). Customers get no staff list, and see no assignee (7H-3).
function assigneeName(ticket, staffNames) {
  if (ticket.assigned_to === null) {
    return "Unassigned";
  }
  return staffNames.get(ticket.assigned_to) || "Inactive user #" + ticket.assigned_to;
}

function showDetails(ticket, me, staffNames) {
  document.getElementById("ticket-title").textContent = "#" + ticket.id + " " + ticket.title;
  document.title = "#" + ticket.id + " " + ticket.title + " | TriageHub";

  const facts = document.getElementById("ticket-facts");
  facts.replaceChildren();
  addFact(facts, "Status", label(ticket.status));
  addFact(facts, "Priority", label(ticket.priority));
  addFact(facts, "Category", ticket.category_name || "None");
  if (me.is_support_staff) {
    addFact(facts, "Opened by", ticket.created_by_username);
    addFact(facts, "Assigned to", assigneeName(ticket, staffNames));
  }
  addFact(facts, "Opened", formatDate(ticket.created_at));
  addFact(facts, "Last change", formatDate(ticket.updated_at));

  // text-block keeps the writer's own line breaks (CSS white-space: pre-wrap).
  document.getElementById("ticket-description").textContent = ticket.description;
  document.getElementById("ticket-summary").textContent = ticket.ai_summary;
  document.getElementById("ticket-summary-box").hidden = !ticket.ai_summary;
}

// The conversation, oldest first. Internal notes look different so staff never
// mistake one for a reply the customer can read (decision 7H-4).
function showComments(comments) {
  const box = document.getElementById("comments");
  box.replaceChildren();
  if (comments.length === 0) {
    box.append(make("p", "muted", "No comments yet."));
    return;
  }
  for (const comment of comments) {
    const item = make("div", comment.is_internal ? "comment internal" : "comment");
    const head = make("div", "comment-head");
    head.append(make("strong", "", comment.author_username));
    head.append(make("span", "muted", " \u00b7 " + comment.author_role));
    head.append(make("span", "muted", " \u00b7 " + formatDate(comment.created_at)));
    if (comment.is_internal) {
      head.append(make("span", "badge", "Internal note"));
    }
    item.append(head, make("p", "text-block", comment.body));
    box.append(item);
  }
}

// One history line in words (decision 7H-5). Names, not ids, are stored, so
// old lines still read right after a rename (6B). An empty value means none.
function describeChange(change) {
  const field = change.field_name;
  if (field === "description") {
    return "Description was edited";
  }
  // Not a field anyone edits: deleting and restoring the ticket (8D-2).
  if (field === "deleted") {
    return change.new_value === "yes" ? "Ticket was deleted" : "Ticket was restored";
  }
  const shown = (value) => {
    if (field === "status" || field === "priority") {
      return label(value);
    }
    if (value === "") {
      return field === "assigned_to" ? "Unassigned" : "None";
    }
    return value;
  };
  const names = {
    status: "Status",
    priority: "Priority",
    category: "Category",
    assigned_to: "Assigned to",
    title: "Title",
  };
  const before = shown(change.old_value);
  const after = shown(change.new_value);
  return (names[field] || field) + ": " + before + " \u2192 " + after;
}

function showHistory(changes) {
  const box = document.getElementById("history");
  box.replaceChildren();
  if (changes.length === 0) {
    box.append(make("p", "muted", "No changes yet."));
    return;
  }
  for (const change of changes) {
    const item = make("div", "history-item");
    item.append(make("div", "", describeChange(change)));
    // No person means the AI or the system made the change (6B).
    const who = change.changed_by_username || "AI or system";
    item.append(make("div", "muted small", who + " \u00b7 " + formatDate(change.created_at)));
    box.append(item);
  }
}

const STATUSES = ["open", "in_progress", "resolved", "closed"];
const PRIORITIES = ["low", "medium", "high", "urgent"];

// What the page knows right now; loadTicket fills it, the actions read it.
const state = { me: null, ticket: null, staff: [], categories: [] };

function addOption(select, value, text) {
  const option = document.createElement("option");
  option.value = value;
  option.textContent = text;
  select.append(option);
}

// Fill the staff's change form with the ticket's current values, so "Save"
// only ever sends what the person really changed (decision 7H-6).
function fillEditForm() {
  const ticket = state.ticket;
  const status = document.getElementById("edit-status");
  const priority = document.getElementById("edit-priority");
  const category = document.getElementById("edit-category");
  const assignee = document.getElementById("edit-assignee");
  for (const select of [status, priority, category, assignee]) {
    select.replaceChildren();
  }
  STATUSES.forEach((value) => addOption(status, value, label(value)));
  PRIORITIES.forEach((value) => addOption(priority, value, label(value)));
  addOption(category, "", "None");
  state.categories.forEach((c) => addOption(category, String(c.id), c.name));
  addOption(assignee, "", "Unassigned");
  for (const person of state.staff) {
    addOption(assignee, String(person.id), person.username + " (" + person.role + ")");
  }
  // An inactive assignee is not in the staff list (6H). Keep them as an option,
  // so saving another field does not quietly unassign the ticket.
  const current = ticket.assigned_to === null ? "" : String(ticket.assigned_to);
  if (current && !state.staff.some((p) => String(p.id) === current)) {
    addOption(assignee, current, "Inactive user #" + current);
  }
  status.value = ticket.status;
  priority.value = ticket.priority;
  category.value = ticket.category === null ? "" : String(ticket.category);
  assignee.value = current;
}

// Show or hide each action for this person and this ticket.
function showActions() {
  const staff = state.me.is_support_staff;
  document.getElementById("comment-internal").hidden = !staff;
  document.getElementById("reopen-form").hidden = state.ticket.status !== "resolved";
  document.getElementById("edit-form").hidden = !staff;
  document.getElementById("ai-box").hidden = !staff;
  document.getElementById("delete-box").hidden = !staff;
  if (staff) {
    fillEditForm();
  }
}

// Read everything again and draw the page. Every action calls this afterwards,
// so the page always shows what the API holds (decision 7H-2).
async function loadTicket() {
  const me = state.me;
  const [ticket, comments, changes, staff, categories] = await Promise.all([
    api(TICKET_API),
    api(TICKET_API + "comments/"),
    api(TICKET_API + "history/"),
    me.is_support_staff ? api("/auth/staff/") : [],
    me.is_support_staff ? api("/categories/") : [],
  ]);
  Object.assign(state, { ticket, staff, categories });
  const staffNames = new Map(staff.map((person) => [person.id, person.username]));
  showDetails(ticket, me, staffNames);
  showComments(comments);
  showHistory(changes);
  showActions();
}

// Run one action: buttons off while waiting (no double sends), the message
// box cleared, the page read again on success, the error shown on failure.
async function runAction(buttons, errorBox, work) {
  errorBox.hidden = true;
  buttons.forEach((button) => (button.disabled = true));
  try {
    await work();
    await loadTicket();
    return true;
  } catch (error) {
    showError(errorBox, error);
    return false;
  } finally {
    buttons.forEach((button) => (button.disabled = false));
  }
}

function setUpComments() {
  const form = document.getElementById("comment-form");
  const body = document.getElementById("comment-body");
  const buttons = [
    document.getElementById("comment-public"),
    document.getElementById("comment-internal"),
  ];
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    // Which button was pressed: a reply the customer reads, or a note only
    // staff see. The server makes a customer's comment public anyway.
    const internal = event.submitter && event.submitter.value === "internal";
    const ok = await runAction(buttons, document.getElementById("comment-error"), () =>
      api(TICKET_API + "comments/", {
        method: "POST",
        body: { body: body.value.trim(), is_internal: internal },
      })
    );
    if (ok) {
      body.value = "";
    }
  });
}

function setUpReopen() {
  const form = document.getElementById("reopen-form");
  const reason = document.getElementById("reopen-reason");
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const button = document.getElementById("reopen-button");
    const ok = await runAction([button], document.getElementById("reopen-error"), () =>
      api(TICKET_API + "reopen/", { method: "POST", body: { reason: reason.value.trim() } })
    );
    if (ok) {
      reason.value = "";
    }
  });
}

function setUpEdit() {
  const form = document.getElementById("edit-form");
  const done = document.getElementById("edit-done");
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    done.hidden = true;
    const ticket = state.ticket;
    const chosen = {
      status: form.status.value,
      priority: form.priority.value,
      category: form.category.value === "" ? null : Number(form.category.value),
      assigned_to: form.assigned_to.value === "" ? null : Number(form.assigned_to.value),
    };
    // Only what really changed goes to the API (decision 7H-6).
    const changes = {};
    for (const [field, value] of Object.entries(chosen)) {
      if (value !== ticket[field]) {
        changes[field] = value;
      }
    }
    if (Object.keys(changes).length === 0) {
      done.textContent = "Nothing changed.";
      done.hidden = false;
      return;
    }
    const button = document.getElementById("edit-button");
    const ok = await runAction([button], document.getElementById("edit-error"), () =>
      api(TICKET_API, { method: "PATCH", body: changes })
    );
    if (ok) {
      done.textContent = "Saved.";
      done.hidden = false;
    }
  });
}

function setUpDelete() {
  const start = document.getElementById("delete-start");
  const confirmBox = document.getElementById("delete-confirm");
  const yes = document.getElementById("delete-yes");
  start.addEventListener("click", () => {
    start.hidden = true;
    confirmBox.hidden = false;
  });
  document.getElementById("delete-no").addEventListener("click", () => {
    confirmBox.hidden = true;
    start.hidden = false;
  });
  yes.addEventListener("click", async () => {
    const errorBox = document.getElementById("delete-error");
    errorBox.hidden = true;
    yes.disabled = true;
    try {
      await api(TICKET_API, { method: "DELETE" });
      // The ticket is gone from every list; back to the list (replace: Back
      // must not return to a deleted ticket's page).
      window.location.replace("/app/tickets/");
    } catch (error) {
      showError(errorBox, error);
      yes.disabled = false;
    }
  });
}

// --- AI help for staff (step 7I) ---

// While the AI works (a few seconds), both AI buttons are off and the pressed
// one says so (decision 7I-3). The answers are suggestions only.
async function askAi(button, busyText, work) {
  const buttons = [
    document.getElementById("retriage-button"),
    document.getElementById("draft-button"),
  ];
  const errorBox = document.getElementById("ai-error");
  const idleText = button.textContent;
  errorBox.hidden = true;
  buttons.forEach((b) => (b.disabled = true));
  button.textContent = busyText;
  try {
    await work();
  } catch (error) {
    // 503: the AI is off, slow or gave an unusable answer. 429: the hourly
    // limit. The API's own message says which (decision 7I-4).
    showError(errorBox, error);
  } finally {
    buttons.forEach((b) => (b.disabled = false));
    button.textContent = idleText;
  }
}

// The AI's suggestion next to the current values (decision 7I-1).
function showRetriage(answer) {
  const rows = document.getElementById("retriage-rows");
  rows.replaceChildren();
  const lines = [
    ["Category", answer.current.category_name || "None", answer.suggestion.category_name || "None"],
    ["Priority", label(answer.current.priority), label(answer.suggestion.priority)],
  ];
  for (const [name, now, suggested] of lines) {
    const row = document.createElement("tr");
    const changed = now === suggested ? "" : "changed";
    row.append(make("th", "", name), make("td", "", now), make("td", changed, suggested));
    rows.append(row);
  }
  const same =
    answer.current.category === answer.suggestion.category &&
    answer.current.priority === answer.suggestion.priority;
  document.getElementById("retriage-same").hidden = !same;
  document.getElementById("retriage-apply").hidden = same;
  state.suggestion = answer.suggestion;
  document.getElementById("retriage-result").hidden = false;
}

// Only http and https links from the API become links; anything else (for
// example "javascript:") stays plain text (decision 7I-2).
function safeLink(url, text) {
  try {
    const parsed = new URL(url);
    if (parsed.protocol === "https:" || parsed.protocol === "http:") {
      const link = make("a", "", text);
      link.href = parsed.href;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      return link;
    }
  } catch {
    // Not an address at all.
  }
  return make("span", "", text);
}

function showDraft(answer) {
  document.getElementById("draft-none").hidden = answer.found;
  document.getElementById("draft-found").hidden = !answer.found;
  if (answer.found) {
    document.getElementById("draft-text").textContent = answer.reply;
    const list = document.getElementById("draft-sources");
    list.replaceChildren();
    for (const source of answer.sources) {
      const item = document.createElement("li");
      item.append(safeLink(source.url, source.title));
      list.append(item);
    }
    state.draft = answer.reply;
  }
  document.getElementById("draft-result").hidden = false;
}

function setUpAiHelp() {
  const retriageButton = document.getElementById("retriage-button");
  retriageButton.addEventListener("click", () =>
    askAi(retriageButton, "Asking the AI...", async () => {
      const answer = await api(TICKET_API + "retriage/", { method: "POST" });
      // The AI also wrote a fresh summary on the ticket; read the page again.
      await loadTicket();
      showRetriage(answer);
    })
  );

  // "Use the suggestion" is an ordinary staff change (PATCH), so the history
  // records it with the agent's name (6D).
  const apply = document.getElementById("retriage-apply");
  apply.addEventListener("click", async () => {
    const changes = {};
    if (state.suggestion.category !== state.ticket.category) {
      changes.category = state.suggestion.category;
    }
    if (state.suggestion.priority !== state.ticket.priority) {
      changes.priority = state.suggestion.priority;
    }
    const ok = await runAction([apply], document.getElementById("ai-error"), () =>
      api(TICKET_API, { method: "PATCH", body: changes })
    );
    if (ok) {
      document.getElementById("retriage-result").hidden = true;
    }
  });

  const draftButton = document.getElementById("draft-button");
  draftButton.addEventListener("click", () =>
    askAi(draftButton, "Writing a draft...", async () => {
      showDraft(await api(TICKET_API + "suggested-reply/", { method: "POST" }));
    })
  );

  // The draft goes into the reply box, never straight to the customer: the
  // agent reads it, changes it and presses Send (decision 7I-2). Text already
  // in the box is kept, with the draft below it.
  document.getElementById("draft-use").addEventListener("click", () => {
    const box = document.getElementById("comment-body");
    box.value = box.value.trim() ? box.value.trimEnd() + "\n\n" + state.draft : state.draft;
    box.focus();
    box.scrollIntoView({ block: "center" });
  });
}

pageReady.then(async (me) => {
  state.me = me;
  const loading = document.getElementById("ticket-loading");
  try {
    await loadTicket();
    setUpComments();
    setUpReopen();
    setUpEdit();
    setUpDelete();
    setUpAiHelp();
    document.getElementById("ticket").hidden = false;
  } catch (error) {
    const box = document.getElementById("ticket-error");
    if (error instanceof ApiError && error.status === 404) {
      // The API says the same for "deleted" and "not yours", on purpose: a
      // customer must not learn that someone else's ticket exists (6A).
      box.textContent = "Ticket not found. It may have been deleted, or it is not yours.";
      box.hidden = false;
    } else {
      showError(box, error);
    }
  }
  loading.hidden = true;
});
