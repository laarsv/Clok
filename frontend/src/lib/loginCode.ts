// Offene Anmeldung per Code: Adresse und Kennung bis zum Ablauf merken. Wer am Handy in die Mail-App wechselt, verliert
// dabei oft die Seite (installierte App), beim Zurückkommen ist das Code-Feld so wieder da. Der Code wird nie gespeichert.
const KEY = "clok_login_code";

export const CODE_LENGTH = 6;

export type PendingCode = { email: string; id: string };

export function rememberCode(pending: PendingCode, expiresIn: number): void {
  try {
    localStorage.setItem(KEY, JSON.stringify({ ...pending, until: Date.now() + expiresIn * 1000 }));
  } catch {
    // kein Speicher: die Anmeldung läuft trotzdem, nur ohne Wiederfinden
  }
}

export function forgetCode(): void {
  try {
    localStorage.removeItem(KEY);
  } catch {
    // egal
  }
}

export function pendingCode(): PendingCode | null {
  try {
    const stored = JSON.parse(localStorage.getItem(KEY) ?? "null") as (PendingCode & { until: number }) | null;
    if (stored?.email && stored.id && stored.until > Date.now()) return { email: stored.email, id: stored.id };
  } catch {
    // unlesbar: wie nicht vorhanden
  }
  forgetCode();
  return null;
}

/** Nur die Ziffern: aus der Mail kopiert kommen Leerzeichen mit. */
export function codeDigits(text: string): string {
  return text.replace(/\D/g, "").slice(0, CODE_LENGTH);
}
