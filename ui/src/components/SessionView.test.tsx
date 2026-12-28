import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi, type Mock } from "vitest";
import type { Artifact, Child, Item, Session } from "../api";
import { SessionView } from "./SessionView";

vi.mock("./BackgroundShells", () => ({ BackgroundShells: () => null }));
let session: Session;
let items: Item[];
let children: Child[];
let contextUsage: unknown;
let cursor: string | null;
let source: string;
let request: Mock<(url: string, init?: RequestInit) => Promise<Response>>;
const response = (data: unknown) => new Response(JSON.stringify(data), { status: 200 });
const props = { id: "a", onChange: vi.fn(), pinned: false, togglePin: vi.fn() };

beforeEach(() => {
  localStorage.clear();
  session = { id: "a", title: "Composer controls", preview: "", cwd: "/repo", model: "codex", source: "codex", origin: "codex", status: "idle", flags: [], created_at: 1, updated_at: 1, archived: false, can_send: true, reason: null, messages: [] };
  items = []; children = []; contextUsage = null; cursor = null; source = "codex";
  HTMLElement.prototype.showPopover = vi.fn();
  HTMLElement.prototype.hidePopover = vi.fn();
  HTMLDialogElement.prototype.showModal = function () { this.setAttribute("open", ""); };
  HTMLDialogElement.prototype.close = function () { this.removeAttribute("open"); };
  request = vi.fn(async (url: string, init?: RequestInit) => {
    if (url.endsWith("/view")) return response({ session, history: { items, next_cursor: cursor, source, warning: null }, children, context_usage: contextUsage });
    if (init?.method === "POST") return response({ id: "sent", text: "Continue", mode: JSON.parse(String(init.body)).mode, status: "queued", created_at: 1 });
    return response({ status: "available", processes: [] });
  });
  vi.stubGlobal("fetch", request);
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.restoreAllMocks(); });

async function open() {
  const result = render(<SessionView {...props} />);
  await screen.findByText("This conversation is ready");
  return result;
}
function chooseMode(label: string) {
  fireEvent.click(screen.getByRole("combobox", { name: "Delivery mode" }));
  fireEvent.click(screen.getByText(label, { selector: "[role=option] span" }));
}

test("steer is the default and idle sends still start the next turn", async () => {
  await open();
  expect(within(screen.getByRole("combobox", { name: "Delivery mode" })).getByText("Steer now")).toBeTruthy();
  fireEvent.change(screen.getByRole("textbox", { name: "Message Codex" }), { target: { value: "Continue" } });
  fireEvent.keyDown(screen.getByRole("textbox", { name: "Message Codex" }), { key: "Enter" });
  await waitFor(() => expect(request.mock.calls.some(([, init]) => init?.method === "POST")).toBe(true));
  const body = JSON.parse(String(request.mock.calls.find(([, init]) => init?.method === "POST")![1]?.body));
  expect(body.mode).toBe("queue"); expect(body.expected_turn_id).toBeFalsy();
});

test("delivery selection persists globally across sessions and reloads", async () => {
  const first = await open(); chooseMode("After current work");
  expect(localStorage.getItem("delivery-mode")).toBe("queue"); first.unmount();
  session = { ...session, id: "b" };
  const second = render(<SessionView {...props} id="b" />);
  await screen.findByText("This conversation is ready");
  expect(within(screen.getByRole("combobox", { name: "Delivery mode" })).getByText("After current work")).toBeTruthy();
  chooseMode("Steer now"); second.unmount(); await open();
  expect(within(screen.getByRole("combobox", { name: "Delivery mode" })).getByText("Steer now")).toBeTruthy();
});

test("active default steering targets the current turn", async () => {
  session = { ...session, status: "active", active_turn_id: "turn-now" }; await open();
  fireEvent.change(screen.getByRole("textbox", { name: "Message Codex" }), { target: { value: "Continue" } });
  fireEvent.click(screen.getByRole("button", { name: "Steer Codex" }));
  await waitFor(() => expect(request.mock.calls.some(([, init]) => init?.method === "POST")).toBe(true));
  const body = JSON.parse(String(request.mock.calls.find(([, init]) => init?.method === "POST")![1]?.body));
  expect(body).toMatchObject({ mode: "steer", expected_turn_id: "turn-now" });
});

