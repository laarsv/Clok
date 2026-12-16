import { useState } from "react";
import { Navigate, useNavigate } from "react-router-dom";
import { api, errorText, googleLoginUrl, type User } from "../api";
import { homeForRole, useCurrentUser } from "../auth/CurrentUser";
import CodeEntry from "../components/CodeEntry";
import Wordmark from "../components/Wordmark";
import { forgetCode, pendingCode, rememberCode } from "../lib/loginCode";
import { passkeyErrorText, passkeysSupported, planPasskeyQuestion, signInWithPasskey } from "../lib/passkey";

export default function Login() {
  const { user, setUser } = useCurrentUser();
  const navigate = useNavigate();
  const [pending, setPending] = useState(pendingCode);
  const [email, setEmail] = useState(pending?.email ?? "");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  if (user) return <Navigate to={homeForRole(user.role)} replace />;

  const signedIn = (me: User) => {
    setUser(me);
    navigate(homeForRole(me.role), { replace: true });
  };

  const send = async (address: string) => {
    const { id, expires_in } = await api.requestCode(address);
    rememberCode({ email: address, id }, expires_in);
    setPending({ email: address, id });
  };

  const run = async (action: () => Promise<void>) => {
    setBusy(true);
    setError(null);
    try {
      await action();
    } catch (e) {
      const text = passkeyErrorText(e);
      if (text !== null) setError(text ?? errorText(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="flex min-h-screen flex-col items-center justify-center px-4 py-10">
      <div className="card w-full max-w-sm p-6 sm:p-8">
        <div className="mb-6 text-center">
          <Wordmark className="text-4xl" />
          <p className="mt-2 text-sm text-ink/60">Arbeitszeiterfassung</p>
        </div>

        {pending ? (
          <CodeEntry
            email={pending.email}
            redeem={(code) => api.redeemCode(pending.id, code)}
            resend={() => send(pending.email)}
            onAccepted={() => { forgetCode(); planPasskeyQuestion(); }}
            onDone={signedIn}
            onBack={() => { forgetCode(); setPending(null); }}
          />
        ) : (
          <div className="space-y-4">
            <form className="space-y-4" onSubmit={(e) => { e.preventDefault(); run(() => send(email.trim())); }}>
              <label className="block">
                <span className="field-label">E-Mail</span>
                <input
                  className="input"
                  type="email"
                  required
                  autoFocus
                  autoComplete="email"
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                />
              </label>
              {error && (
                <div role="alert" className="rounded-lg border-l-4 border-red-500 bg-red-50 p-3 text-sm text-red-900">
                  {error}
                </div>
              )}
              <button type="submit" disabled={busy} className="btn-primary w-full">
                {busy ? "Einen Moment…" : "Code senden"}
              </button>
            </form>

            <div className="flex items-center gap-3 py-1 text-xs text-ink/40">
              <span className="h-px flex-1 bg-ink/10" /> oder <span className="h-px flex-1 bg-ink/10" />
            </div>

            {passkeysSupported() && (
              <button type="button" disabled={busy} className="btn-outline w-full" onClick={() => run(async () => {
                const me = await signInWithPasskey();
                if (me) signedIn(me);
              })}>
                Mit Passkey anmelden
              </button>
            )}
            <a href={googleLoginUrl} className="btn-outline flex w-full items-center justify-center gap-2">
              <svg width="18" height="18" viewBox="0 0 18 18" aria-hidden="true">
                <path fill="#4285F4" d="M17.64 9.2c0-.64-.06-1.25-.16-1.84H9v3.48h4.84a4.14 4.14 0 0 1-1.8 2.72v2.26h2.92c1.7-1.57 2.68-3.88 2.68-6.62z"/>
                <path fill="#34A853" d="M9 18c2.43 0 4.47-.8 5.96-2.18l-2.92-2.26c-.8.54-1.84.86-3.04.86-2.34 0-4.32-1.58-5.02-3.7H.96v2.34A9 9 0 0 0 9 18z"/>
                <path fill="#FBBC05" d="M3.98 10.72a5.4 5.4 0 0 1 0-3.44V4.94H.96a9 9 0 0 0 0 8.12l3.02-2.34z"/>
                <path fill="#EA4335" d="M9 3.58c1.32 0 2.5.46 3.44 1.35l2.58-2.58C13.47.9 11.43 0 9 0A9 9 0 0 0 .96 4.94l3.02 2.34C4.68 5.16 6.66 3.58 9 3.58z"/>
              </svg>
              Mit Google anmelden
            </a>

            <p className="text-sm text-ink/60">
              Statt Benutzername und Passwort nimmst du jetzt die E-Mail-Adresse deines Kontos.
              Deine Zeiten sind noch da.
            </p>
          </div>
        )}
      </div>

      <p className="mt-6 text-center text-xs text-ink/50">
        ein Werkzeug von{" "}
        <a
          href="https://vrwb.de"
          target="_blank"
          rel="noreferrer"
          className="font-black tracking-wordmark text-ink/70 hover:text-ink"
        >
          vrwb<span className="text-royal wordmark-cursor-blink">_</span>
        </a>
      </p>
    </div>
  );
}
