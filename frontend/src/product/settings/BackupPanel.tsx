import { useState } from "react";
import { hosted } from "../engine";

const marker = new TextEncoder().encode("RAGB1");
const limit = 128 * 1024 * 1024;

async function protect(input: ArrayBuffer, password: string, decrypt: boolean) {
  const salt = decrypt ? new Uint8Array(input, 5, 16) : crypto.getRandomValues(new Uint8Array(16));
  const iv = decrypt ? new Uint8Array(input, 21, 12) : crypto.getRandomValues(new Uint8Array(12));
  const secret = await crypto.subtle.importKey("raw", new TextEncoder().encode(password), "PBKDF2", false, ["deriveKey"]);
  const key = await crypto.subtle.deriveKey({name: "PBKDF2", salt, iterations: 600000, hash: "SHA-256"},
    secret, {name: "AES-GCM", length: 256}, false, ["encrypt", "decrypt"]);
  const algorithm = {name: "AES-GCM", iv, additionalData: marker};
  if (decrypt) return crypto.subtle.decrypt(algorithm, key, input.slice(33));
  const ciphertext = await crypto.subtle.encrypt(algorithm, key, input);
  return new Blob([marker, salt, iv, ciphertext]).arrayBuffer();
}

async function request(action: string, body?: ArrayBuffer | string, digest?: string) {
  const result = await fetch("/api/backup/" + action, {
    method: "POST", redirect: "error", cache: "no-store",
    headers: { "X-RAG-PDF": "1", ...(digest ? {"X-Backup-Digest": digest} : {}) },
    body: body ?? null,
  });
  if (!result.ok) throw new Error(result.status === 413 ? "Large backup. Use the offline backup tool." :
    "Could not process backup. Check the format, app version and available disk space.");
  return result;
}

type Preview = { rows: { documents: number; conversations: number; notes: number }; sha256: string; data: ArrayBuffer };

export function BackupPanel() {
  const [open, setOpen] = useState(false);
  const [password, setPassword] = useState("");
  const [originals, setOriginals] = useState(true);
  const [preview, setPreview] = useState<Preview>();
  const [profiles, setProfiles] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  if (hosted) return null;

  async function run(job: () => Promise<void>) {
    setBusy(true);
    setMessage("");
    try { await job(); }
    catch (e) { setMessage(e instanceof Error ? e.message : "Backup operation failed."); }
    finally { setBusy(false); setPassword(""); }
  }
  async function refresh() { setProfiles(await (await request("profiles")).json()); }
  async function save() {
    if (password && password.length < 12) throw new Error("Choose a password of at least 12 characters.");
    const bytes = await (await request(originals ? "originals" : "export")).arrayBuffer();
    const blob = new Blob([password ? await protect(bytes, password, false) : bytes], {type: "application/octet-stream"});
    const link = document.createElement("a");
    link.href = URL.createObjectURL(blob);
    link.download = password ? "RAG-PDF.ragb" : "RAG-PDF.zip";
    link.click();
    window.setTimeout(() => URL.revokeObjectURL(link.href), 60000);
    setMessage("Download requested. Preview the saved file before relying on it.");
  }
  async function inspect(file: File) {
    setPreview(undefined);
    if (file.size > limit + 49) throw new Error("Use the offline tool for backups above 128 MiB.");
    let data = await file.arrayBuffer();
    if (marker.every((v, i) => new Uint8Array(data)[i] === v)) {
      if (!password) throw new Error("Enter the backup password, then choose the file again.");
      try { data = await protect(data, password, true); }
      catch { throw new Error("Wrong password or damaged backup."); }
    }
    const result = await (await request("preview", data)).json();
    setPreview({...result, data});
  }
  async function restore() {
    if (!preview) return;
    const result = await (await request("restore", preview.data, preview.sha256)).json();
    setPreview(undefined);
    setMessage("Restored a separate profile at " + result.location + ". Your current profile is unchanged.");
    await refresh();
  }
  return <div className="setting">
    <div className="setting__info">
      <button className="link-button" type="button" aria-expanded={open} disabled={busy} onClick={() => {
        setOpen(!open); setPreview(undefined); setPassword(""); setMessage("");
        if (!open) void run(refresh);
      }}>Backup and restore</button>
      {open && <>
        <p className="setting__note">Chats, notes, study progress and extracted text. No provider credentials or browser drafts. Use your own trusted backups only. Up to 128 MiB.</p>
        <fieldset disabled={busy} className="backup-fields">
          <label><input type="checkbox" checked={originals} onChange={e => setOriginals(e.target.checked)} /> Include original PDFs</label>
          <label>Backup password (optional)<input type="password" autoComplete="new-password" value={password}
            onChange={e => setPassword(e.target.value)} /></label>
          <p className="setting__note">{password ? "Encrypted. Lost passwords cannot be recovered." : "Without a password your backup is unencrypted."}</p>
          <button type="button" className="button" onClick={() => void run(save)}>Save backup</button>
          <label>Preview backup<input type="file" accept=".zip,.ragb" onChange={e => {
            const file = e.currentTarget.files?.[0]; e.currentTarget.value = "";
            if (file) void run(() => inspect(file));
          }} /></label>
          {preview && <>
            <p>{preview.rows.documents} PDFs · {preview.rows.conversations} chats · {preview.rows.notes} notes</p>
            <button type="button" className="button" onClick={() => void run(restore)}>Restore to new profile</button>
          </>}
          {profiles.length > 1 && <><p>Choose the profile to open on the next Windows launch.</p>
            {profiles.map(name => <button type="button" className="button" key={name} onClick={() => void run(async () => {
              await request("select", name); setMessage("Restart RAG-PDF to open " + name + ".");
            })}>{name}</button>)}</>}
        </fieldset>
        <p role="status" className="setting__note">{busy ? "Working…" : message}</p>
      </>}
    </div>
  </div>;
}