test("chat media opens a gallery across messages and resolves linked videos in their original scope", async () => {
  const file = (id: string, extension: string, kind: string, mime: string): Artifact => ({
    id, name: id + "." + extension, kind, mime, size: 100, characters: 0, pages: null,
    image_count: Number(kind === "image"), status: "prepared", content_url: "/api/artifacts/" + id + "/content",
  });
  const first = file("reference", "png", "image", "image/png");
  const second = file("result", "jpg", "image", "image/jpeg");
  const clip = file("walkthrough", "mp4", "video", "video/mp4");
  const diagram = file("diagram", "png", "image", "image/png");
  const notes = file("notes", "txt", "document", "text/plain");
  items = [
    { id: "prompt", type: "userMessage", text: "Review these", attachments: [first, notes] },
    { id: "generated", type: "imageGeneration", images: [second] },
    { id: "report", type: "agentMessage", text: "[Watch the walkthrough](/repo/walkthrough.mp4)" },
    { id: "diagram", type: "agentMessage", text: "![Inline diagram](/repo/diagram.png)" },
  ];
  const fetchView = request.getMockImplementation()!;
  request.mockImplementation((url, init) => url.endsWith("/files/preview")
    ? Promise.resolve(response(JSON.parse(String(init?.body)).href === "/repo/diagram.png" ? diagram : clip))
    : url.endsWith("/notes/preview") ? Promise.resolve(response({ text: "Reference notes", summary: "", images: [] }))
    : fetchView(url, init));

  render(<SessionView {...props} />);
  const chat = within(screen.getByRole("region", { name: "Conversation history" }));
  fireEvent.click(await chat.findByRole("button", { name: "Preview reference.png" }));
  const dialog = await screen.findByRole("dialog", { name: "Preview of reference.png" }, { timeout: 5000 });
  expect(within(dialog).getByLabelText("Media position").textContent).toBe("1 / 4");
  fireEvent.keyDown(dialog, { key: "ArrowRight" });
  expect(await screen.findByRole("dialog", { name: "Preview of result.jpg" })).toBe(dialog);
  expect(within(dialog).getByRole("img", { name: "result.jpg" })).toBeTruthy();
  fireEvent.click(within(dialog).getByRole("button", { name: "Next media" }));
  const video = await within(dialog).findByLabelText("walkthrough.mp4");
  expect(video.tagName).toBe("VIDEO");
  expect(within(dialog).getByLabelText("Media position").textContent).toBe("3 / 4");
  const scoped = request.mock.calls.find(([url]) => url.endsWith("/files/preview"))!;
  expect(scoped[0]).toBe("/api/sessions/a/files/preview");
  expect(JSON.parse(String(scoped[1]?.body))).toEqual({ item_id: "report", href: "/repo/walkthrough.mp4" });
  fireEvent.keyDown(video, { key: "ArrowLeft" });
  expect(within(dialog).getByLabelText("Media position").textContent).toBe("3 / 4");
  fireEvent.click(within(dialog).getByRole("button", { name: "Close dialog" }));

  fireEvent.click(chat.getByRole("button", { name: "Watch the walkthrough" }));
  const linked = await screen.findByRole("dialog", { name: "Preview of walkthrough.mp4" });
  expect(within(linked).getByLabelText("Media position").textContent).toBe("3 / 4");
  fireEvent.click(within(linked).getByRole("button", { name: "Previous media" }));
  expect(await within(linked).findByRole("img", { name: "result.jpg" })).toBeTruthy();
  fireEvent.click(within(linked).getByRole("button", { name: "Close dialog" }));

  fireEvent.click(chat.getByRole("button", { name: "Inline diagram" }));
  const inline = await screen.findByRole("dialog", { name: "Preview of diagram.png" });
  expect(await within(inline).findByRole("img", { name: "diagram.png" })).toBeTruthy();
  expect(within(inline).getByLabelText("Media position").textContent).toBe("4 / 4");
  expect(within(inline).getByRole("button", { name: "Next media" }).getAttribute("aria-disabled")).toBe("true");
  fireEvent.click(within(inline).getByRole("button", { name: "Close dialog" }));

  fireEvent.click(chat.getByRole("button", { name: "Preview notes.txt" }));
  const document = await screen.findByRole("dialog", { name: "Preview of notes.txt" });
  expect(await within(document).findByText("Reference notes")).toBeTruthy();
  expect(within(document).queryByRole("button", { name: "Next media" })).toBeNull();
});

test("changing model and effort in a running chat saves them for the next turn", async () => {
  session = { ...session, status: "active", model: "gpt-sol", effort: "high", active_turn_id: "turn-active" };
  const original = request.getMockImplementation()!;
  request.mockImplementation((url, init) => {
    if (url === "/api/models") return Promise.resolve(response({ default_model: "gpt-sol", models: [
      { id: "gpt-sol", name: "Sol", efforts: ["high"], default_effort: "high" },
      { id: "gpt-astra", name: "Astra", efforts: ["medium", "high"], default_effort: "high" },
    ] }));
    if (url === "/api/sessions/a/model-settings" && init?.method === "POST") {
      session = { ...session, next_turn_settings: JSON.parse(String(init.body)) };
      return Promise.resolve(response({ ...session.next_turn_settings, applies_to: "next_turn" }));
    }
    return original(url, init);
  });

  await open();
  fireEvent.click(screen.getByRole("button", { name: "Change model and effort" }));
  const modal = within(await screen.findByRole("dialog", { name: "Change model and effort" }));
  expect(modal.getByText(/fresh prompt cache/)).toBeTruthy();
  fireEvent.click(await modal.findByRole("combobox", { name: "Model" }));
  fireEvent.click(modal.getByRole("option", { name: "Astra", hidden: true }));
  fireEvent.click(modal.getByRole("combobox", { name: "Reasoning effort" }));
  fireEvent.click(modal.getByRole("option", { name: "medium", hidden: true }));
  fireEvent.click(modal.getByRole("button", { name: "Save for next turn" }));

  expect(await screen.findByText("Next turn · gpt-astra · medium")).toBeTruthy();
  expect(screen.getByRole("button", { name: "Change model and effort" }).textContent).toContain("gpt-sol");
  const posts = request.mock.calls.filter(([, init]) => init?.method === "POST");
  expect(posts.map(([url]) => url)).toEqual(["/api/sessions/a/model-settings"]);
  expect(JSON.parse(String(posts[0][1]?.body))).toEqual({ model: "gpt-astra", effort: "medium" });
});

