"use strict";
// Draws the state the fake Discord sends and sends it what the owner does.
// A function named draw... returns nodes; one named show... changes the document.
// Text from the bot reaches the document only as text nodes: never use innerHTML here.

// Documented: components/reference, interactions/receiving-and-responding
const BUTTON = 2;
const STRING_SELECT = 3;
const TEXT_INPUT = 4;
const TEXT_DISPLAY = 10;
const FILE = 13;
const SEPARATOR = 14;
const CONTAINER = 17;
const ACTION_ROW = 1;
const PARAGRAPH = 2;
const COMMAND_INTERACTION = 2;
const COMPONENT_INTERACTION = 3;
const MODAL_INTERACTION = 5;
const CHAT_INPUT = 1;
// Documented: interactions/application-commands (Application Command Option Type)
const SUBCOMMAND = 1;
const SUBCOMMAND_GROUP = 2;
const STRING_OPTION = 3;
const INTEGER_OPTION = 4;
// Documented: resources/message (Message Flags)
const SUPPRESS_EMBEDS = 1 << 2;
const EPHEMERAL = 1 << 6;
const LOADING = 1 << 7;
const IS_COMPONENTS_V2 = 1 << 15;

const GROUPING_MILLISECONDS = 7 * 60 * 1000;
const NEAR_BOTTOM_PIXELS = 40;
const COMMAND_FAILURE = "The application did not respond";
const COMPONENT_FAILURE = "This interaction failed";
const MODAL_FAILURE = "Something went wrong. Try again.";

const log = document.getElementById("log");
const composer = document.getElementById("composer");

let state = null;
let lastInteractionNumber = 0;
// What a select shows is kept here only, by message and custom_id.
const pickedValues = new Map();
let openSelect = null;
const drawnEntries = new Map(); // entry id -> { source, node }
let drawnModal = null; // { id, node }
let closedModalId = null;

const socket = new WebSocket(`ws://${location.host}/page-socket`);
socket.onmessage = (event) => {
  state = JSON.parse(event.data);
  showNames();
  const wasAtBottom = log.scrollHeight - log.scrollTop - log.clientHeight < NEAR_BOTTOM_PIXELS;
  showEntries();
  if (wasAtBottom) log.scrollTop = log.scrollHeight;
  showModal();
  if (!composer.hasChildNodes()) showMessageBox();
  document.body.dataset.revision = state.revision;
};
// An error here, and whatever the page cannot draw, is a problem of the scenario. Told
// once: each problem brings a new state, which cannot be drawn either.
addEventListener("error", (event) => {
  if (document.body.dataset.problem) return;
  document.body.dataset.problem = event.message;
  socket.send(JSON.stringify({ problem: event.message }));
});
addEventListener("keydown", (event) => {
  if (event.key === "Escape") closeTopmost();
});
addEventListener("click", (event) => {
  if (!event.target.closest(".select")) closeSelect();
});

function element(tag, properties, ...children) {
  const node = Object.assign(document.createElement(tag), properties);
  node.append(...children.filter((child) => child !== null));
  return node;
}

function unsupported(what) {
  throw new Error(`${what} is not supported by the look-alike`);
}

function sendInteraction({ type, data, messageId = null, commandLabel = null }) {
  lastInteractionNumber += 1;
  socket.send(
    JSON.stringify({
      interaction_number: lastInteractionNumber,
      type,
      data,
      message_id: messageId,
      command_label: commandLabel,
    }),
  );
  document.body.dataset.interactionNumber = lastInteractionNumber;
}

function closeTopmost() {
  if (drawnModal) closeModal();
  else if (openSelect) closeSelect();
  else showMessageBox();
}

// --- Text

