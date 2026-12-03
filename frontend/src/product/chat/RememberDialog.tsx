import { useEffect, useState } from "react";
import { api } from "../api/client";
import { useAppData } from "../AppData";
import { errorText } from "../format";
import { Dialog } from "../ui/Dialog";

/** Keep something in memory: nothing is saved until the wording has been seen, edited if wanted, and confirmed. */
export function RememberDialog({ text, onClose }: { text: string | null; onClose: () => void }) {
  const { notify } = useAppData();
  const [value, setValue] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => { setValue((text ?? "").slice(0, 400)); setError(""); setBusy(false); }, [text]);
  const save = async () => {
    setBusy(true);
    try {
      await api.addMemory(value, "chat");
      notify("Saved to memory.");
      onClose();
    } catch (failure) { setError(errorText(failure)); setBusy(false); }
  };
  return (
    <Dialog open={text !== null} title="Remember this" onClose={onClose}
      actions={<>
        <button type="button" className="button button--ghost" onClick={onClose}>Cancel</button>
        <button type="button" className="button button--primary" disabled={!value.trim() || busy} onClick={() => void save()}>Remember</button>
      </>}>
      <label className="visually-hidden" htmlFor="remember-text">What to remember</label>
      <textarea id="remember-text" className="remember__text" rows={3} maxLength={400} value={value} onChange={(event) => { setValue(event.target.value); setError(""); }} />
      <p className="remember__note">Given to answers that don't use documents. Edit or delete it in Settings.</p>
      {error ? <p className="remember__error" role="alert">{error}</p> : null}
    </Dialog>
  );
}
