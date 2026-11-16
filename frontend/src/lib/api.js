// Thin client for the FastAPI backend (same origin on Vercel, proxied by Vite locally).
// Response shapes are documented in the backend at /api/docs (OpenAPI).

export class ApiError extends Error {
  status;
  constructor(status, message) {
    super(message);
    this.status = status;
  }
}

const KEY_STORAGE = "autofix.apiKey";

export function getApiKey() {
  try {
    return localStorage.getItem(KEY_STORAGE) || "";
  } catch {
    return "";
  }
}

export function setApiKey(key) {
  try {
    if (key) localStorage.setItem(KEY_STORAGE, key);
    else localStorage.removeItem(KEY_STORAGE);
  } catch {
    /* storage unavailable */
  }
  window.dispatchEvent(new Event("autofix:auth"));
}

async function request(method, path, body) {
  const headers = {};
  const key = getApiKey();
  if (key) headers["X-API-Key"] = key;
  if (body !== undefined) headers["Content-Type"] = "application/json";
  const res = await fetch(path, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) });
  if (res.status === 401) {
    window.dispatchEvent(new Event("autofix:unauthorized"));
  }
  if (!res.ok) {
    let msg = `${res.status} ${res.statusText}`;
    try {
      const data = await res.json();
      if (typeof data.detail === "string") msg = data.detail;
      else if (Array.isArray(data.detail)) msg = data.detail.map((d) => d.msg).join("; ");
    } catch {
      /* not json */
    }
    throw new ApiError(res.status, msg);
  }
  if (res.status === 204) return undefined;
  const type = res.headers.get("content-type") || "";
  return type.includes("json") ? res.json() : res.text();
}

export const api = {
  health: () => request("GET", "/api/health"),
  stats: () => request("GET", "/api/incidents/stats"),
  list: (params = {}) => {
    const qs = new URLSearchParams();
    if (params.status) qs.set("status", params.status);
    if (params.q) qs.set("q", params.q);
    return request("GET", `/api/incidents?${qs}`);
  },
  activity: (kind) => request("GET", `/api/incidents/activity${kind ? `?kind=${kind}` : ""}`),
  get: (id) => request("GET", `/api/incidents/${id}`),
  events: (id, after = 0) => request("GET", `/api/incidents/${id}/events?after=${after}`),
  create: (body) => request("POST", "/api/incidents", body),
  run: (id) => request("POST", `/api/incidents/${id}/run`),
  approve: (id, body) => request("POST", `/api/incidents/${id}/approval`, body),
  retry: (id) => request("POST", `/api/incidents/${id}/retry`),
  remove: (id) => request("DELETE", `/api/incidents/${id}`),
  patchText: (id) => request("GET", `/api/incidents/${id}/patch`),
  config: () => request("GET", "/api/system/config"),
  llm: () => request("GET", "/api/system/llm"),
  ping: (tier) => request("POST", `/api/system/llm/ping?tier=${tier}`),
  evals: () => request("GET", "/api/evals/latest"),
};

/** URL for plain links/downloads (cannot send headers), carrying the key as a query param. */
export function authUrl(path) {
  const key = getApiKey();
  return key ? `${path}${path.includes("?") ? "&" : "?"}api_key=${encodeURIComponent(key)}` : path;
}