const MARKS = [
  { pattern: /`([^`\n]+)`/, draw: ([, code]) => element("code", {}, code) },
  { pattern: /<t:(\d{1,12})(?::f)?>/, draw: ([, seconds]) => drawTimestamp(Number(seconds)) },
  {
    pattern: /\[([^\]\n]+)\]\((https?:\/\/[^\s)]+)\)/,
    draw: ([, text, url]) => drawLink(url, text),
  },
  { pattern: /<(https?:\/\/[^\s<>]+)>/, draw: ([, url]) => drawLink(url) },
  {
    pattern: /https?:\/\/[^\s<]*[^\s<.,:;"'\])]/,
    draw: ([url]) => Object.assign(drawLink(url), { className: "bare-link" }),
  },
  { pattern: /\*\*(.+?)\*\*(?!\*)/s, draw: ([, text]) => element("strong", {}, drawText(text)) },
  { pattern: /__(.+?)__(?!_)/s, draw: ([, text]) => element("u", {}, drawText(text)) },
  { pattern: /~~(.+?)~~/s, draw: ([, text]) => element("s", {}, drawText(text)) },
  {
    pattern: /\*(?![\s*])(.+?)(?<![\s*])\*(?!\*)/s,
    draw: ([, text]) => element("em", {}, drawText(text)),
  },
  {
    pattern: /(?<!\w)_(?![\s_])(.+?)(?<![\s_])_(?!\w)/s,
    draw: ([, text]) => element("em", {}, drawText(text)),
  },
];

/** The text with its Markdown drawn; whatever is no Markdown stays as typed. */
function drawText(text) {
  const drawn = document.createDocumentFragment();
  let rest = text;
  while (rest) {
    let first = null;
    for (const { pattern, draw } of MARKS) {
      const match = pattern.exec(rest);
      if (match && (first === null || match.index < first.match.index)) first = { match, draw };
    }
    if (first === null) break;
    drawn.append(rest.slice(0, first.match.index), first.draw(first.match));
    rest = rest.slice(first.match.index + first.match[0].length);
  }
  drawn.append(rest);
  return drawn;
}

function drawLink(url, text = url) {
  return element("a", { href: url, target: "_blank", rel: "noreferrer" }, text);
}

function drawTimestamp(seconds) {
  const text = new Intl.DateTimeFormat("en-US", { dateStyle: "long", timeStyle: "short" });
  return element("span", { className: "timestamp" }, text.format(seconds * 1000));
}

function timeOfDay(timestamp) {
  return new Intl.DateTimeFormat("en-US", { timeStyle: "short" }).format(new Date(timestamp));
}

function sizeText(bytes) {
  return bytes < 1024 ? `${bytes} bytes` : `${(bytes / 1024).toFixed(2)} KB`;
}

// --- Messages

function showNames() {
  const { server, channel, bot, owner } = state.names;
  document.getElementById("server-letter").textContent = server[0];
  document.getElementById("server-name").textContent = server;
  document.getElementById("channel-link").textContent = channel;
  document.getElementById("channel-name").textContent = channel;
  document.getElementById("owner-letter").textContent = owner[0].toUpperCase();
  document.getElementById("owner-name").textContent = owner;
  log.dataset.bot = bot;
}

/** Only changed entries are replaced, so a control about to be clicked stays in place. */
function showEntries() {
  const shownIds = new Set(state.entries.map((entry) => entry.id));
  for (const [entryId, { node }] of drawnEntries) {
    if (shownIds.has(entryId)) continue;
    node.remove();
    drawnEntries.delete(entryId);
  }
  state.entries.forEach((entry, index) => {
    const grouped = continuesGroup(entry, state.entries[index - 1]);
    const source = JSON.stringify([entry, grouped]);
    const drawn = drawnEntries.get(entry.id);
    if (drawn?.source === source) return;
    const node = drawEntry(entry, grouped);
    if (drawn) drawn.node.replaceWith(node);
    else log.insertBefore(node, log.children[index] ?? null);
    drawnEntries.set(entry.id, { source, node });
  });
}

function redrawEntry(entryId) {
  drawnEntries.get(entryId).source = null;
  showEntries();
}

/** Channel messages shortly after one another share one header. */
function continuesGroup(entry, previous) {
  return Boolean(
    entry.message &&
      previous?.message &&
      !entry.from_interaction &&
      !(previous.message.flags & EPHEMERAL) &&
      new Date(entry.message.timestamp) - new Date(previous.message.timestamp) <
        GROUPING_MILLISECONDS,
  );
}

function drawEntry(entry, grouped) {
  const { message, command } = entry;
  const ephemeral = !message || Boolean(message.flags & EPHEMERAL);
  const node = element(
    "article",
    { className: "message" },
    command ? drawCommandLine(command) : null,
    grouped ? null : element("span", { className: "avatar bot" }, state.names.bot[0].toUpperCase()),
    grouped ? null : drawAuthor(message),
    message ? drawBody(message) : null,
    message?.components.length ? drawComponents(message) : null,
    entry.failed_interaction
      ? drawFailure(entry.failed_interaction, message ? COMPONENT_FAILURE : COMMAND_FAILURE)
      : null,
    ephemeral ? drawEphemeralNote() : null,
  );
  node.dataset.entryId = entry.id;
  node.classList.toggle("ephemeral", ephemeral);
  node.classList.toggle("grouped", grouped);
  return node;
}

function drawCommandLine(command) {
  return element(
    "div",
    { className: "command-line" },
    element("span", { className: "avatar owner" }, state.names.owner[0].toUpperCase()),
    element("span", { className: "command-user" }, state.names.owner),
    " used ",
    element("span", { className: "command-name" }, command),
  );
}

function drawAuthor(message) {
  return element(
    "div",
    { className: "author-line" },
    element("span", { className: "author" }, state.names.bot),
    element("span", { className: "app-tag" }, "APP"),
    message ? element("time", {}, timeOfDay(message.timestamp)) : null,
  );
}

function drawBody(message) {
  const body = element("div", { className: "body" });
  if (message.flags & LOADING) {
    body.append(
      element(
        "div",
        { className: "thinking" },
        element("span", { className: "dots" }, "●●●"),
        `${state.names.bot} is thinking…`,
      ),
    );
    return body;
  }
  if (message.content) {
    const content = element("div", { className: "content" }, drawText(message.content));
    body.append(content);
    if (!(message.flags & SUPPRESS_EMBEDS)) body.append(...drawPreviewMarks(content));
  }
  const isLayout = Boolean(message.flags & IS_COMPONENTS_V2);
  // A layout shows its files where a component names them.
  if (!isLayout) body.append(...message.attachments.map(drawAttachment));
  return body;
}

/** Where Discord would add a preview of a link. */
function drawPreviewMarks(content) {
  const urls = new Set([...content.querySelectorAll(".bare-link")].map((link) => link.textContent));
  return [...urls].map((url) =>
    element("div", { className: "preview-mark" }, `Link preview: ${url}`),
  );
}

function drawAttachment({ filename, size, url }) {
  return element(
    "div",
    { className: "attachment" },
    element("a", { href: url, download: filename }, filename),
    element("div", { className: "attachment-size" }, sizeText(size)),
  );
}

function drawFailure(interactionId, text) {
  const failure = element("div", { className: "failure", role: "alert" }, text);
  failure.dataset.failedInteraction = interactionId;
  return failure;
}

function drawEphemeralNote() {
  return element(
    "div",
    { className: "ephemeral-note" },
    "Only you can see this • ",
    element("span", { className: "dismiss" }, "Dismiss message"),
  );
}

// --- Buttons and selects

function drawComponents(message) {
  const drawnComponents = message.components.map((component) =>
    drawComponent(component, message),
  );
  return element(
    "div",
    { className: "components", role: "group", ariaLabel: "Components" },
    ...drawnComponents,
  );
}

/** A row, or a part of a layout; what is in a row is drawn by drawRowComponent. */
function drawComponent(component, message) {
  switch (component.type) {
    case ACTION_ROW:
      return element(
        "div",
        { className: "row" },
        ...component.components.map((nested) => drawRowComponent(nested, message.id)),
      );
    case TEXT_DISPLAY:
      return element("div", { className: "text-display" }, ...drawLines(component.content));
    case FILE:
      return drawAttachment(attachmentNamed(component.file.url, message));
    case SEPARATOR:
      return element("hr", { className: "separator" });
    case CONTAINER: {
      const container = element(
        "div",
        { className: "container" },
        ...component.components.map((nested) => drawComponent(nested, message)),
      );
      const colour = (component.accent_color ?? 0).toString(16).padStart(6, "0");
      container.style.borderLeftColor = `#${colour}`;
      return container;
    }
    default:
      return unsupported(`component type ${component.type}`);
  }
}

