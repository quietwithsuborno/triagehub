/* TriageHub: the knowledge assistant. Questions go to POST /api/v1/knowledge/ask/;
   the module overviews come from GET /api/v1/knowledge/modules/ (made in
   advance, so reading them costs no AI call). */

// Mermaid draws the flowcharts. Loaded only when someone opens a flowchart
// (decision 7J-1), from our own static folder (8M, U6: no other site's code
// runs on our pages). Version 11.4.1, from npm. The address comes from the
// page (data-mermaid-url), because {% static %} knows the file's real name.
let mermaidReady = null;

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

// Only http and https links become links (like the ticket page, 7I-2).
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

// --- Asking ---

// "**word**" in the AI's text becomes bold. Built from text nodes and <strong>
// elements, never innerHTML, so the AI's text can never become HTML (7J-4).
function addInline(parent, text) {
  text.split("**").forEach((part, index) => {
    if (part) {
      parent.append(index % 2 === 1 ? make("strong", "", part) : document.createTextNode(part));
    }
  });
}

// The few Markdown habits the AI's answers have: paragraphs, "- " lists and
// bold. Anything else stays as written (decision 7J-4).
function showFormatted(box, text) {
  box.replaceChildren();
  let list = null;
  for (const line of text.split("\n")) {
    const item = line.match(/^\s*[-*] (.*)$/);
    if (item) {
      if (!list) {
        list = make("ul", "answer-list");
        box.append(list);
      }
      const li = make("li");
      addInline(li, item[1]);
      list.append(li);
    } else if (line.trim()) {
      list = null;
      const p = make("p");
      addInline(p, line);
      box.append(p);
    } else {
      list = null;
    }
  }
}

function showAnswer(answer) {
  const text = document.getElementById("answer-text");
  showFormatted(text, answer.answer);
  // "Not found" is an honest answer, shown quieter than a real one (7J-2).
  text.classList.toggle("muted", !answer.found);
  const list = document.getElementById("answer-sources");
  list.replaceChildren();
  for (const source of answer.sources) {
    const item = document.createElement("li");
    item.append(safeLink(source.url, source.title));
    list.append(item);
  }
  document.getElementById("answer-sources-box").hidden = answer.sources.length === 0;
  document.getElementById("answer").hidden = false;
}

function setUpAsk() {
  const form = document.getElementById("ask-form");
  const button = document.getElementById("ask-button");
  const errorBox = document.getElementById("ask-error");
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    errorBox.hidden = true;
    // The AI takes a few seconds: the button says so, and one press is one
    // question (each one counts against the hourly limit).
    button.disabled = true;
    button.textContent = "Looking in the documentation...";
    try {
      const question = document.getElementById("ask-question").value.trim();
      showAnswer(await api("/knowledge/ask/", { method: "POST", body: { question } }));
    } catch (error) {
      // 503: the AI cannot answer now. 429: the hourly limit (20 questions).
      showError(errorBox, error);
    } finally {
      button.disabled = false;
      button.textContent = "Ask";
    }
  });
  form.hidden = false;
}

// --- Module overviews ---

// How long to wait for the library. A blocked request may never report
// success or failure, so without a limit the page would say "Drawing..." forever.
const MERMAID_WAIT_MS = 10000;

function loadMermaid() {
  if (!mermaidReady) {
    mermaidReady = new Promise((resolve, reject) => {
      const giveUp = () => {
        mermaidReady = null; // let a later click try again
        reject(new Error("Mermaid could not be loaded"));
      };
      const timer = setTimeout(giveUp, MERMAID_WAIT_MS);
      const script = document.createElement("script");
      script.src = document.getElementById("modules").dataset.mermaidUrl;
      script.onload = () => {
        clearTimeout(timer);
        // "strict": no HTML or scripts inside the drawing's labels.
        window.mermaid.initialize({ startOnLoad: false, securityLevel: "strict" });
        resolve(window.mermaid);
      };
      script.onerror = () => {
        clearTimeout(timer);
        giveUp();
      };
      document.head.append(script);
    });
  }
  return mermaidReady;
}

// Draw one flowchart. If the library cannot load (no internet) or the chart
// has a mistake (K3), show the chart's text instead of nothing (7J-1).
async function drawFlowchart(box, overview) {
  box.replaceChildren(make("p", "muted", "Drawing..."));
  try {
    const mermaid = await loadMermaid();
    const { svg } = await mermaid.render("flow-" + overview.module, overview.flowchart);
    // The one place this UI uses innerHTML: an SVG that Mermaid built in its
    // strict mode from our own stored chart, not text from a person (7J-3).
    box.innerHTML = svg;
  } catch {
    box.replaceChildren(
      make("p", "muted small", "The flowchart could not be drawn. Its steps as text:"),
      make("pre", "flow-text", overview.flowchart)
    );
  }
}

function showModule(overview) {
  const card = make("div", "card");
  card.append(make("h3", "", overview.name));

  // English first; Bangla one click away when the overview has it (7J-2).
  const summary = make("p", "text-block", overview.summary_en);
  const buttons = make("div", "actions");
  const flowBox = make("div", "flowchart");
  flowBox.hidden = true;
  if (overview.summary_bn) {
    const language = make("button", "btn-secondary", "\u09ac\u09be\u0982\u09b2\u09be");
    language.type = "button";
    language.addEventListener("click", () => {
      const english = summary.textContent === overview.summary_en;
      summary.textContent = english ? overview.summary_bn : overview.summary_en;
      language.textContent = english ? "English" : "\u09ac\u09be\u0982\u09b2\u09be";
    });
    buttons.append(language);
  }
  if (overview.flowchart) {
    const show = make("button", "btn-secondary", "Show flowchart");
    show.type = "button";
    show.addEventListener("click", async () => {
      flowBox.hidden = !flowBox.hidden;
      show.textContent = flowBox.hidden ? "Show flowchart" : "Hide flowchart";
      if (!flowBox.hidden && !flowBox.dataset.drawn) {
        flowBox.dataset.drawn = "yes";
        show.disabled = true;
        await drawFlowchart(flowBox, overview);
        show.disabled = false;
      }
    });
    buttons.append(show);
  }
  card.append(summary, buttons, flowBox);
  return card;
}

async function loadModules() {
  const loading = document.getElementById("modules-loading");
  try {
    const data = await api("/knowledge/modules/");
    // The list is paged like other lists ({results: [...]}); a plain list works too.
    const overviews = Array.isArray(data) ? data : data.results;
    const box = document.getElementById("modules");
    if (overviews.length === 0) {
      box.append(make("p", "muted", "No module overviews yet."));
    }
    overviews.forEach((overview) => box.append(showModule(overview)));
  } catch (error) {
    showError(document.getElementById("page-error"), error);
  }
  loading.hidden = true;
}

pageReady.then(() => {
  setUpAsk();
  loadModules();
});