test("the composer pill reuses native run patches and opens the matching diff", async () => {
  items = [{ id: "turn-one", type: "turn", status: "completed", diff: "--- a/example.txt\n+++ b/example.txt\n@@ -1 +1,2 @@\n-old\n+new\n+extra\n" }, { id: "turn-two", type: "turn", status: "completed" }];
  render(<SessionView {...props} />);
  const pill = await screen.findByRole("button", { name: "Review latest file changes" });
  expect(pill.closest(".composer-area")).toBeTruthy();
  expect(within(pill).getByText("1 file changed")).toBeTruthy();
  expect(within(pill).getByText("+2")).toBeTruthy(); expect(within(pill).getByText("-1")).toBeTruthy();
  fireEvent.click(pill); expect(await screen.findByRole("table", { name: "Diff for example.txt" })).toBeTruthy();
});

test("the context ring uses the latest native total and the recorded window", async () => {
  contextUsage = { last: { input_tokens: 430000, total_tokens: 464000 }, total: { total_tokens: 9000000 }, model_context_window: 828000 }; await open();
  const meter = screen.getByRole("meter", { name: "Context window" });
  expect(meter.getAttribute("aria-valuenow")).toBe("56");
  expect(meter.getAttribute("aria-valuetext")).toBe("464,000 / 828,000 tokens used");
  expect(screen.getByRole("tooltip").textContent).toContain("56% full");
  expect(screen.getByRole("tooltip").textContent).toContain("464,000 / 828,000 tokens used");
  expect(request.mock.calls.every(([url]) => !url.includes("/details"))).toBe(true);
});

test("the context tooltip escapes a clipped pane and follows its ring while focused or hovered", async () => {
  contextUsage = { last: { total_tokens: 500 }, model_context_window: 1000 };
  const view = await open();
  view.container.style.overflow = "hidden";
  const meter = screen.getByRole("meter", { name: "Context window" });
  const tooltip = screen.getByRole("tooltip");
  let left = 600;
  vi.stubGlobal("innerWidth", 800);
  vi.spyOn(meter, "getBoundingClientRect").mockImplementation(() => ({ left, top: 500, width: 28, height: 28, right: left + 28, bottom: 528, x: left, y: 500, toJSON: () => ({}) }));
  Object.defineProperty(tooltip, "offsetWidth", { configurable: true, value: 256 });
  Object.defineProperty(tooltip, "offsetHeight", { configurable: true, value: 120 });
  fireEvent.focus(meter);
  expect(view.container.contains(tooltip)).toBe(false);
  expect(document.body.contains(tooltip)).toBe(true);
  expect(tooltip.style.left).toBe("486px");
  expect(tooltip.style.top).toBe("368px");
  left = 750; fireEvent.scroll(view.container);
  expect(tooltip.style.left).toBe("536px");
  expect(tooltip.style.getPropertyValue("--tooltip-arrow-x")).toBe("227px");
  vi.stubGlobal("innerWidth", 1000); fireEvent.resize(window);
  expect(tooltip.style.left).toBe("636px");
  expect(tooltip.style.getPropertyValue("--tooltip-arrow-x")).toBe("127px");
  fireEvent.mouseEnter(meter); fireEvent.blur(meter);
  left = 0; fireEvent.resize(window);
  expect(tooltip.style.left).toBe("8px");
  expect(tooltip.style.getPropertyValue("--tooltip-arrow-x")).toBe("5px");
  fireEvent.mouseLeave(meter);
  left = 300; fireEvent.scroll(view.container);
  expect(tooltip.style.left).toBe("8px");
});

test("unknown context usage never turns cumulative session tokens into a context total", async () => {
  session = { ...session, tokens: 9000000 }; await open();
  expect(screen.queryByRole("meter")).toBeNull();
  expect(screen.getByRole("tooltip").textContent).toContain("Context usage has not been recorded");
  expect(screen.getByRole("tooltip").textContent).not.toContain("9,000,000");
});