function attachmentNamed(url, message) {
  const filename = url.replace("attachment://", "");
  return message.attachments.find((attachment) => attachment.filename === filename);
}

const LINE_STYLES = [
  { start: "### ", className: "heading-3" },
  { start: "## ", className: "heading-2" },
  { start: "-# ", className: "subtext" },
];

const CODE_BLOCK = /```\n([\s\S]*?)\n```/;

/** The lines of a layout's text and its code blocks, in which nothing is Markdown. */
function drawLines(text) {
  const block = CODE_BLOCK.exec(text);
  if (!block) return drawMarkdownLines(text);
  const before = text.slice(0, block.index).replace(/\n$/, "");
  const after = text.slice(block.index + block[0].length).replace(/^\n/, "");
  return [
    ...(before ? drawMarkdownLines(before) : []),
    element("pre", { className: "code-block" }, block[1]),
    ...(after ? drawLines(after) : []),
  ];
}

/** Headings and small text are told by how a line starts. */
function drawMarkdownLines(text) {
  return text.split("\n").map((line) => {
    const style = LINE_STYLES.find(({ start }) => line.startsWith(start));
    const shown = style ? line.slice(style.start.length) : line;
    return element("div", style ? { className: style.className } : {}, drawText(shown));
  });
}

function drawRowComponent(component, messageId) {
  if (component.emoji?.id) unsupported("a custom emoji on a component");
  if (component.emoji && component.type !== BUTTON) unsupported("an emoji on a select");
  if (component.type === BUTTON) return drawButton(component, messageId);
  if (component.type === STRING_SELECT) return drawSelect(component, messageId);
  return unsupported(`component type ${component.type}`);
}

