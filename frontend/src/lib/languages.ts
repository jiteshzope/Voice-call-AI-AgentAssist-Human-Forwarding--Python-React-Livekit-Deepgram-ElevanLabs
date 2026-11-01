/** Mirrors backend SUPPORTED_LANGUAGES (Deepgram nova-3 multilingual set). */
export const LANGUAGES: Record<string, { name: string; flag: string }> = {
  de: { name: "German", flag: "🇩🇪" },
  en: { name: "English", flag: "🇬🇧" },
  es: { name: "Spanish", flag: "🇪🇸" },
  fr: { name: "French", flag: "🇫🇷" },
  it: { name: "Italian", flag: "🇮🇹" },
  hi: { name: "Hindi", flag: "🇮🇳" },
  pt: { name: "Portuguese", flag: "🇵🇹" },
  nl: { name: "Dutch", flag: "🇳🇱" },
  ru: { name: "Russian", flag: "🇷🇺" },
  ja: { name: "Japanese", flag: "🇯🇵" },
};

export const LANGUAGE_CODES = Object.keys(LANGUAGES);

export function languageName(code: string | null | undefined): string {
  if (!code) return "Unknown";
  return LANGUAGES[code]?.name ?? code;
}

/** Which of the receptionist's languages are spoken by the business's customers. */
export function matchingLanguages(receptionist: string[], business: string[]): string[] {
  return receptionist.filter((code) => business.includes(code));
}