test.each([
  [{ last: { input_tokens: 0 }, model_context_window: 1000 }, "0", "0 / 1,000 tokens used"],
  [{ last: { input_tokens: 250 }, model_context_window: 1000 }, "25", "250 / 1,000 tokens used"],
])("the ring accepts recorded input snapshots including zero (%j)", async (usage, percent, text) => {
  contextUsage = usage; await open();
  const meter = screen.getByRole("meter", { name: "Context window" });
  expect(meter.getAttribute("aria-valuenow")).toBe(percent);
  expect(meter.getAttribute("aria-valuetext")).toBe(text);
});

test("a context window without a latest native usage count remains unknown", async () => {
  contextUsage = { total: { total_tokens: 9000000 }, model_context_window: 828000 }; await open();
  expect(screen.queryByRole("meter")).toBeNull();
});

test("inspecting a tool prevents incoming updates from snapping the conversation to the bottom", async () => {
  items = [{ id: "turn", type: "turn", turn_id: "t", status: "completed" }, { id: "cmd", type: "commandExecution", turn_id: "t", command: "npm test", status: "completed", aggregatedOutput: "All checks passed" }];
  const view = render(<SessionView {...props} summary={{ ...session, revision: "one" }} />);
  const toggle = await screen.findByRole("button", { name: /Terminal.*npm test/ });
  const scroller = view.container.querySelector(".overscroll-contain") as HTMLElement;
  Object.defineProperty(scroller, "scrollHeight", { configurable: true, value: 1500 });
  scroller.scrollTop = 800;
  fireEvent.click(toggle);
  expect(screen.getByRole("button", { name: "Jump to latest" })).toBeTruthy();
  items = [...items, { id: "new", type: "agentMessage", turn_id: "t", text: "A later update" }];
  view.rerender(<SessionView {...props} summary={{ ...session, revision: "two" }} />);
  await screen.findByText("A later update");
  expect(scroller.scrollTop).toBe(800);
});

test("new activity keeps previously loaded prompts in the transcript", async () => {
  items = [{ id: "prompt", type: "userMessage", text: "Original prompt" }];
  const view = render(<SessionView {...props} summary={{ ...session, revision: "one" }} />);
  await screen.findByText("Original prompt");
  items = [
    ...items,
    ...Array.from({ length: 100 }, (_, index) => ({ id: `command-${index}`, type: "commandExecution", status: "completed" })),
    { id: "latest", type: "agentMessage", text: "Latest response" },
  ];
  view.rerender(<SessionView {...props} summary={{ ...session, revision: "two" }} />);
  await screen.findByText("Latest response");
  expect(screen.getByText("Original prompt")).toBeTruthy();
});

test("scrolling up pages earlier history once and keeps the current line in view", async () => {
  items = [{ id: "current", type: "userMessage", text: "Current prompt" }];
  cursor = "before/current";
  let resolvePage!: (page: Response) => void;
  const fetchView = request.getMockImplementation()!;
  request.mockImplementation((url: string, init?: RequestInit) => url.includes("/history?")
    ? new Promise<Response>(resolve => { resolvePage = resolve; })
    : fetchView(url, init));
  const historyRequests = () => request.mock.calls.filter(([url]) => url.includes("/history?"));
  const view = render(<SessionView {...props} summary={{ ...session, revision: "one" }} />);
  const prompt = (await screen.findByText("Current prompt")).closest("article")!;
  const scroller = view.container.querySelector<HTMLElement>(".session-scroll")!;
  const includesOlder = () => Boolean(view.container.querySelector('[data-item-id="old"]'));
  Object.defineProperties(scroller, {
    clientHeight: { value: 500 },
    scrollHeight: { get: () => includesOlder() ? 2500 : 1500 },
  });
  vi.spyOn(prompt, "getBoundingClientRect").mockImplementation(() => {
    const top = 180 + (includesOlder() ? 600 : 0) - scroller.scrollTop;
    return { top, bottom: top + 100 } as DOMRect;
  });
  fireEvent.pointerDown(scroller);
  scroller.scrollTop = 1000;
  fireEvent.scroll(scroller);
  expect(historyRequests()).toHaveLength(0);

  scroller.scrollTop = 60;
  fireEvent.scroll(scroller);
  expect(historyRequests().map(([url]) => url)).toEqual(["/api/sessions/a/history?cursor=before%2Fcurrent"]);
  scroller.scrollTop = 45;
  fireEvent.scroll(scroller);
  items = [...items, { id: "stream", type: "agentMessage", text: "An incoming update" }];
  view.rerender(<SessionView {...props} summary={{ ...session, revision: "two" }} />);
  await screen.findByText("An incoming update");
  expect(historyRequests()).toHaveLength(1);
  const before = prompt.getBoundingClientRect().top;

  resolvePage(response({ items: [{ id: "old", type: "agentMessage", text: "Earlier turn" }], next_cursor: "before/older", source, warning: null }));
  await screen.findByText("Earlier turn");
  expect(scroller.scrollTop).toBe(645);
  expect(prompt.getBoundingClientRect().top).toBe(before);
  fireEvent.scroll(scroller);
  expect(historyRequests()).toHaveLength(1);
});