function drawButton(button, messageId) {
  return element(
    "button",
    {
      type: "button",
      className: `button style-${button.style}`,
      disabled: Boolean(button.disabled),
      onclick: () =>
        sendInteraction({
          type: COMPONENT_INTERACTION,
          data: { custom_id: button.custom_id, component_type: BUTTON },
          messageId,
        }),
    },
    [button.emoji?.name, button.label].filter(Boolean).join(" "),
  );
}

function drawSelect(select, messageId) {
  const fewestPicks = select.min_values ?? 1;
  if ((select.max_values ?? 1) !== 1 || ![0, 1].includes(fewestPicks)) {
    unsupported("a select of more than one option");
  }
  const key = `${messageId} ${select.custom_id}`;
  const shown =
    select.options.find((option) => option.value === pickedValues.get(key)) ??
    select.options.find((option) => option.default);
  const placeholder = select.placeholder ?? "Make a selection";
  const isOpen = openSelect?.key === key && !select.disabled;
  const combobox = element(
    "button",
    {
      type: "button",
      className: shown ? "combobox" : "combobox empty",
      disabled: Boolean(select.disabled),
      onclick: () => (isOpen ? closeSelect() : showOptions({ key, messageId })),
      role: "combobox",
      ariaLabel: placeholder,
      ariaHasPopup: "listbox",
      ariaExpanded: isOpen,
      ariaRequired: fewestPicks === 1,
    },
    shown?.label ?? placeholder,
  );
  const node = element("div", { className: "select" }, combobox);
  if (isOpen) node.append(drawOptions({ select, placeholder, shown, key, messageId }));
  return node;
}

function drawOptions({ select, placeholder, shown, key, messageId }) {
  return drawListbox(
    placeholder,
    select.options.map((option) => ({
      name: option.label,
      description: option.description,
      selected: option === shown,
      onpick: () => {
        closeSelect();
        // Assumed, and unknown for an optional select: agent_docs/discord_client.md, "Selects".
        if (option === shown) return;
        pickedValues.set(key, option.value);
        redrawEntry(messageId);
        sendInteraction({
          type: COMPONENT_INTERACTION,
          data: {
            custom_id: select.custom_id,
            component_type: STRING_SELECT,
            values: [option.value],
          },
          messageId,
        });
      },
    })),
  );
}

/** A list to pick from; each option is found by its exact name. */
function drawListbox(name, options) {
  const nodes = options.map((option) =>
    element(
      "div",
      {
        className: "option",
        onclick: option.onpick,
        role: "option",
        ariaLabel: option.name,
        ariaSelected: Boolean(option.selected),
      },
      element("div", { className: "option-name" }, option.name),
      option.description
        ? element("div", { className: "option-description" }, option.description)
        : null,
    ),
  );
  return element("div", { className: "listbox", role: "listbox", ariaLabel: name }, ...nodes);
}

