import { API_BASE_URL } from "./config";

export class ApiError extends Error {
  readonly status: number;
  readonly detail: unknown;

  constructor(status: number, detail: unknown) {
    super(ApiError.messageFrom(detail, status));
    this.status = status;
    this.detail = detail;
  }

  /** FastAPI returns `detail` either as a string or as a list of validation errors. */
  static messageFrom(detail: unknown, status: number): string {
    if (typeof detail === "string") return detail;
    if (Array.isArray(detail) && detail.length > 0) {
      return detail
        .map((d: { loc?: unknown[]; msg?: string }) => {
          const field = Array.isArray(d.loc) ? d.loc.filter((p) => p !== "body").join(".") : "";
          return field ? `${field}: ${d.msg}` : d.msg;
        })
        .join("; ");
    }
    return `Request failed (${status})`;
  }

  /** Field-level messages keyed by the last element of `loc`, for forms. */
  fieldErrors(): Record<string, string> {
    const out: Record<string, string> = {};
    if (Array.isArray(this.detail)) {
      for (const d of this.detail as Array<{ loc?: unknown[]; msg?: string }>) {
        const key = Array.isArray(d.loc) ? String(d.loc[d.loc.length - 1]) : "";
        if (key && d.msg) out[key] = d.msg.replace(/^Value error, /, "");
      }
    }
    return out;
  }
}

type TokenGetter = () => string | null;
let tokenGetter: TokenGetter = () => null;
let onUnauthorized: () => void = () => {};

export function configureApi(getToken: TokenGetter, unauthorized: () => void) {
  tokenGetter = getToken;
  onUnauthorized = unauthorized;
}

interface RequestOptions {
  method?: string;
  body?: unknown;
  headers?: Record<string, string>;
  /** Skip the bearer token (e.g. login) */
  anonymous?: boolean;
  signal?: AbortSignal;
}

export async function apiFetch<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const headers: Record<string, string> = { Accept: "application/json", ...options.headers };
  let body: BodyInit | undefined;
  if (options.body instanceof FormData) {
    body = options.body;
  } else if (options.body !== undefined) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(options.body);
  }
  const token = options.anonymous ? null : tokenGetter();
  if (token) headers.Authorization = `Bearer ${token}`;

  const response = await fetch(`${API_BASE_URL}${path}`, {
    method: options.method ?? (body ? "POST" : "GET"),
    headers,
    body,
    signal: options.signal,
  });

  if (response.status === 204) return undefined as T;
  const data = response.headers.get("content-type")?.includes("application/json")
    ? await response.json()
    : await response.text();
  if (!response.ok) {
    if (response.status === 401 && token) onUnauthorized();
    throw new ApiError(response.status, typeof data === "object" && data !== null ? data.detail : data);
  }
  return data as T;
}