test("an in-flight older page is discarded when the transcript source changes", async () => {
  items = [{ id: "current", type: "userMessage", text: "Codex prompt" }];
  cursor = "old-cursor";
  let resolvePage!: (page: Response) => void;
  const fetchView = request.getMockImplementation()!;
  request.mockImplementation((url: string, init?: RequestInit) => url.includes("/history?")
    ? new Promise<Response>(resolve => { resolvePage = resolve; })
    : fetchView(url, init));
  const view = render(<SessionView {...props} summary={{ ...session, revision: "one" }} />);
  await screen.findByText("Codex prompt");
  const history = screen.getByRole("region", { name: "Conversation history" });
  Object.defineProperty(history, "clientHeight", { value: 400 });
  fireEvent.keyDown(history, { key: "PageUp" });
  const signal = request.mock.calls.find(([url]) => url.includes("/history?"))![1]?.signal;

  items = [{ id: "recorded", type: "userMessage", text: "Recorded prompt" }];
  source = "recorded";
  cursor = null;
  view.rerender(<SessionView {...props} summary={{ ...session, revision: "two" }} />);
  await screen.findByText("Recorded prompt");
  expect(signal?.aborted).toBe(true);
  await act(async () => resolvePage(response({ items: [{ id: "stale", type: "userMessage", text: "Stale page" }], next_cursor: "stale", source: "codex", warning: null })));
  expect(screen.queryByText("Stale page")).toBeNull();
  expect(screen.queryByRole("button", { name: "Load earlier conversation" })).toBeNull();
});


function mockTranscriptLayout(rows: Record<string, number>, height: number | ((element: HTMLElement) => number)) {
  const scrollClass = "session-scroll";
  vi.spyOn(Element.prototype, "clientHeight", "get").mockImplementation(function (this: HTMLElement) {
    return this.classList.contains(scrollClass) && !this.closest("[hidden]") ? 400 : 0;
  });
  vi.spyOn(Element.prototype, "scrollHeight", "get").mockImplementation(function (this: HTMLElement) {
    return this.classList.contains(scrollClass) ? (typeof height === "number" ? height : height(this)) : 0;
  });
  vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
    const scroller = this.closest<HTMLElement>(`.${scrollClass}`);
    const position = rows[this.dataset.itemId ?? ""];
    const top = scroller && position !== undefined ? position - scroller.scrollTop : 0;
    return { top, bottom: position !== undefined ? top + 100 : this.clientHeight } as DOMRect;
  });
}

