import { useEffect, useRef, useState } from "react";
import { errorMessage } from "../api/errorMessage";
import "../assets/css/RoleInstructions.css";

const API_URL = import.meta.env.VITE_API_URL || "";
type Audience = "annotator" | "reviewer";
type Instructions = { text: string; version: number };
type Props = { role: Audience; onDirtyChange?: (dirty: boolean) => void };

async function requestInstructions(role: Audience, signal: AbortSignal, update?: Instructions): Promise<Instructions> {
  const response = await fetch(`${API_URL}/api/instructions/${role}`, {
    method: update ? "PUT" : "GET",
    headers: {
      Authorization: `Bearer ${localStorage.getItem("access_token")}`,
      ...(update && { "Content-Type": "application/json" }),
    },
    body: update && JSON.stringify(update),
    signal,
  });
  const result = await response.json().catch(() => null);
  if (!response.ok) {
    throw new Error(errorMessage(result?.detail, `Could not ${update ? "save" : "load"} instructions (${response.status}).`));
  }
  if (typeof result?.text !== "string" || !Number.isSafeInteger(result.version)) {
    throw new Error("The server returned invalid instructions.");
  }
  return result;
}

export default function RoleInstructions({ role, onDirtyChange }: Props) {
  const label = role === "annotator" ? "Annotation instructions" : "Review instructions";
  const [saved, setSaved] = useState<Instructions | null>(null);
  const [draft, setDraft] = useState("");
  const [error, setError] = useState("");
  const [reload, setReload] = useState(0);
  const [saving, setSaving] = useState(false);
  const dirty = saved !== null && saved.text !== draft;

  useEffect(() => {
    const controller = new AbortController();
    const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(15000)]);
    requestInstructions(role, signal)
      .then(data => {
        if (controller.signal.aborted) return;
        setSaved(data);
        setDraft(data.text);
      })
      .catch(cause => {
        if (!controller.signal.aborted) setError(cause instanceof Error ? cause.message : "Could not load instructions.");
      });
    return () => controller.abort();
  }, [role, reload]);

  function retry() {
    if (dirty && !window.confirm("Discard your draft and reload the published instructions?")) return;
    onDirtyChange?.(false);
    setSaved(null);
    setError("");
    setReload(value => value + 1);
  }

  async function save() {
    if (!saved || saving || !dirty) return;
    setSaving(true);
    setError("");
    try {
      const data = await requestInstructions(role, AbortSignal.timeout(15000), { text: draft, version: saved.version });
      setSaved(data);
      setDraft(data.text);
      onDirtyChange?.(false);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not save instructions.");
    } finally {
      setSaving(false);
    }
  }

  const message = error ? <p role="alert">{error} <button type="button" onClick={retry}>Reload instructions</button></p>
    : !saved && <p>Loading instructions…</p>;

  if (!onDirtyChange) return (
    <details className="role-instructions" open>
      <summary>{label}</summary>
      {message}
      {saved && <p>{saved.text || "No instructions have been posted yet."}</p>}
    </details>
  );

  return (
    <section aria-label={label}>
      <label htmlFor={role + "-instructions"}>{label}</label>
      {message}
      {saved && <>
        <textarea id={role + "-instructions"} rows={5} maxLength={10000} disabled={saving} value={draft}
          onChange={event => {
            setDraft(event.target.value);
            onDirtyChange(event.target.value !== saved.text);
          }} />
        <div className="instruction-actions">
          <button type="button" disabled={!dirty || saving} onClick={() => void save()}>Save {role} instructions</button>
          <span role="status">{saving ? "Saving…" : dirty ? "Unsaved changes" : saved.text ? "Published" : "No instructions posted"}</span>
        </div>
      </>}
    </section>
  );
}

export function InstructionsDialog({ onClose }: { onClose: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const dirty = useRef(new Set<Audience>());
  useEffect(() => {
    const element = dialog.current;
    element?.showModal();
    return () => element?.close();
  }, []);

  function close() {
    if (dirty.current.size && !window.confirm("Discard unsaved instructions?")) return;
    dialog.current?.close();
    onClose();
  }

  return (
    <dialog className="instructions-dialog" ref={dialog} aria-labelledby="instructions-title"
      onCancel={event => { event.preventDefault(); close(); }}>
      <header>
        <h2 id="instructions-title">Study instructions</h2>
        <button type="button" onClick={close}>Close</button>
      </header>
      <p>Save each role separately. The text appears on that role’s dashboard. Clear the text and save to remove it.</p>
      {(["annotator", "reviewer"] as const).map(role =>
        <RoleInstructions key={role} role={role} onDirtyChange={changed => {
          if (changed) dirty.current.add(role);
          else dirty.current.delete(role);
        }} />
      )}
    </dialog>
  );
}
