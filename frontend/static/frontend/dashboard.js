/* TriageHub: the staff dashboard, numbers from GET /api/v1/stats/. */

// The four big numbers at the top (decision 7E-3): key in stats.tickets, label.
const TILES = [
  ["total", "Tickets"],
  ["new_last_7_days", "New in the last 7 days"],
  ["unassigned", "Unassigned (open or in progress)"],
  ["uncategorized", "No category"],
];

function showTiles(tickets) {
  const box = document.getElementById("tiles");
  for (const [key, label] of TILES) {
    const tile = document.createElement("div");
    tile.className = "card tile";
    const number = document.createElement("div");
    number.className = "tile-number";
    number.textContent = tickets[key];
    const text = document.createElement("div");
    text.className = "muted";
    text.textContent = label;
    tile.append(number, text);
    box.append(tile);
  }
}

// Readable names for the API's values (decision 7E-4). An unknown value is
// shown as it is, so a new status in the backend does not break the page.
const LABELS = {
  open: "Open",
  in_progress: "In progress",
  resolved: "Resolved",
  closed: "Closed",
  low: "Low",
  medium: "Medium",
  high: "High",
  urgent: "Urgent",
  success: "Success",
  error: "Error (no answer)",
  invalid: "Invalid answer",
};

// {open: 3, ...} becomes [["Open", 3], ...], in the order the API sends.
function labelled(counts) {
  return Object.entries(counts).map(([key, count]) => [LABELS[key] || key, count]);
}

// One row per item: name, count, and a bar as wide as its share of the total.
function showBars(boxId, rows, total) {
  const box = document.getElementById(boxId);
  for (const [name, count] of rows) {
    const row = document.createElement("div");
    row.className = "bar-row";
    const label = document.createElement("span");
    label.textContent = name;
    const number = document.createElement("span");
    number.className = "bar-count";
    number.textContent = count;
    const track = document.createElement("div");
    track.className = "bar-track";
    const bar = document.createElement("div");
    bar.className = "bar";
    // No tickets at all: 0%, not a division by zero.
    bar.style.width = (total > 0 ? (count / total) * 100 : 0) + "%";
    track.append(bar);
    row.append(label, number, track);
    box.append(row);
  }
}

// One "name ... value" line per item, for numbers that are not shares of a total.
function showFacts(boxId, facts) {
  const box = document.getElementById(boxId);
  for (const [name, value] of facts) {
    const row = document.createElement("div");
    row.className = "fact";
    const label = document.createElement("span");
    label.textContent = name;
    const number = document.createElement("span");
    number.className = "bar-count";
    number.textContent = value;
    row.append(label, number);
    box.append(row);
  }
}

// "5.2 hours", and from one day upward also "(2.1 days)". null means no ticket
// has been resolved yet, so there is no average (decision 7E-5).
function formatHours(hours) {
  if (hours === null) {
    return "No resolved tickets yet";
  }
  const text = hours.toFixed(1) + " hours";
  return hours >= 24 ? text + " (" + (hours / 24).toFixed(1) + " days)" : text;
}

function showResolution(resolution) {
  showFacts("resolution", [
    ["Resolved or closed", resolution.resolved],
    ["Average time to resolve", formatHours(resolution.avg_hours)],
    ["Reopened at least once", resolution.reopened],
    ["Done, but no record of when", resolution.without_history],
  ]);
}

function showAiTriage(aiTriage) {
  // Every AI triage call, added up from the API's three counts.
  const total = Object.values(aiTriage).reduce((sum, count) => sum + count, 0);
  showBars("ai-triage", labelled(aiTriage), total);
  const rate =
    total > 0 ? Math.round((aiTriage.success / total) * 100) + "%" : "No AI triage yet";
  showFacts("ai-triage", [["Success rate", rate]]);
}

async function loadStats() {
  const loading = document.getElementById("dashboard-loading");
  try {
    const stats = await api("/stats/");
    const tickets = stats.tickets;
    showTiles(tickets);
    showBars("by-status", labelled(tickets.by_status), tickets.total);
    showBars("by-priority", labelled(tickets.by_priority), tickets.total);
    // Every ticket has one category or none, so these rows add up to the total.
    const categories = tickets.by_category.map((c) => [c.name, c.count]);
    categories.push(["No category", tickets.uncategorized]);
    showBars("by-category", categories, tickets.total);
    showResolution(stats.resolution);
    showAiTriage(stats.ai_triage);
    document.getElementById("dashboard").hidden = false;
  } catch (error) {
    // Without the numbers the page has nothing to show (decision 7D-7).
    showError(document.getElementById("page-error"), error);
  }
  loading.hidden = true;
}

pageReady.then((me) => {
  // Staff only. The API answers 403 to customers anyway (the real guard);
  // this only spares a customer a broken page (decision 7E-1).
  if (!me.is_support_staff) {
    window.location.replace(HOME_PAGE);
    return;
  }
  loadStats();
});