test("a first visit stays on the newest message when older content grows above it", async () => {
  items = [{ id: "latest", type: "agentMessage", text: "Latest response" }];
  cursor = "earlier";
  mockTranscriptLayout({ earlier: 100, latest: 800 }, element => element.querySelector('[data-item-id="earlier"]') ? 950 : 450);
  const fetchView = request.getMockImplementation()!;
  request.mockImplementation((url: string, init?: RequestInit) => {
    if (url.includes("cursor=earlier")) return Promise.resolve(response({
      items: [{ id: "earlier", type: "userMessage", text: "Earlier request" }], next_cursor: "deeper", source, warning: null,
    }));
    return fetchView(url, init);
  });

  render(<SessionView {...props} />);
  const earlier = await screen.findByText("Earlier request");
  const latest = await screen.findByText("Latest response");
  const scroller = screen.getByRole("region", { name: "Conversation history" });
  expect(earlier.compareDocumentPosition(latest) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(scroller.scrollTop).toBe(550);

  scroller.scrollTop = 0;
  fireEvent.scroll(scroller);
  expect(scroller.scrollTop).toBe(550);
  expect(screen.queryByRole("button", { name: "Jump to latest" })).toBeNull();
  expect(request.mock.calls.filter(([url]) => url.includes("/history?"))).toHaveLength(1);
});

test("a remounted agent restores its earlier transcript line through consecutive pages", async () => {
  const firstPrompt = { id: "old", type: "userMessage", text: "Earlier prompt" };
  const latest = { id: "current", type: "agentMessage", text: "Current answer" };
  const middle = { id: "middle", type: "agentMessage", text: "Middle answer" };
  const rows = { old: 300, middle: 620, current: 1000 };
  mockTranscriptLayout(rows, 1500);
  items = [firstPrompt, middle, latest];
  const first = render(<SessionView {...props} />);
  await screen.findByText("Earlier prompt");
  const original = first.container.querySelector<HTMLElement>(".session-scroll")!;
  fireEvent.pointerDown(original);
  original.scrollTop = 280;
  fireEvent.scroll(original);
  first.unmount();

  items = [{ id: "other", type: "agentMessage", text: "Other agent answer" }];
  const other = render(<SessionView {...props} id="another-agent" embedded />);
  await screen.findByText("Other agent answer");
  expect(other.container.querySelector<HTMLElement>(".session-scroll")!.scrollTop).toBeGreaterThan(1000);
  other.unmount();

  items = [latest];
  cursor = "recent-page";
  rows.old = 460;
  const fetchView = request.getMockImplementation()!;
  request.mockImplementation((url: string, init?: RequestInit) => {
    if (url.includes("cursor=recent-page")) return Promise.resolve(response({ items: [middle], next_cursor: "old-page", source, warning: null }));
    if (url.includes("cursor=old-page")) return Promise.resolve(response({ items: [firstPrompt], next_cursor: "unused-page", source, warning: null }));
    return fetchView(url, init);
  });
  const second = render(<SessionView {...props} />);
  await screen.findByText("Earlier prompt");
  expect(second.container.querySelector<HTMLElement>(".session-scroll")!.scrollTop).toBe(440);
  expect(request.mock.calls.filter(([url]) => url.includes("/history?")).map(([url]) => url)).toEqual([
    "/api/sessions/a/history?cursor=recent-page", "/api/sessions/a/history?cursor=old-page",
  ]);

  const restored = second.container.querySelector<HTMLElement>(".session-scroll")!;
  restored.scrollTop = 1100;
  fireEvent.scroll(restored);
  second.unmount();
  const third = render(<SessionView {...props} />);
  await screen.findByText("Current answer");
  expect(third.container.querySelector<HTMLElement>(".session-scroll")!.scrollTop).toBe(1100);
  expect(request.mock.calls.filter(([url]) => url.includes("/history?"))).toHaveLength(2);
});

test("a hidden pane does not replace its saved position before it becomes visible", async () => {
  items = [{ id: "prompt", type: "userMessage", text: "Saved prompt" }];
  mockTranscriptLayout({ prompt: 350 }, 1500);
  const previous = render(<SessionView {...props} />);
  await screen.findByText("Saved prompt");
  const original = previous.container.querySelector<HTMLElement>(".session-scroll")!;
  fireEvent.pointerDown(original);
  original.scrollTop = 330;
  fireEvent.scroll(original);
  fireEvent(window, new Event("pagehide"));
  previous.unmount();

  const hidden = render(<div hidden><SessionView {...props} /></div>);
  await screen.findByText("Saved prompt");
  fireEvent.scroll(hidden.container.querySelector(".session-scroll")!);
  hidden.unmount();

  let resized!: () => void;
  vi.stubGlobal("ResizeObserver", class {
    constructor(callback: () => void) { resized = callback; }
    observe() {}
    disconnect() {}
  });
  const reopened = render(<div hidden><SessionView {...props} /></div>);
  await screen.findByText("Saved prompt");
  const scroller = reopened.container.querySelector<HTMLElement>(".session-scroll")!;
  expect(scroller.scrollTop).toBe(0);
  reopened.rerender(<div><SessionView {...props} /></div>);
  act(() => resized());
  expect(scroller.scrollTop).toBe(330);
});

test("transcript reflow keeps the reading anchor when the side pane changes width", async () => {
  items = [{ id: "prompt", type: "userMessage", text: "Saved prompt" }];
  const rows = { prompt: 350 };
  mockTranscriptLayout(rows, 1500);
  let width = 600;
  vi.spyOn(Element.prototype, "clientWidth", "get").mockImplementation(function (this: HTMLElement) {
    return this.classList.contains("conversation-column") ? width : 0;
  });
  const view = render(<SessionView {...props} />);
  await screen.findByText("Saved prompt");
  const scroller = view.container.querySelector<HTMLElement>(".session-scroll")!;
  fireEvent.pointerDown(scroller);
  scroller.scrollTop = 330;
  fireEvent.scroll(scroller);

  rows.prompt = 460;
  width = 900;
  scroller.scrollTop = 400;
  fireEvent.scroll(scroller);
  expect(scroller.scrollTop).toBe(440);
});

test("a replacement pane restores the position flushed by the pane it replaces", async () => {
  items = [{ id: "prompt", type: "userMessage", text: "Saved prompt" }];
  mockTranscriptLayout({ prompt: 350 }, 1500);
  const view = render(<SessionView key="previous-pane" {...props} />);
  await screen.findByText("Saved prompt");
  const previous = view.container.querySelector<HTMLElement>(".session-scroll")!;
  fireEvent.pointerDown(previous);
  previous.scrollTop = 330;
  fireEvent.scroll(previous);
  view.rerender(<SessionView key="replacement-pane" {...props} />);

  await screen.findByText("Saved prompt");
  expect(view.container.querySelector<HTMLElement>(".session-scroll")!.scrollTop).toBe(330);
});


test("a resize before the first history commit keeps the saved position pending", async () => {
  items = [{ id: "prompt", type: "userMessage", text: "Saved prompt" }];
  localStorage.setItem("transcript-scroll:a", JSON.stringify({
    kind: "history", itemId: "prompt", offset: 20, top: 330, source, depth: 0,
  }));
  mockTranscriptLayout({ prompt: 350 }, element => element.querySelector("[data-item-id]") ? 1500 : 400);
  let resized!: () => void;
  vi.stubGlobal("ResizeObserver", class {
    constructor(callback: () => void) { resized = callback; }
    observe() {}
    disconnect() {}
  });
  let resolveView!: (view: Response) => void;
  request.mockImplementation(() => new Promise<Response>(resolve => { resolveView = resolve; }));
  const view = render(<SessionView {...props} />);
  await act(async () => {
    const data = { session, history: { items, next_cursor: null, source, warning: null } };
    resolveView({ ok: true, json: async () => data } as Response);
    // Run the observer after the request resolves and before React flushes its updates.
    for (let tick = 0; tick < 5; tick++) await Promise.resolve();
    expect(screen.queryByText("Saved prompt")).toBeNull();
    resized();
  });
  await screen.findByText("Saved prompt");
  expect(view.container.querySelector<HTMLElement>(".session-scroll")!.scrollTop).toBe(330);
});


test("wheel interaction stops automatically paging to the saved position", async () => {
  items = [{ id: "current", type: "agentMessage", text: "Current answer" }];
  cursor = "recent";
  localStorage.setItem("transcript-scroll:a", JSON.stringify({
    kind: "history", itemId: "target", offset: 20, top: 400, source, depth: 2,
  }));
  mockTranscriptLayout({ current: 500, middle: 200 }, 1500);
  let resolvePage!: (page: Response) => void;
  const fetchView = request.getMockImplementation()!;
  request.mockImplementation((url: string, init?: RequestInit) => url.includes("/history?")
    ? new Promise<Response>(resolve => { resolvePage = resolve; })
    : fetchView(url, init));
  const view = render(<SessionView {...props} />);
  await waitFor(() => expect(resolvePage).toBeDefined());

  fireEvent.wheel(view.container.querySelector(".session-scroll")!, { deltaY: 150 });
  resolvePage(response({
    items: [{ id: "middle", type: "agentMessage", text: "Another page" }],
    next_cursor: "still-older", source, warning: null,
  }));
  await screen.findByText("Another page");
  expect(request.mock.calls.filter(([url]) => url.includes("/history?"))).toHaveLength(1);
});


test("subagents nest under their direct parent and event links use matching names", async () => {
  session = { ...session, parent_id: "direct-parent", root_id: "top-parent", depth: 1 };
  children = [
    { thread_id: "grandchild", parent_id: "child", name: "Verify parser", depth: 3, cwd: "/repo", status: "idle", model: "codex", origin: "native" },
    { thread_id: "child", parent_id: "a", name: "Inspect parser", depth: 2, cwd: "/repo", status: "active", model: "codex", origin: "gateway", agent_path: "/root/parser" },
    { thread_id: "sibling", parent_id: "a", name: "Review API", depth: 2, cwd: "/repo", status: "idle", origin: "native" },
  ];
  items = [
    { id: "spawn", type: "collabAgentToolCall", tool: "spawn_agent", status: "completed", receiverThreadIds: ["grandchild"] },
    { id: "activity", type: "subAgentActivity", agentThreadId: "child", agentPath: "/root/parser", kind: "started" },
  ];
  const select = vi.fn();
  render(<SessionView {...props} select={select} />);
  const tree = await screen.findByRole("list", { name: "Subagents" });
  expect(tree.children).toHaveLength(2);
  const nested = within(tree).getByRole("list", { name: "Subagents of Inspect parser" });
  expect(within(nested).getByRole("button", { name: "Open chat for Verify parser" })).toBeTruthy();
  expect(within(nested).getByText("Idle")).toBeTruthy();
  expect(within(nested).getByText("codex")).toBeTruthy();
  fireEvent.click(within(tree).getByRole("button", { name: "Subagents of Inspect parser" }));
  expect(within(tree).queryByText("Verify parser")).toBeNull();
  fireEvent.click(within(tree).getByRole("button", { name: "Subagents of Inspect parser" }));
  fireEvent.click(within(tree).getByRole("button", { name: "Open chat for Verify parser" }));
  expect(select).toHaveBeenLastCalledWith("grandchild");
  fireEvent.click(screen.getByRole("button", { name: "Back to parent" }));
  expect(select).toHaveBeenLastCalledWith("direct-parent");
  fireEvent.click(screen.getByRole("button", { name: "Expand tools" }));
  const eventLink = await screen.findByRole("button", { name: "Verify parser" });
  fireEvent.click(eventLink);
  expect(select).toHaveBeenLastCalledWith("grandchild");
  const activity = document.querySelector('[data-codex-type="subAgentActivity"]') as HTMLElement;
  fireEvent.click(within(activity).getByRole("button", { name: "Inspect parser" }));
  expect(select).toHaveBeenLastCalledWith("child");
});

test("short folded history automatically loads earlier pages until the viewport is filled", async () => {
  items = [{ id: "latest", type: "commandExecution", command: "git status", status: "completed" }];
  cursor = "before-latest";
  mockTranscriptLayout({ opening: 30 }, element => element.querySelector('[data-item-id="opening"]') ? 800 : 400);
  const fetchView = request.getMockImplementation()!;
  request.mockImplementation((url, init) => {
    if (url.includes("cursor=before-latest")) return Promise.resolve(response({
      items: [{ id: "middle", type: "commandExecution", command: "git diff", status: "completed" }],
      next_cursor: "before-middle", source, warning: null,
    }));
    if (url.includes("cursor=before-middle")) return Promise.resolve(response({
      items: [{ id: "opening", type: "userMessage", text: "The opening prompt" }],
      next_cursor: "stop-after-fill", source, warning: null,
    }));
    return fetchView(url, init);
  });
  const view = render(<SessionView {...props} />);
  expect(await screen.findByText("The opening prompt")).toBeTruthy();
  expect(request.mock.calls.filter(([url]) => url.includes("/history?")).map(([url]) => url)).toEqual([
    "/api/sessions/a/history?cursor=before-latest",
    "/api/sessions/a/history?cursor=before-middle",
  ]);
  expect(view.container.querySelector<HTMLElement>(".session-scroll")!.scrollTop).toBe(400);
  expect(screen.queryByRole("button", { name: "Load earlier conversation" })).toBeNull();
});

test("upward wheel input reaches deeper pages after the automatic fill limit", async () => {
  items = [{ id: "newest", type: "commandExecution", command: "git status", status: "completed" }];
  cursor = "1";
  mockTranscriptLayout({}, 400);
  const fetchView = request.getMockImplementation()!;
  request.mockImplementation((url, init) => {
    const match = /\/history\?cursor=(\d+)/.exec(url);
    if (!match) return fetchView(url, init);
    const page = Number(match[1]);
    return Promise.resolve(response({
      items: [{ id: "cmd-" + page, type: "commandExecution", command: "git diff", status: "completed" }],
      next_cursor: String(page + 1), source, warning: null,
    }));
  });
  const pages = () => request.mock.calls.filter(([url]) => url.includes("/history?"));
  render(<SessionView {...props} />);
  await screen.findByRole("button", { name: "Ran 9 commands" }, { timeout: 5000 });
  expect(pages()).toHaveLength(8);
  fireEvent.wheel(screen.getByRole("region", { name: "Conversation history" }), { deltaY: -100 });
  await screen.findByRole("button", { name: "Ran 10 commands" });
  expect(pages()).toHaveLength(9);
});

test("an automatic history failure waits for retry instead of repeating the request", async () => {
  items = [{ id: "latest", type: "agentMessage", text: "Recent update" }];
  cursor = "older";
  mockTranscriptLayout({}, 400);
  const fetchView = request.getMockImplementation()!;
  let attempts = 0;
  request.mockImplementation((url, init) => {
    if (!url.includes("/history?")) return fetchView(url, init);
    if (++attempts === 1) return Promise.resolve(new Response(JSON.stringify({ error: "History unavailable" }), { status: 503 }));
    return Promise.resolve(response({ items: [{ id: "old", type: "userMessage", text: "Earlier prompt" }], next_cursor: null, source, warning: null }));
  });
  render(<SessionView {...props} />);
  const retry = await screen.findByRole("button", { name: "Retry earlier messages" });
  expect(attempts).toBe(1);
  fireEvent.click(retry);
  expect(await screen.findByText("Earlier prompt")).toBeTruthy();
  expect(attempts).toBe(2);
});


test("Grok shows pending native usage and a labeled recent-message estimate", async () => {
  session = { ...session, provider: "grok", status: "active", active_turn_id: "turn", can_steer: false };
  contextUsage = { kind: "grok_pending", estimated_tokens: 1234 };
  await open();
  fireEvent.mouseEnter(screen.getByRole("img", { name: "Context window" }));
  const tooltip = screen.getByRole("tooltip");
  expect(tooltip.textContent).toContain("Waiting for Grok to report usage");
  expect(tooltip.textContent).toContain("About 1,234 tokens in recent visible messages");
  expect(screen.queryByRole("meter", { name: "Context window" })).toBeNull();
});

test("Grok turn totals do not fill the context meter", async () => {
  session = { ...session, provider: "grok" };
  contextUsage = { kind: "grok_turn", last: { total_tokens: 476897 }, model_context_window: 256000 };
  await open();
  fireEvent.mouseEnter(screen.getByRole("img", { name: "Context window" }));
  const tooltip = screen.getByRole("tooltip");
  expect(tooltip.textContent).toContain("476,897 tokens · Latest turn total");
  expect(tooltip.textContent).toContain("256,000 token model window");
  expect(screen.queryByRole("meter", { name: "Context window" })).toBeNull();
});
