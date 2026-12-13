// Vendor jobs, customer RFQs and the assistant. Kept apart from api.js so
// these screens can change without touching the shared client.
import { authFetch } from '@/lib/api';

const API_BASE = '/api/v1';

async function call(path, { method = 'GET', json } = {}) {
  const options = { method, cache: 'no-store' };
  if (json !== undefined) {
    options.headers = { 'Content-Type': 'application/json' };
    options.body = JSON.stringify(json);
  }
  const res = await authFetch(`${API_BASE}${path}`, options);
  if (!res.ok) {
    let detail = `Request failed (${res.status})`;
    try {
      const body = await res.json();
      if (typeof body.detail === 'string') detail = body.detail;
    } catch {
      // keep the generic message
    }
    const err = new Error(detail);
    err.status = res.status;
    throw err;
  }
  return res.json();
}

export const fetchVendorJobs = (includeShipped = false) => call(`/vendors?include_shipped=${includeShipped}`);
export const syncVendorBoard = () => call('/vendors/sync', { method: 'POST' });
export const addVendorJob = (data) => call('/vendors', { method: 'POST', json: data });
export const updateVendorJob = (id, data) => call(`/vendors/${id}`, { method: 'PATCH', json: data });

export const fetchRfqs = (openOnly = true, mine = false) => call(`/rfqs?open_only=${openOnly}&mine=${mine}`);
export const addRfq = (data) => call('/rfqs', { method: 'POST', json: data });
export const updateRfq = (id, data) => call(`/rfqs/${encodeURIComponent(id)}`, { method: 'PATCH', json: data });

export const decideAssistantAction = async (id, confirm) => {
  let version;
  try {
    const list = await call('/assistant/actions');
    version = (list.actions || []).find((a) => a.id === id)?.version;
  } catch {
    version = undefined;
  }
  return call(`/assistant/actions/${encodeURIComponent(id)}`, { method: 'POST', json: { confirm, ...(version ? { version } : {}) } });
};
