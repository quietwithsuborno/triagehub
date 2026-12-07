/* TriageHub: readable names for the API's values, and readable dates, shared
   by every page that shows them (decisions 7E-4, 7F-5 and 7H-2). */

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

// The readable name, or the value itself when it is not in the list, so a new
// value in the backend never breaks a page.
function label(value) {
  return LABELS[value] || value;
}

// "6 Dec 2026, 17:44" in the browser's own time zone. The API sends UTC.
function formatDate(iso) {
  return new Date(iso).toLocaleString("en-GB", {
    day: "numeric",
    month: "short",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}