function showOptions({ key, messageId }) {
  closeSelect();
  openSelect = { key, messageId };
  redrawEntry(messageId);
  const listbox = log.querySelector(".select .listbox");
  const { top, bottom } = log.getBoundingClientRect();
  const selectTop = listbox.parentElement.getBoundingClientRect().top;
  const fitsBelow = listbox.getBoundingClientRect().bottom <= bottom;
  const fitsAbove = selectTop - listbox.offsetHeight >= top;
  listbox.classList.toggle("above", !fitsBelow && fitsAbove);
}

function closeSelect() {
  if (!openSelect) return;
  const { messageId } = openSelect;
  openSelect = null;
  redrawEntry(messageId);
}

// --- Modal

function showModal() {
  const modal = state.modal?.id === closedModalId ? null : state.modal;
  if (drawnModal && drawnModal.id !== modal?.id) {
    drawnModal.node.remove();
    drawnModal = null;
  }
  if (!modal) return;
  if (!drawnModal) {
    // Drawn once, so that a later state leaves what was typed.
    drawnModal = { id: modal.id, node: drawDialog(modal) };
    document.body.append(drawnModal.node);
    drawnModal.node.querySelector("input, textarea").focus();
  }
  const failure = modal.failed_interaction
    ? [drawFailure(modal.failed_interaction, MODAL_FAILURE)]
    : [];
  drawnModal.node.querySelector(".modal-failure").replaceChildren(...failure);
}

function closeModal() {
  closedModalId = drawnModal.id;
  showModal();
}

function drawDialog(modal) {
  const inputs = modal.data.components.map((row) => drawTextInput(row.components[0]));
  const form = element(
    "form",
    {
      className: "dialog",
      role: "dialog",
      ariaModal: true,
      ariaLabel: modal.data.title,
      noValidate: true,
      onsubmit: (event) => {
        event.preventDefault();
        submitModal(modal, inputs);
      },
    },
    element("h2", {}, modal.data.title),
    ...inputs.map((input) => input.node),
    element("div", { className: "modal-failure" }),
    element(
      "footer",
      {},
      element("button", { type: "button", className: "button style-2", onclick: closeModal }, "Cancel"),
      element("button", { type: "submit", className: "button style-1" }, "Submit"),
    ),
  );
  return element("div", { className: "backdrop" }, form);
}

function drawTextInput(component) {
  if (component.type !== TEXT_INPUT) unsupported(`component type ${component.type} in a modal`);
  const field = element(component.style === PARAGRAPH ? "textarea" : "input", {
    value: component.value ?? "",
    placeholder: component.placeholder ?? "",
    autocomplete: "off",
    ariaLabel: component.label,
  });
  const problem = element("div", { className: "input-problem", role: "alert" });
  const isRequired = component.required ?? true;
  const node = element(
    "label",
    {},
    component.label,
    isRequired ? element("span", { className: "required" }, " *") : null,
    field,
    problem,
  );
  return { component, isRequired, field, problem, node };
}

function submitModal(modal, inputs) {
  for (const input of inputs) input.problem.textContent = textInputProblem(input);
  if (inputs.some((input) => input.problem.textContent)) return;
  sendInteraction({
    type: MODAL_INTERACTION,
    data: {
      custom_id: modal.data.custom_id,
      components: inputs.map(({ component, field }) => ({
        type: 1,
        components: [{ type: TEXT_INPUT, custom_id: component.custom_id, value: field.value }],
      })),
    },
    messageId: modal.message_id,
  });
}

function textInputProblem({ component, isRequired, field }) {
  const length = field.value.length;
  if (length === 0) return isRequired ? `${component.label}: this field is required` : "";
  const shortest = component.min_length ?? 0;
  const longest = component.max_length ?? 4000;
  if (length >= shortest && length <= longest) return "";
  return `${component.label}: ${shortest} to ${longest} characters, not ${length}`;
}

// --- Message box and commands

/** Every command that can be run, a subcommand by its full name. */
function runnableCommands() {
  const runnable = [];
  const collect = (node, path) => {
    const nested = (node.options ?? []).filter((option) =>
      [SUBCOMMAND, SUBCOMMAND_GROUP].includes(option.type),
    );
    if (nested.length) {
      nested.forEach((option) => collect(option, [...path, option]));
      return;
    }
    runnable.push({
      path,
      name: path.map((part) => part.name).join(" "),
      description: node.description,
      options: node.options ?? [],
    });
  };
  state.commands.forEach((command) => collect(command, [command]));
  return runnable;
}

