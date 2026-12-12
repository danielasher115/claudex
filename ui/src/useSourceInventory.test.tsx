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
