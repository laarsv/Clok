import { api, type PasskeyInfo, type User } from "../api";

// Passkeys (WebAuthn) im Browser. Base64url von Hand statt parse…FromJSON/toJSON, damit es auch in älteren Browsern
// läuft. Geprüft wird alles auf dem Server (backend/app/routers/passkeys.py).

export const passkeysSupported = (): boolean =>
  typeof window !== "undefined" && Boolean(window.PublicKeyCredential) && Boolean(navigator.credentials);

export function toBytes(text: string): Uint8Array<ArrayBuffer> {
  const base64 = text.replace(/-/g, "+").replace(/_/g, "/");
  const binary = atob(base64 + "=".repeat((4 - (base64.length % 4)) % 4));
  return Uint8Array.from(binary, (char) => char.charCodeAt(0));
}

export function toText(buffer: ArrayBuffer): string {
  const binary = String.fromCharCode(...new Uint8Array(buffer));
  return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

/** null: am Gerät abgebrochen, das ist kein Fehler. undefined: kein Browserfehler, dann gilt die Meldung der API. */
export function passkeyErrorText(error: unknown): string | null | undefined {
  const name = (error as { name?: string } | null)?.name;
  if (name === "NotAllowedError" || name === "AbortError") return null;
  if (name === "InvalidStateError") return "Dieses Gerät hat schon einen Passkey für dein Konto.";
  if (name === "SecurityError") return "Passkeys funktionieren nur über die echte Adresse von vrwb_clok.";
  return undefined;
}

function describe(credential: PublicKeyCredential, response: Record<string, unknown>): object {
  return {
    id: credential.id,
    rawId: toText(credential.rawId),
    type: credential.type,
    clientExtensionResults: credential.getClientExtensionResults?.() ?? {},
    response,
  };
}

type CreationJson = Omit<PublicKeyCredentialCreationOptions, "challenge" | "user" | "excludeCredentials"> & {
  challenge: string;
  user: { id: string; name: string; displayName: string };
  excludeCredentials?: { id: string; type: "public-key" }[];
};

export async function addPasskey(): Promise<PasskeyInfo | null> {
  const { challenge_id, options } = (await api.passkeyRegisterOptions()) as { challenge_id: string; options: CreationJson };
  const credential = (await navigator.credentials.create({
    publicKey: {
      ...options,
      challenge: toBytes(options.challenge),
      user: { ...options.user, id: toBytes(options.user.id) },
      excludeCredentials: (options.excludeCredentials ?? []).map((known) => ({ ...known, id: toBytes(known.id) })),
    },
  })) as PublicKeyCredential | null;
  if (!credential) return null;
  const response = credential.response as AuthenticatorAttestationResponse;
  return api.passkeyRegister(
    challenge_id,
    describe(credential, {
      clientDataJSON: toText(response.clientDataJSON),
      attestationObject: toText(response.attestationObject),
    }),
  );
}

type RequestJson = { challenge: string; rpId: string; timeout?: number; userVerification: UserVerificationRequirement };

export async function signInWithPasskey(): Promise<User | null> {
  const { challenge_id, options } = (await api.passkeyLoginOptions()) as { challenge_id: string; options: RequestJson };
  const credential = (await navigator.credentials.get({
    publicKey: {
      challenge: toBytes(options.challenge),
      rpId: options.rpId,
      timeout: options.timeout,
      userVerification: options.userVerification,
    },
  })) as PublicKeyCredential | null;
  if (!credential) return null;
  const response = credential.response as AuthenticatorAssertionResponse;
  return api.passkeyLogin(
    challenge_id,
    describe(credential, {
      clientDataJSON: toText(response.clientDataJSON),
      authenticatorData: toText(response.authenticatorData),
      signature: toText(response.signature),
      userHandle: response.userHandle ? toText(response.userHandle) : undefined,
    }),
  );
}

// ---------------------------------------------------------------- „Nächstes Mal ohne Code anmelden?“

// Nur nach einer Anmeldung per Code, einmal je Konto und Gerät. Danach geht es über das Profil.
const ASK = "clok_passkey_ask";
const ASKED = "clok_passkey_asked:";

export function planPasskeyQuestion(): void {
  try {
    sessionStorage.setItem(ASK, "1");
  } catch {
    // kein Speicher: dann eben keine Frage
  }
}

export function passkeyQuestionDone(userId: number): void {
  try {
    sessionStorage.removeItem(ASK);
    localStorage.setItem(ASKED + userId, "1");
  } catch {
    // egal
  }
}

export async function shouldAskForPasskey(userId: number): Promise<boolean> {
  try {
    if (sessionStorage.getItem(ASK) !== "1" || !passkeysSupported() || localStorage.getItem(ASKED + userId)) return false;
    return (await api.listPasskeys()).length === 0;
  } catch {
    return false;
  }
}
