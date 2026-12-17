import { useEffect, useState } from "react";
import { api, errorText, type PasskeyInfo } from "../api";
import { addPasskey, passkeyErrorText, passkeysSupported } from "../lib/passkey";
import Button from "./ui/Button";

// Der Server schickt UTC ohne Zeitzone.
const day = (iso: string) => new Date(`${iso}Z`).toLocaleDateString("de-DE");

/** Passkeys des angemeldeten Kontos: ansehen, hinzufügen, entfernen. */
export default function PasskeyPanel() {
  const [list, setList] = useState<PasskeyInfo[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = () => api.listPasskeys().then(setList);
  useEffect(() => { load().catch((e) => setError(errorText(e))); }, []);

  const run = async (action: () => Promise<unknown>) => {
    setBusy(true);
    setError(null);
    try {
      await action();
      await load();
    } catch (e) {
      const text = passkeyErrorText(e);
      if (text !== null) setError(text ?? errorText(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div>
      <p className="text-xs text-ink/60">
        Anmelden mit Fingerabdruck, Gesicht oder Geräte-PIN. Der Code per Mail geht immer.
      </p>
      {list.length > 0 && (
        <ul className="mt-3 divide-y divide-ink/10">
          {list.map((p) => (
            <li key={p.id} className="flex items-center justify-between gap-3 py-2 text-sm">
              <span className="min-w-0">
                <span className="block font-bold">{p.name}</span>
                <span className="block text-xs text-ink/60">
                  seit {day(p.created_at)}
                  {p.last_used_at && `, zuletzt benutzt am ${day(p.last_used_at)}`}
                </span>
              </span>
              <Button variant="outline" size="sm" disabled={busy} onClick={() => {
                if (confirm(`${p.name} entfernen?`)) run(() => api.deletePasskey(p.id));
              }}>
                Entfernen
              </Button>
            </li>
          ))}
        </ul>
      )}
      {error && <div role="alert" className="mt-3 rounded-lg border-l-4 border-red-500 bg-red-50 p-3 text-sm text-red-900">{error}</div>}
      {passkeysSupported() ? (
        <Button className="mt-4" onClick={() => run(addPasskey)} disabled={busy}>Passkey hinzufügen</Button>
      ) : (
        <p className="mt-3 text-sm text-ink/60">Dieser Browser kann keine Passkeys.</p>
      )}
    </div>
  );
}
