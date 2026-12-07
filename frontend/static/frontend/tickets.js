/* TriageHub: the ticket list, from GET /api/v1/tickets/. Staff see every
   ticket and customers only their own: the API decides which (decision 7F-1).
   Filters, search and the page number live in this page's address (7F-2). */

// The address names this page understands; anything else is ignored, so only
// these ever reach the API.
const FILTER_NAMES = ["search", "status", "priority", "category"];
const STATUSES = ["open", "in_progress", "resolved", "closed"];
const PRIORITIES = ["low", "medium", "high", "urgent"];

// The filters and page from this page's address, without empty values.
function readAddress() {
  const params = new URLSearchParams(window.location.search);
  const wanted = new URLSearchParams();
  for (const name of [...FILTER_NAMES, "page"]) {
    const value = (params.get(name) || "").trim();
    if (value) {
      wanted.set(name, value);
    }
  }
  return wanted;
}

// This page's address with the given filters and page.
function pageAddress(params) {
  const query = params.toString();
  return "/app/tickets/" + (query ? "?" + query : "");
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

// The title as a link to the ticket's own page (step 7H). The id is a number
// from the API; Number() makes sure nothing else ends up in the address.
function titleLink(ticket) {
  const link = document.createElement("a");
  link.href = "/app/tickets/" + Number(ticket.id) + "/";
  link.textContent = ticket.title;
  return link;
}

// The assignee's name from the staff list. Someone not in it is a staff member
// who was made inactive later (6H), so show the id rather than nothing.
function assigneeName(ticket, staffNames) {
  if (ticket.assigned_to === null) {
    return "Unassigned";
  }
  return staffNames.get(ticket.assigned_to) || "Inactive user #" + ticket.assigned_to;
}

// The columns: a heading and how to get the cell from a ticket (text or an
// element). Customers see only their own tickets, so "Opened by" and
// "Assigned to" are for staff only (decision 7F-6).
function columnsFor(me, staffNames) {
  const columns = [
    ["#", (t) => "#" + t.id],
    ["Title", titleLink],
    ["Status", (t) => label(t.status)],
    ["Priority", (t) => label(t.priority)],
    ["Category", (t) => t.category_name || "None"],
  ];
  if (me.is_support_staff) {
    columns.push(["Opened by", (t) => t.created_by_username]);
    columns.push(["Assigned to", (t) => assigneeName(t, staffNames)]);
  }
  columns.push(["Opened", (t) => formatDate(t.created_at)]);
  return columns;
}

function addOption(select, value, text) {
  const option = document.createElement("option");
  option.value = value;
  option.textContent = text;
  select.append(option);
}

// Fill the dropdowns, then show what is in the address, so the form always
// matches the list below it.
function setUpFilters(categories, wanted) {
  const form = document.getElementById("filters");
  for (const value of STATUSES) {
    addOption(form.status, value, label(value));
  }
  for (const value of PRIORITIES) {
    addOption(form.priority, value, label(value));
  }
  for (const category of categories) {
    addOption(form.category, category.id, category.name);
  }
  for (const name of FILTER_NAMES) {
    form[name].value = wanted.get(name) || "";
  }

  // Without this the address would carry empty filters (?search=&status=...).
  // A new filter always starts again from page 1.
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    const params = new URLSearchParams();
    for (const name of FILTER_NAMES) {
      const value = form[name].value.trim();
      if (value) {
        params.set(name, value);
      }
    }
    window.location.assign(pageAddress(params));
  });
  form.hidden = false;
}

function showTickets(data, columns, me, wanted) {
  const head = document.getElementById("tickets-head");
  for (const [heading] of columns) {
    const th = document.createElement("th");
    th.textContent = heading;
    head.append(th);
  }

  const body = document.getElementById("tickets-body");
  for (const ticket of data.results) {
    const row = document.createElement("tr");
    for (const [heading, cell] of columns) {
      const td = document.createElement("td");
      const value = cell(ticket);
      // Elements (the title link) go in as they are; everything else as text.
      if (value instanceof Node) {
        td.append(value);
      } else {
        td.textContent = value;
      }
      if (heading === "Title") {
        td.className = "wrap";
      }
      row.append(td);
    }
    body.append(row);
  }

  const filtered = FILTER_NAMES.some((name) => wanted.has(name));
  let countText = data.count === 1 ? "1 ticket" : data.count + " tickets";
  if (filtered) {
    countText += data.count === 1 ? " matches the filters" : " match the filters";
  }
  document.getElementById("tickets-count").textContent = countText;

  if (data.results.length === 0) {
    // No rows: hide the empty table and say so in words instead.
    document.querySelector("#tickets table").hidden = true;
    const empty = document.getElementById("tickets-empty");
    if (filtered) {
      empty.textContent = "No tickets match these filters.";
    } else if (me.is_support_staff) {
      empty.textContent = "No tickets yet.";
    } else {
      empty.textContent = "You have not opened any tickets yet.";
    }
    empty.hidden = false;
  }

  showPager(data, wanted);
}

// Previous and Next follow the API's own answer (decision 7F-3): a button
// shows only when the API says there is such a page.
function showPager(data, wanted) {
  if (!data.next && !data.previous) {
    return;
  }
  const page = Number(wanted.get("page")) || 1;
  const goTo = (number) => {
    const params = new URLSearchParams(wanted);
    if (number > 1) {
      params.set("page", number);
    } else {
      params.delete("page");
    }
    return pageAddress(params);
  };
  const prev = document.getElementById("pager-prev");
  const next = document.getElementById("pager-next");
  prev.hidden = !data.previous;
  next.hidden = !data.next;
  prev.href = goTo(page - 1);
  next.href = goTo(page + 1);
  document.getElementById("pager-page").textContent = "Page " + page;
  document.getElementById("pager").hidden = false;
}

// The list failed, for example an unknown status in the address (400) or a
// page that does not exist (404): say so, and keep a way back to the full list.
function showListError(error) {
  const box = document.getElementById("tickets-error");
  showError(box, error);
  const back = document.createElement("a");
  back.href = "/app/tickets/";
  back.textContent = " Show all tickets.";
  box.append(back);
}

async function loadTickets(me) {
  const wanted = readAddress();
  const query = wanted.toString();
  const loading = document.getElementById("tickets-loading");

  // Start the list at once, but keep its result (data or error) to look at
  // after the filters are set up, so a bad address still leaves the form usable.
  const list = api("/tickets/" + (query ? "?" + query : "")).then(
    (data) => ({ data }),
    (error) => ({ error })
  );
  try {
    // These two do not depend on each other, so they run together. Only staff
    // may read the staff list (7C-4), for the "Assigned to" names.
    const [categories, staff] = await Promise.all([
      api("/categories/"),
      me.is_support_staff ? api("/auth/staff/") : [],
    ]);
    setUpFilters(categories, wanted);
    const staffNames = new Map(staff.map((person) => [person.id, person.username]));

    const result = await list;
    if (result.error) {
      showListError(result.error);
    } else {
      showTickets(result.data, columnsFor(me, staffNames), me, wanted);
      document.getElementById("tickets").hidden = false;
    }
  } catch (error) {
    // Categories or the staff list failed: the page cannot work (7D-7).
    showError(document.getElementById("page-error"), error);
  }
  loading.hidden = true;
}

pageReady.then((me) => {
  if (!me.is_support_staff) {
    // Same page, the customer's own tickets (menu link "My tickets").
    document.getElementById("tickets-title").textContent = "My tickets";
    document.title = "My tickets | TriageHub";
  }
  loadTickets(me);
});
