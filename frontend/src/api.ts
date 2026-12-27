export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

async function req<T>(method: string, url: string, body?: unknown, isForm = false): Promise<T> {
  const headers: Record<string, string> = { "x-requested-with": "bt" };
  let payload: BodyInit | undefined;
  if (body !== undefined) {
    if (isForm) payload = body as FormData;
    else {
      headers["content-type"] = "application/json";
      payload = JSON.stringify(body);
    }
  }
  const r = await fetch(url, { method, headers, body: payload, credentials: "same-origin" });
  if (r.status === 401 && !url.startsWith("/api/auth")) {
    window.dispatchEvent(new Event("bt:logged-out"));
  }
  const text = await r.text();
  let data: any = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = text;
  }
  if (!r.ok) {
    const msg = typeof data?.detail === "string" ? data.detail : Array.isArray(data?.detail)
      ? data.detail.map((d: any) => d.msg).join("; ") : `Request failed (${r.status})`;
    throw new ApiError(r.status, msg);
  }
  return data as T;
}

export const api = {
  get: <T = any>(u: string) => req<T>("GET", u),
  post: <T = any>(u: string, b?: unknown) => req<T>("POST", u, b ?? {}),
  put: <T = any>(u: string, b?: unknown) => req<T>("PUT", u, b ?? {}),
  del: <T = any>(u: string) => req<T>("DELETE", u),
  form: <T = any>(u: string, f: FormData) => req<T>("POST", u, f, true),
};

export const inr = (v: number | null | undefined, digits = 0) =>
  v === null || v === undefined || Number.isNaN(v)
    ? "–"
    : (v < 0 ? "-₹" : "₹") + Math.abs(v).toLocaleString("en-IN", { maximumFractionDigits: digits, minimumFractionDigits: digits });

export const num = (v: number | null | undefined, digits = 2) =>
  v === null || v === undefined || Number.isNaN(v) ? "–" : v.toLocaleString("en-IN", { maximumFractionDigits: digits });

export const when = (ts?: number | null) => (ts ? new Date(ts * 1000).toLocaleString("en-IN", { hour12: false }) : "–");

export const isoDay = (d: Date) => d.toISOString().slice(0, 10);
