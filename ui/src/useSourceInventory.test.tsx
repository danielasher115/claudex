import { cleanup, renderHook, waitFor } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import type { Session } from "./api";
import { useSourceInventory } from "./useSourceInventory";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

test("reopening Sources catches up from the newest page to its previous item boundary", async () => {
  const session = (revision: string) => ({ id: "root", revision, title: "Session" } as Session);
  const item = (id: string, filename: string) => ({ id, type: "agentMessage", text: "[File](/repo/" + filename + ")" });
  const response = (items: ReturnType<typeof item>[], cursor: string | null) =>
    new Response(JSON.stringify({ items, next_cursor: cursor, source: "codex" }));
  const fetch = vi.fn()
    .mockResolvedValueOnce(response([item("previous-head", "shared.md")], "old"))
    .mockResolvedValueOnce(response([item("earlier", "old.md")], null))
    .mockResolvedValueOnce(response([item("newest", "shared.md")], "bridge"))
    .mockResolvedValueOnce(response([item("previous-head", "shared.md"), item("middle", "middle.md")], "old"));
  vi.stubGlobal("fetch", fetch);
  const { result, rerender } = renderHook(
    ({ open, revision }: { open: boolean; revision: string }) => useSourceInventory(open ? "root" : undefined, [], [session(revision)]),
    { initialProps: { open: true, revision: "first" } },
  );
  await waitFor(() => expect(result.current.loading).toBe(false));
  expect(result.current.sources).toHaveLength(2);
  rerender({ open: false, revision: "next" });
  rerender({ open: true, revision: "next" });
  await waitFor(() => expect(result.current.loading).toBe(false));
  expect(result.current.sources.map(source => source.href)).toEqual(["/repo/shared.md", "/repo/old.md", "/repo/middle.md"]);
  expect(fetch.mock.calls.map(([url]) => url)).toEqual([
    "/api/sessions/root/sources?view=inventory",
    "/api/sessions/root/sources?view=inventory&cursor=old",
    "/api/sessions/root/sources?view=inventory",
    "/api/sessions/root/sources?view=inventory&cursor=bridge",
  ]);
});

test("an open parent inventory refreshes only the child that published new media", async () => {
  const session = (id: string, revision: string) => ({ id, revision, title: id } as Session);
  const children = [{ thread_id: "child", parent_id: "root", name: "Child", depth: 1, cwd: "/repo" }];
  const childImage = { id: "capture", name: "capture.png", kind: "image", mime: "image/png", content_url: "/api/artifacts/capture/content" };
  let latest: unknown[] = [];
  const fetch = vi.fn(async (url: string) => new Response(JSON.stringify({
    items: url.includes("/child/") ? latest : [], next_cursor: null, source: "codex",
  })));
  vi.stubGlobal("fetch", fetch);

  const { result, rerender } = renderHook(
    ({ parentRevision, childRevision }) => useSourceInventory("root", children, [
      session("root", parentRevision), session("child", childRevision),
    ]),
    { initialProps: { parentRevision: "one:family:aaaaaaaaaaaaaaaa", childRevision: "one" } },
  );
  await waitFor(() => expect(result.current.loading).toBe(false));
  expect(result.current.sources).toEqual([]);

  latest = [{ id: "capture-step", type: "imageGeneration", images: [childImage] }];
  rerender({ parentRevision: "one:family:bbbbbbbbbbbbbbbb", childRevision: "two" });
  await waitFor(() => expect(result.current.sources.map(source => [source.name, source.sessionId, source.itemId]))
    .toEqual([["capture.png", "child", "capture-step"]]), { timeout: 3000 });

  expect(fetch.mock.calls.map(([url]) => url)).toEqual([
    "/api/sessions/root/sources?view=inventory",
    "/api/sessions/child/sources?view=inventory",
    "/api/sessions/child/sources?view=inventory",
  ]);
});
