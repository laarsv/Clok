import { useState, type CSSProperties } from "react";
import { CODE_LENGTH, codeDigits } from "../lib/loginCode";

export type CodePhase = "typing" | "checking" | "ok" | "wrong";

const SLOTS = Array.from({ length: CODE_LENGTH }, (_, i) => i);

const BOX: Record<CodePhase, string> = {
  typing: "border-ink/20 bg-paper text-ink",
  checking: "border-royal/40 bg-royal/5 text-royal code-wave",
  ok: "border-royal bg-royal text-paper code-ok",
  wrong: "border-red-500 bg-red-50 text-red-900",
};

interface Props {
  value: string;
  phase: CodePhase;
  onChange: (code: string) => void;
}

/** Sechs Felder für den Anmelde-Code. Darüber liegt EIN echtes, durchsichtiges
 *  Eingabefeld: nur so funktionieren Einfügen, der Code-Vorschlag der
 *  Handytastatur und Vorlesehilfen. Animationen stehen in index.css. */
export default function CodeInput({ value, phase, onChange }: Props) {
  const [focused, setFocused] = useState(false);
  const typing = phase === "typing";

  return (
    <div className={`relative ${phase === "wrong" ? "code-shake" : ""}`}>
      <div aria-hidden="true" className="flex gap-1.5 sm:gap-2">
        {SLOTS.map((slot) => {
          const digit = value[slot];
          const active = typing && focused && slot === value.length;
          return (
            <span
              key={slot}
              style={{ "--slot": slot } as CSSProperties}
              className={`flex h-14 min-w-0 flex-1 items-center justify-center rounded-xl border font-mono text-2xl
                transition duration-150 motion-reduce:transform-none motion-reduce:transition-none
                ${slot === CODE_LENGTH / 2 ? "ml-1.5 sm:ml-2" : ""} ${BOX[phase]}
                ${active ? "scale-105 !border-royal ring-2 ring-royal/70" : ""}
                ${typing && digit ? "!border-royal/50" : ""}`}
            >
              {digit && <span className="code-digit">{digit}</span>}
              {active && <span className="code-caret h-6 w-0.5 rounded-full bg-royal" />}
            </span>
          );
        })}
      </div>
      {/* Kein maxLength: ein eingefügtes „123 456“ würde sonst abgeschnitten.
          Beim Prüfen nicht sperren, sonst klappt am Handy die Tastatur zu. */}
      <input
        required
        autoFocus
        inputMode="numeric"
        autoComplete="one-time-code"
        aria-label="Code aus der Mail"
        className="code-input absolute inset-0 h-full w-full cursor-text text-base"
        value={value}
        onChange={(e) => { if (typing) onChange(codeDigits(e.target.value)); }}
        onFocus={() => setFocused(true)}
        onBlur={() => setFocused(false)}
        // Die Schreibmarke ist unsichtbar, also steht sie immer am Ende.
        onSelect={(e) => {
          const { selectionStart, selectionEnd, value: text } = e.currentTarget;
          if (selectionStart === selectionEnd && selectionEnd !== text.length) {
            e.currentTarget.setSelectionRange(text.length, text.length);
          }
        }}
      />
    </div>
  );
}
