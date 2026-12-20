import { useCallback, useEffect, useState } from "react";
import { errorText } from "../api";
import { useCurrentUser } from "../auth/CurrentUser";
import { addPasskey, passkeyErrorText, passkeyQuestionDone, shouldAskForPasskey } from "../lib/passkey";
import Button from "./ui/Button";
import Modal from "./ui/Modal";

/** Nach einer Anmeldung per Code: einmal je Konto und Gerät einen Passkey anbieten. */
export default function PasskeyQuestion() {
  const { user } = useCurrentUser();
  const userId = user?.id ?? null;
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setOpen(false);
    if (userId === null) return;
    let current = true;
    shouldAskForPasskey(userId).then((ask) => { if (current && ask) setOpen(true); });
    return () => { current = false; };
  }, [userId]);

  const close = useCallback(() => {
    if (userId !== null) passkeyQuestionDone(userId);
    setOpen(false);
  }, [userId]);

  const setUp = async () => {
    setBusy(true);
    setError(null);
    try {
      if (await addPasskey()) close();
    } catch (e) {
      const text = passkeyErrorText(e); // null = am Gerät abgebrochen: Fenster bleibt offen
      if (text !== null) setError(text ?? errorText(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal open={open} onClose={close} labelledBy="passkey-question" className="sm:max-w-sm">
      <div className="space-y-4">
        <h2 id="passkey-question" className="text-lg font-black">Nächstes Mal ohne Code anmelden?</h2>
        <p className="text-sm text-ink/70">
          Richte einen Passkey ein, dann reichen Fingerabdruck, Gesicht oder die PIN deines Geräts.
        </p>
        {error && (
          <div role="alert" className="rounded-lg border-l-4 border-red-500 bg-red-50 p-3 text-sm text-red-900">{error}</div>
        )}
        <div className="flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
          <Button variant="ghost" onClick={close}>Später</Button>
          <Button onClick={setUp} disabled={busy}>{busy ? "Wartet auf dein Gerät…" : "Passkey einrichten"}</Button>
        </div>
      </div>
    </Modal>
  );
}
