import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeAll, expect, test, vi } from "vitest";
import { Launch } from "./Launch";

beforeAll(() => {
  HTMLDialogElement.prototype.showModal = function () { this.setAttribute("open", ""); };
  HTMLDialogElement.prototype.close = function () { this.removeAttribute("open"); };
  HTMLElement.prototype.showPopover = function () { this.style.display = "block"; };
  HTMLElement.prototype.hidePopover = function () { this.style.display = "none"; };
});

afterEach(() => {
  cleanup();
  localStorage.clear();
  vi.unstubAllGlobals();
});

test("launches Grok through the dashboard with a native model and effort", async () => {
  const request = vi.fn(async (path: string, _options?: RequestInit) => {
    const body = path === "/api/setup" ? { default_cwd: "/workspace" } :
      path === "/api/models" ? { models: [], providers: [{ id: "grok", name: "Grok", available: true }] } :
      { thread_id: "grok:example", status: "running" };
    return { ok: true, json: async () => body };
  });
  vi.stubGlobal("fetch", request);
  const launched = vi.fn();
  render(<Launch close={() => {}} launched={launched} />);
  await waitFor(() => expect(screen.getByRole("textbox", { name: "Workspace" })).toHaveProperty("value", "/workspace"));
  fireEvent.click(screen.getByRole("combobox", { name: "Runtime" }));
  fireEvent.click(screen.getByRole("option", { name: "Grok CLI" }));
  fireEvent.change(screen.getByRole("textbox", { name: "Task" }), { target: { value: "Review the request form" } });
  fireEvent.change(screen.getByRole("textbox", { name: "Grok model" }), { target: { value: "grok-example" } });
  fireEvent.click(screen.getByRole("combobox", { name: "Grok reasoning effort" }));
  fireEvent.click(screen.getByRole("option", { name: "low" }));
  fireEvent.click(screen.getByRole("combobox", { name: "Grok tool approvals" }));
  fireEvent.click(screen.getByRole("option", { name: "Auto Review" }));
  await act(async () => fireEvent.click(screen.getByRole("button", { name: "Launch agent" })));
  expect(launched).toHaveBeenCalledWith("grok:example");
  const post = request.mock.calls.find(([path]) => path === "/api/agents")?.[1];
  expect(JSON.parse(String(post?.body))).toMatchObject({
    provider: "grok", model: "grok-example", effort: "low", permission_mode: "auto", inherit_context: true, cwd: "/workspace", prompt: "Review the request form",
  });
});
