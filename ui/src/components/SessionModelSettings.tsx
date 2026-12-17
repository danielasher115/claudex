import { useEffect, useState } from "react";
import { api, type Session } from "../api";
import { type ModelCatalog } from "./Models";
import { Select } from "./Select";
import { Dialog, Loading } from "./shared";

export function SessionModelSettings({ session, close, saved }: { session: Session; close: () => void; saved: () => void }) {
  const grok = session.provider === "grok";
  const [catalog, setCatalog] = useState<ModelCatalog | null>(null);
  const [chosenModel, setModel] = useState(session.next_turn_settings?.model ?? session.model);
  const [chosenEffort, setEffort] = useState(session.next_turn_settings?.effort ?? session.effort ?? "");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    if (grok) return;
    const request = new AbortController();
    api<ModelCatalog>("/api/models", undefined, request.signal).then(setCatalog)
      .catch(failure => { if (!request.signal.aborted) setError(failure.message); });
    return () => request.abort();
  }, [grok]);

  const model = catalog?.models.find(option => option.id === chosenModel)
    ?? catalog?.models.find(option => option.id === catalog.default_model);
  const modelId = grok ? chosenModel.trim() : model?.id ?? "";
  const grokEfforts = /^grok-4\.7(?:$|-)/.test(modelId) ? ["low", "medium", "high", "xhigh"]
    : ["none", "minimal", "low", "medium", "high", "xhigh", "max"];
  const effort = grok ? (grokEfforts.includes(chosenEffort) ? chosenEffort : "")
    : model?.efforts.includes(chosenEffort) ? chosenEffort
      : model?.efforts.includes(model.default_effort) ? model.default_effort : model?.efforts[0] ?? "";

  async function save() {
    if (!modelId || saving) return;
    setSaving(true);
    setError("");
    try {
      await api(`/api/sessions/${encodeURIComponent(session.id)}/model-settings`, { model: modelId, effort: effort || undefined });
      saved();
    } catch (failure) {
      setError((failure as Error).message);
      setSaving(false);
    }
  }

  return <Dialog title="Change model and effort" close={close} canClose={!saving}><div className="space-y-4 p-5">
    <p className="text-xs leading-relaxed text-muted">Applies to the next turn started through Claudex. The conversation stays open and the current turn continues.</p>
    <p className="notice text-xs leading-relaxed">Changing model or effort may reprocess the conversation and write a fresh prompt cache, which can increase token usage. Higher reasoning effort can also use more reasoning tokens.</p>
    {grok && <div className="grid gap-3 sm:grid-cols-2">
      <label className="block min-w-0 text-xs font-medium">Grok model
        <input className="launch-input" value={chosenModel} disabled={saving} onChange={event => { setModel(event.target.value); setEffort(""); }} />
      </label>
      <div className="min-w-0 text-xs font-medium"><div className="mb-2">Reasoning effort</div><Select label="Reasoning effort" value={effort} onChange={setEffort}
        disabled={saving} className="w-full" options={[{ value: "", label: "Keep current or use model default" }, ...grokEfforts.map(value => ({ value, label: value }))]} /></div>
    </div>}
    {!grok && !catalog && !error && <Loading label="Loading available models" />}
    {catalog && <div className="grid gap-3 sm:grid-cols-2">
      <div className="min-w-0 text-xs font-medium"><div className="mb-2">Model</div><Select label="Model" value={model?.id ?? ""} onChange={setModel}
        disabled={saving} className="w-full" options={catalog.models.map(option => ({ value: option.id, label: option.name }))} /></div>
      {model && model.efforts.length > 0 && <div className="min-w-0 text-xs font-medium"><div className="mb-2">Reasoning effort</div><Select label="Reasoning effort" value={effort} onChange={setEffort}
        disabled={saving} className="w-full" options={model.efforts.map(value => ({ value, label: value }))} /></div>}
    </div>}
    {error && <p role="alert" className="text-xs text-removed-ink">{error}</p>}
    <div className="flex justify-end gap-2">
      <button className="secondary-button" onClick={close} disabled={saving}>Cancel</button>
      <button className="rounded-lg bg-accent px-4 py-2 text-xs font-medium text-on-accent disabled:opacity-40" onClick={() => void save()} disabled={!modelId || saving || !session.can_send}>{saving ? "Saving…" : "Save for next turn"}</button>
    </div>
  </div></Dialog>;
}
