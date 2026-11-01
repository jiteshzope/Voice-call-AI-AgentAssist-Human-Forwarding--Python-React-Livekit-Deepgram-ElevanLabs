import { LANGUAGE_CODES, LANGUAGES } from "../lib/languages";

interface Props {
  value: string[];
  onChange: (value: string[]) => void;
  label?: string;
}

/** Toggleable language chips (multi-select). */
export function LanguageChips({ value, onChange, label = "Languages" }: Props) {
  function toggle(code: string) {
    onChange(value.includes(code) ? value.filter((c) => c !== code) : [...value, code]);
  }
  return (
    <fieldset>
      <legend className="label">{label}</legend>
      <div className="flex flex-wrap gap-2">
        {LANGUAGE_CODES.map((code) => {
          const selected = value.includes(code);
          return (
            <button
              key={code}
              type="button"
              role="checkbox"
              aria-checked={selected}
              onClick={() => toggle(code)}
              className={`rounded-full border px-3 py-1 text-sm transition ${
                selected
                  ? "border-indigo-600 bg-indigo-600 text-white"
                  : "border-slate-300 bg-white text-slate-700 hover:border-indigo-400"
              }`}
            >
              <span aria-hidden="true">{LANGUAGES[code].flag}</span> {LANGUAGES[code].name}
            </button>
          );
        })}
      </div>
    </fieldset>
  );
}

export function LanguageBadges({ codes, highlight = [] }: { codes: string[]; highlight?: string[] }) {
  return (
    <span className="flex flex-wrap gap-1">
      {codes.map((code) => {
        const match = highlight.includes(code);
        return (
          <span
            key={code}
            className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-xs ${
              match ? "bg-emerald-100 text-emerald-800" : "bg-slate-100 text-slate-700"
            }`}
            title={match ? "Matches the business's customer languages" : undefined}
          >
            <span aria-hidden="true">{LANGUAGES[code]?.flag}</span>
            {LANGUAGES[code]?.name ?? code}
            {match && <span aria-label="matches">✓</span>}
          </span>
        );
      })}
    </span>
  );
}
