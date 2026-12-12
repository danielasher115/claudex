export type TranscriptPosition = { kind: "latest" } | {
  kind: "history"; itemId?: string; offset: number; top: number; source: string; depth: number;
};

const rows = ".conversation-column > [data-item-id], .conversation-column > [data-work-item]";
const rowId = (row: HTMLElement) => row.dataset.itemId ?? row.dataset.workItem;
const key = (id: string) => `transcript-scroll:${id}`;

export function readTranscriptPosition(id: string): TranscriptPosition | null {
  try {
    const value = JSON.parse(localStorage.getItem(key(id)) ?? "null") as TranscriptPosition | null;
    if (value?.kind === "latest") return value;
    if (value?.kind === "history" && typeof value.source === "string" &&
        (value.itemId === undefined || typeof value.itemId === "string") &&
        Number.isFinite(value.offset) && Number.isFinite(value.top) && Number.isInteger(value.depth) && value.depth >= 0) return value;
  } catch { /* Scroll restoration can be unavailable when browser storage is restricted. */ }
  return null;
}

export function writeTranscriptPosition(id: string, position: TranscriptPosition) {
  try { localStorage.setItem(key(id), JSON.stringify(position)); }
  catch { /* The transcript is still usable when browser storage is restricted. */ }
}

export function visibleTranscriptRow(element: HTMLElement) {
  const top = element.getBoundingClientRect().top;
  for (const node of element.querySelectorAll<HTMLElement>(rows)) {
    const bounds = node.getBoundingClientRect();
    if (bounds.bottom > top && bounds.top < top + element.clientHeight) {
      return { node, itemId: rowId(node), offset: bounds.top - top };
    }
  }
}

export function findTranscriptRow(element: HTMLElement, itemId?: string) {
  if (!itemId) return;
  return Array.from(element.querySelectorAll<HTMLElement>(rows)).find(row => rowId(row) === itemId);
}

export function restoreTranscriptPosition(element: HTMLElement, position: Extract<TranscriptPosition, { kind: "history" }>, node?: HTMLElement) {
  let top = position.top;
  if (node) {
    const bounds = node.getBoundingClientRect();
    const offset = Math.max(position.offset, -(bounds.bottom - bounds.top));
    top = element.scrollTop + bounds.top - element.getBoundingClientRect().top - offset;
  }
  element.scrollTop = Math.max(0, Math.min(top, element.scrollHeight - element.clientHeight));
}
