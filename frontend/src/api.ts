import type { Dashboard, DecisionDetail, Delivery, PurchaseOrder } from "./types";

const BASE = (import.meta.env.VITE_API_BASE as string | undefined)?.replace(/\/$/, "") ?? "";
const KEY_STORE = "ops.apiKey";

export class ApiError extends Error {
  constructor(public status: number, message: string, public details: string[] = []) {
    super(message);
  }
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  const key = localStorage.getItem(KEY_STORE);
  if (key) headers.set("X-API-Key", key);
  if (init.body && !(init.body instanceof FormData)) headers.set("Content-Type", "application/json");
  const res = await fetch(`${BASE}/api${path}`, { ...init, headers });
  if (!res.ok) {
    let message = `${res.status} ${res.statusText}`;
    let details: string[] = [];
    try {
      const body = await res.json();
      if (typeof body.detail === "string") message = body.detail;
      else if (body.detail?.message) {
        message = body.detail.message;
        details = body.detail.errors ?? [];
      } else if (Array.isArray(body.detail)) message = body.detail.map((d: { msg: string }) => d.msg).join("; ");
    } catch {
      /* keep the status text */
    }
    throw new ApiError(res.status, message, details);
  }
  return res.json() as Promise<T>;
}

export const api = {
  health: () => request<{ status: string; version: string; webhook_configured: boolean; auth_required: boolean }>("/health"),
  dashboard: () => request<Dashboard>("/dashboard?limit=50"),
  decision: (id: string) => request<DecisionDetail>(`/decisions/${id}`),
  deliveries: () => request<{ items: Delivery[] }>("/deliveries?limit=30"),
  orders: () => request<{ items: PurchaseOrder[] }>("/orders"),
  closeOrder: (id: string, reviewer: string, note: string) =>
    request<PurchaseOrder>(`/orders/${id}/close`, { method: "POST", body: JSON.stringify({ reviewer, note }) }),
  seed: () => request<{ skus: number }>("/demo/seed", { method: "POST" }),
  importCsv: (file: File, autonomous: boolean) => {
    const form = new FormData();
    form.append("file", file);
    return request<{ skus: number }>(`/catalog/import?autonomous_mode=${autonomous}`, { method: "POST", body: form });
  },
  review: (id: string, verdict: "approve" | "reject", reviewer: string, note: string) =>
    request<{ status: string; error?: string | null }>(`/approvals/${id}/${verdict}`, {
      method: "POST",
      body: JSON.stringify({ reviewer, note }),
    }),
  templateUrl: `${BASE}/api/catalog/template.csv`,
  setKey: (key: string) => (key ? localStorage.setItem(KEY_STORE, key) : localStorage.removeItem(KEY_STORE)),
};
