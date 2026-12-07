/* TriageHub: readable names for the API's values, shared by every page that
   shows a status, a priority or an AI result (decisions 7E-4 and 7F-5). */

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