function showMessageBox() {
  const label = `Message #${state.names.channel}`;
  const input = element("input", {
    placeholder: label,
    autocomplete: "off",
    oninput: () => showCommandMenu(input.value),
    ariaLabel: label,
  });
  composer.replaceChildren(element("div", { className: "box" }, input));
}

function showCommandMenu(typed) {
  const matching = typed
    ? runnableCommands().filter(({ name }) => `/${name}`.startsWith(typed))
    : [];
  const options = matching.map((command) => ({
    name: `/${command.name}`,
    description: command.description,
    onpick: () => showCommandForm(command),
  }));
  showPopup({ title: state.names.bot, name: "Commands", options });
}

/** Replaces the list over the message box; without options there is none. */
function showPopup({ title, name, options }) {
  composer.querySelector(".popup")?.remove();
  if (!options.length) return;
  const heading = element("div", { className: "popup-title" }, title);
  composer.prepend(element("div", { className: "popup" }, heading, drawListbox(name, options)));
}

function showCommandForm(command) {
  const pills = [];
  const problem = element("div", { className: "command-problem", role: "alert" });
  const pillBox = element("span", { className: "pills" });
  const end = element("input", {
    className: "end",
    autocomplete: "off",
    ariaLabel: "End of the command",
  });
  const form = element(
    "div",
    {
      className: "box command-form",
      role: "group",
      ariaLabel: `/${command.name}`,
      onkeydown: (event) => {
        if (event.key === "Enter") submitCommand({ command, pills, problem });
      },
    },
    element("span", { className: "command-chip" }, `/${command.name}`),
    pillBox,
    end,
  );

  const addPill = (option) => {
    const input = element("input", { autocomplete: "off", ariaLabel: option.name });
    pills.push({ option, input });
    pillBox.append(
      element("label", { className: "pill" }, element("span", {}, option.name), input),
    );
    showCommandOptions();
    input.focus();
  };
  const showCommandOptions = () => {
    const unused = command.options.filter((option) => !pills.some((pill) => pill.option === option));
    const options = unused.map((option) => ({
      name: option.name,
      description: option.description,
      onpick: () => addPill(option),
    }));
    showPopup({ title: "Options", name: "Options", options });
  };

  command.options.forEach(requireKnownOption);
  composer.replaceChildren(form, problem);
  showCommandOptions();
  command.options.filter((option) => option.required).forEach(addPill);
  (pills[0]?.input ?? end).focus();
}

function requireKnownOption(option) {
  const what = `command option ${option.name}`;
  if (![STRING_OPTION, INTEGER_OPTION].includes(option.type)) {
    unsupported(`${what} of type ${option.type}`);
  }
  if (option.choices?.length || option.autocomplete) unsupported(`${what} with choices`);
  if (option.min_length || option.max_length) unsupported(`${what} with a length limit`);
}

function submitCommand({ command, pills, problem }) {
  problem.textContent = pills.map(optionProblem).find(Boolean) ?? "";
  if (problem.textContent) return;
  const values = pills.map(({ option, input }) => ({
    name: option.name,
    type: option.type,
    value: option.type === INTEGER_OPTION ? Number(input.value) : input.value,
  }));
  const [root, ...nested] = command.path;
  const options = nested.reduceRight(
    (inner, part) => [{ name: part.name, type: part.type, options: inner }],
    values,
  );
  sendInteraction({
    type: COMMAND_INTERACTION,
    data: { id: root.id, name: root.name, type: CHAT_INPUT, guild_id: root.guild_id, options },
    commandLabel: `/${command.name}`,
  });
  showMessageBox();
}

function optionProblem({ option, input }) {
  if (!input.value) return `${option.name}: this option needs a value`;
  if (option.type !== INTEGER_OPTION) return "";
  const least = option.min_value ?? Number.MIN_SAFE_INTEGER;
  const most = option.max_value ?? Number.MAX_SAFE_INTEGER;
  const number = Number(input.value);
  if (/^-?\d+$/.test(input.value) && number >= least && number <= most) return "";
  return `${option.name}: a whole number from ${least} to ${most}, not ${input.value}`;
}
