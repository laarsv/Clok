import { useEffect, useRef, useState } from "react";
import { ApiError, errorText } from "../api";
import { CODE_LENGTH } from "../lib/loginCode";
import CodeInput, { type CodePhase } from "./CodeInput";
import { IconCheck } from "./ui/Icons";

// So lange laufen die Animationen (index.css). Die Welle läuft mindestens kurz,
// ein schneller Server ließe sie sonst nur aufblitzen.
const CHECK_MS = 400;
const SHAKE_MS = 450;
const DONE_MS = 900;
const RESEND_SECONDS = 30;
const pause = (ms: number) => new Promise<void>((done) => setTimeout(done, ms));

interface Props<T> {
  email: string;
  redeem: (code: string) => Promise<T>;
  resend: () => Promise<void>;
  /** läuft sofort nach der richtigen Antwort */
  onAccepted: () => void;
  /** läuft nach der Animation */
  onDone: (result: T) => void;
  onBack: () => void;
}

/** Code eingeben, prüfen, neu anfordern. */
export default function CodeEntry<T>({ email, redeem, resend, onAccepted, onDone, onBack }: Props<T>) {
  const [code, setCode] = useState("");
  const [phase, setPhase] = useState<CodePhase>("typing");
  const [error, setError] = useState<string | null>(null);
  const [note, setNote] = useState("");
  const [sending, setSending] = useState(false);
  const [wait, setWait] = useState(RESEND_SECONDS);
  const running = useRef(false); // ein Versuch je Code, auch wenn der Browser zwei Ereignisse schickt

  useEffect(() => {
    if (wait <= 0) return;
    const timer = setTimeout(() => setWait(wait - 1), 1000);
    return () => clearTimeout(timer);
  }, [wait]);

  const check = async (value: string) => {
    if (running.current) return;
    running.current = true;
    setError(null);
    setNote("");
    setPhase("checking");
    const [answer] = await Promise.allSettled([redeem(value), pause(CHECK_MS)]);
    if (answer.status === "fulfilled") {
      onAccepted();
      setPhase("ok");
      await pause(DONE_MS);
      onDone(answer.value);
      return;
    }
    setError(errorText(answer.reason));
    // Nur ein abgelehnter Code wird geleert. Ohne Netz bleibt er stehen, dann
    // gibt es den Knopf zum Wiederholen.
    if (answer.reason instanceof ApiError && answer.reason.status === 400) {
      setPhase("wrong");
      await pause(SHAKE_MS);
      setCode("");
    }
    setPhase("typing");
    running.current = false;
  };

  const sendAgain = async () => {
    setSending(true);
    setError(null);
    setNote("");
    try {
      await resend();
      setCode("");
      setWait(RESEND_SECONDS);
      setNote("Neuer Code ist unterwegs. Der vorige gilt hier nicht mehr.");
    } catch (e) {
      setError(errorText(e));
    } finally {
      setSending(false);
    }
  };

  const locked = sending || phase !== "typing";
  return (
    <form
      className="space-y-4"
      noValidate
      onSubmit={(e) => { e.preventDefault(); if (code.length === CODE_LENGTH) check(code); }}
    >
      <p className="break-words text-sm text-ink/70">
        Gesendet an <strong>{email}</strong>. Nichts da? Schau im Spam-Ordner nach. An Adressen
        ohne Zugang schicken wir keine Mail.
      </p>
      <CodeInput value={code} phase={phase} onChange={(next) => {
        setCode(next);
        if (next.length === CODE_LENGTH && next !== code) check(next); // die letzte Ziffer schickt ab
      }} />
      {error && (
        <div role="alert" className="rounded-lg border-l-4 border-red-500 bg-red-50 p-3 text-sm text-red-900">
          {error}
        </div>
      )}
      <p role="status" className="min-h-5 text-sm text-ink/60">
        {phase === "checking" && "Code wird geprüft…"}
        {phase === "ok" && (
          <span className="code-done inline-flex items-center gap-1.5 font-bold text-royal">
            <IconCheck size={16} />Angemeldet
          </span>
        )}
        {phase === "typing" && note}
      </p>
      {!locked && code.length === CODE_LENGTH && (
        <button type="submit" className="btn-primary w-full">Noch einmal versuchen</button>
      )}
      <div className="flex flex-wrap justify-between gap-x-4 gap-y-2 text-sm font-bold text-royal">
        <button type="button" className="disabled:opacity-50" disabled={locked} onClick={onBack}>
          Andere Adresse
        </button>
        <button type="button" className="tabular-nums disabled:opacity-50" disabled={locked || wait > 0} onClick={sendAgain}>
          {wait > 0 ? `Neuer Code (${wait} s)` : "Neuer Code"}
        </button>
      </div>
    </form>
  );
}
