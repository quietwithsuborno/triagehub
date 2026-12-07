/* TriageHub: open a new ticket (POST /api/v1/tickets/). The AI sorts the ticket
   inside the same request, so the answer already holds the AI's category,
   priority and summary, and this page shows them at once (decision 7G-2). */

const newForm = document.getElementById("new-ticket-form");
const newButton = document.getElementById("new-ticket-button");
const newError = document.getElementById("new-ticket-error");
const BUTTON_TEXT = "Create ticket";

// One "name ... value" line, like the dashboard's facts.
function addFact(box, name, value) {
  const row = document.createElement("div");
  row.className = "fact";
  const label = document.createElement("span");
  label.textContent = name;
  const text = document.createElement("span");
  text.className = "bar-count";
  text.textContent = value;
  row.append(label, text);
  box.append(row);
}

function showCreated(ticket) {
  document.getElementById("created-title").textContent =
    "Ticket #" + ticket.id + " is open";
  const facts = document.getElementById("created-facts");
  addFact(facts, "Status", label(ticket.status));
  addFact(facts, "Priority", label(ticket.priority));
  addFact(facts, "Category", ticket.category_name || "Not set yet");

  // An empty summary means the AI gave no usable answer (off, slow or
  // failed). The ticket is saved anyway (Phase 4); the team will sort it.
  document.getElementById("created-summary").textContent =
    ticket.ai_summary ||
    "The AI could not sort this ticket right now. The support team will look at it.";

  document.getElementById("created-link").href = "/app/tickets/" + Number(ticket.id) + "/";
  newForm.hidden = true;
  document.getElementById("created").hidden = false;
}

newForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  newError.hidden = true;
  // Disabled while waiting: a double click must not open two tickets. The AI
  // can take a few seconds, so the button says what is happening (7G-3).
  newButton.disabled = true;
  newButton.textContent = "Creating... the AI is reading your ticket";
  try {
    const ticket = await api("/tickets/", {
      method: "POST",
      body: {
        title: document.getElementById("new-title").value.trim(),
        description: document.getElementById("new-description").value.trim(),
      },
    });
    showCreated(ticket);
  } catch (error) {
    // For example the hourly limit (429) or an empty title (400).
    showError(newError, error);
    newButton.disabled = false;
    newButton.textContent = BUTTON_TEXT;
  }
});

pageReady.then(() => {
  newForm.hidden = false;
  document.getElementById("new-title").focus();
});
