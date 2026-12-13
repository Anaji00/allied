const API_BASE = '/api/v1';

// ---------------------------------------------------------------------------
// Authentication plumbing
//
// The backend enforces JWT bearer auth with role-based access on every
// endpoint. AuthContext owns the token lifecycle and registers it here, so
// callers throughout the app keep using the plain helpers below without
// threading a token through every call.
// ---------------------------------------------------------------------------

let _accessToken = null;
let _onUnauthorized = null;

/** Called by AuthContext whenever the access token changes (or is cleared). */
export function setAuthToken(token) {
  _accessToken = token || null;
}

/** Registers a callback invoked when the API rejects our token (401/403). */
export function setUnauthorizedHandler(handler) {
  _onUnauthorized = handler;
}

/**
 * fetch() with the bearer token attached.
 *
 * On a 401 the registered handler gets a chance to refresh the token; if it
 * returns a new one, the request is retried once. This keeps an expired
 * access token from surfacing as a spurious error during a working session.
 */
export async function authFetch(url, options = {}) {
  const send = (token) => {
    const headers = new Headers(options.headers || {});
    // The sign-in token goes only to Allied's own API, never to another address.
    let own = false;
    try {
      const u = new URL(String(url), window.location.href);
      own = u.origin === window.location.origin && u.pathname.startsWith('/api/');
    } catch {
      own = false;
    }
    if (token && own) headers.set('Authorization', `Bearer ${token}`);
    return fetch(url, { ...options, headers });
  };

  const sent = _accessToken;
  let res = await send(sent);

  if (res.status === 401 && _onUnauthorized) {
    const body = await res
      .clone()
      .json()
      .catch(() => null);
    const refreshed = await _onUnauthorized({
      url: String(url),
      sentToken: sent,
      detail: typeof body?.detail === 'string' ? body.detail : '',
      code: res.headers.get('X-Auth-Code') || '',
    });
    if (refreshed) {
      _accessToken = refreshed;
      res = await send(refreshed);
    }
  }
  // A new or reset account must choose its own password first: tell the shell, which shows that screen instead of a wall of errors.
  if (res.status === 403 && res.headers.get('X-Auth-Code') === 'must_change_password' && typeof window !== 'undefined') {
    window.dispatchEvent(new Event('allied:must-change-password'));
  }
  // A change that worked tells the screens to re-read, so a new item shows at once and not on the next visit.
  if (res.ok && own_api(url) && !/^(GET|HEAD)$/i.test(String(options.method || 'GET')) && typeof window !== 'undefined') {
    window.dispatchEvent(new Event('allied:changed'));
  }
  return res;
}

function own_api(url) {
  try {
    const u = new URL(String(url), window.location.href);
    return u.origin === window.location.origin && u.pathname.startsWith('/api/') && !u.pathname.startsWith('/api/v1/auth/');
  } catch {
    return false;
  }
}

/**
 * Health & Diagnostics
 */
export async function fetchCSVTemplates() {
  const res = await authFetch(`${API_BASE}/csv/templates`, { cache: 'no-store' });
  if (!res.ok) throw new Error('Failed to fetch CSV templates');
  return res.json();
}

/**
 * Enterprise RAG Knowledge Copilot API
 */
export async function executeSystemAction(actionType, payload) {
  const res = await authFetch(`${API_BASE}/chat/execute-action`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ action_type: actionType, payload }),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || 'Action execution failed');
  }
  return res.json();
}

/**
 * In-Memory Fast Context Cache API
 */
export async function downloadPackingSlip(soNumber) {
  const res = await authFetch(`${API_BASE}/orders/${encodeURIComponent(soNumber)}/packing-slip`, { cache: 'no-store' });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(typeof err.detail === 'string' ? err.detail : `Could not download the packing slip (${res.status})`);
  }
  // The file is named after the customer's PO, not our internal order number; use the name the server chose.
  const named = /filename="?([^";]+)"?/i.exec(res.headers.get('content-disposition') || '')?.[1];
  saveBlob(await res.blob(), named || 'packing_list.pdf');
}

/**
 * Multi-Modal Document Scanner, Upload & OCR Transcription API
 */
export async function uploadDocumentScan(file, docType = 'AUTO') {
  const formData = new FormData();
  formData.append('file', file);
  formData.append('doc_type', docType);

  const res = await authFetch(`${API_BASE}/documents/scan`, {
    method: 'POST',
    body: formData,
  });

  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || 'Document scan and transcription failed');
  }
  return res.json();
}

export async function fetchDocumentSamples() {
  const res = await authFetch(`${API_BASE}/documents/samples`, { cache: 'no-store' });
  if (!res.ok) throw new Error('Failed to fetch sample documents');
  return res.json();
}

export async function batchUploadDocuments(files) {
  const formData = new FormData();
  files.forEach((f) => formData.append('files', f));

  const res = await authFetch(`${API_BASE}/documents/batch-scan`, {
    method: 'POST',
    body: formData,
  });

  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || 'Batch document scanning failed');
  }
  return res.json();
}

/**
 * Autonomous Customer Email Daemon API
 */
export async function fetchInboxFeed(limit = 20) {
  const res = await authFetch(`${API_BASE}/inbox/feed?limit=${limit}`, { cache: 'no-store' });
  if (!res.ok) throw new Error('Failed to fetch inbox feed');
  return res.json();
}

export async function simulateInboundEmail(payload) {
  const res = await authFetch(`${API_BASE}/inbox/simulate`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || 'Failed to simulate inbound email');
  }
  return res.json();
}

/**
 * Vendor Bill 3-Way Reconciliation API
 */
export async function matchVendorInvoice(payload) {
  const res = await authFetch(`${API_BASE}/reconciliation/match`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || 'Failed to reconcile invoice');
  }
  return res.json();
}

export async function fetchReconciliationHistory(limit = 20) {
  const res = await authFetch(`${API_BASE}/reconciliation/history?limit=${limit}`, { cache: 'no-store' });
  if (!res.ok) throw new Error('Failed to fetch reconciliation history');
  return res.json();
}

/**
 * Direct Sage 50 US Export API
 */
export async function fetchSageExportSummary() {
  const res = await authFetch(`${API_BASE}/sage/export/summary`, { cache: 'no-store' });
  if (!res.ok) throw new Error('Failed to fetch Sage 50 export summary');
  return res.json();
}

export async function generateSageBatchBundle() {
  const res = await authFetch(`${API_BASE}/sage/export/batch`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || 'Failed to generate Sage batch bundle');
  }
  return res.json();
}

/**
 * Downloads SO_IMPORT.CSV or PO_IMPORT.CSV with the bearer token attached.
 * kind is 'sales-orders' (params: customer, only_new, mark_exported) or
 * 'purchase-orders' (params: vendor).
 */
/**
 * Downloads a Sage import file. By default it holds only orders not yet sent
 * to Sage and marks them as sent, so a daily download never repeats an order.
 * Returns the sales order numbers it marked (empty if none were new).
 */
export async function downloadSageCsv(kind, params = {}) {
  const allowed = kind === 'sales-orders' ? ['customer', 'only_new', 'mark_exported'] : ['vendor', 'only_new', 'mark_exported'];
  const merged = { only_new: true, mark_exported: true, ...params };
  const query = new URLSearchParams();
  for (const key of allowed) {
    if (merged[key] !== undefined && merged[key] !== null && merged[key] !== '') query.set(key, String(merged[key]));
  }
  const qs = query.toString();
  const res = await authFetch(`${API_BASE}/sage/export/${kind}${qs ? `?${qs}` : ''}`, { cache: 'no-store' });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(typeof err.detail === 'string' ? err.detail : `Could not download the Sage file (${res.status})`);
  }
  const marked = (res.headers.get('X-Sage-Exported-Orders') || '').split(',').filter(Boolean);
  saveBlob(await res.blob(), kind === 'sales-orders' ? 'SO_IMPORT.CSV' : 'PO_IMPORT.CSV');
  // The exact file taken, when the server says which (X-Batch-Id); without it the orders alone identify what to put back.
  const batch = Number(res.headers.get('X-Batch-Id'));
  return { orders: marked, batchId: Number.isInteger(batch) && batch > 0 ? batch : null };
}

/**
 * Puts orders back into the next Sage file, when a downloaded file never saved. With the file's id the whole exact file goes back.
 * @param {string} kind
 * @param {string[]} salesOrderNumbers
 * @param {number | null | undefined} [batchId]
 */
export async function unmarkSageExport(kind, salesOrderNumbers, batchId) {
  const res = await authFetch(`${API_BASE}/sage/export/unmark`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(batchId ? { batch_id: batchId } : { kind, sales_order_numbers: salesOrderNumbers }),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(typeof err.detail === 'string' ? err.detail : `Could not undo the export (${res.status})`);
  }
  return res.json();
}

/**
 * Operations Exceptions & Discrepancies Queue API
 */
export async function loginUser(email, password) {
  const res = await authFetch(`${API_BASE}/auth/login`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ email, password }),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    // A plain sentence from the server (for example "Too many wrong passwords. Try again in 4 minutes"); anything else is a general message.
    throw new Error(typeof err.detail === 'string' && err.detail ? err.detail : 'Login failed');
  }
  return res.json();
}

/**
 * Exchanges a refresh token for a fresh access token.
 *
 * Deliberately uses plain fetch, not authFetch: this is the call that runs
 * *because* the access token was rejected, so retrying it through the 401
 * handler would recurse.
 */
export async function refreshAccessToken(refreshToken) {
  let res;
  try {
    res = await fetch(`${API_BASE}/auth/refresh`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ refresh_token: refreshToken }),
    });
  } catch (e) {
    // No answer at all (server restarting, network): not a rejection, so the caller keeps the session and tries again.
    const err = new Error('The server did not answer.');
    err.transient = true;
    throw err;
  }
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    const err = new Error(body.detail || 'Session expired');
    err.status = res.status;
    // Only 401 and 403 mean the session is really over; a 5xx or a proxy error is the server having a bad moment.
    err.transient = res.status !== 401 && res.status !== 403;
    throw err;
  }
  return res.json();
}

export async function generateLeadOutreach(profile) {
  const res = await authFetch(`${API_BASE}/leads/outreach`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(profile),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(typeof err.detail === 'string' ? err.detail : `Could not write the draft (${res.status})`);
  }
  return res.json();
}

/**
 * Quality & Compliance NCR API
 */
export async function dispatchOrder(soNumber, details = {}) {
  const res = await authFetch(`${API_BASE}/orders/${encodeURIComponent(soNumber)}/dispatch`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(details),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || 'Logistics dispatch failed');
  }
  return res.json();
}

/**
 * Automation Status
 *
 * What the system does on its own, what still needs a person, and the mail it
 * has written. Everything else reports on records; this reports on the
 * automation itself.
 */
export async function pollMailboxNow() {
  const res = await authFetch(`${API_BASE}/automation/mailbox/poll`, { method: 'POST' });
  if (!res.ok) throw new Error('Could not check the mailbox');
  return res.json();
}

/**
 * monday.com link
 *
 * Every webhook the board sent, what it was routed to, and whether it is
 * stuck. Replay re-runs an event once the board item has been fixed.
 */
export async function simulateMondayStatus(pulseId, statusLabel, pulseName) {
  const query = new URLSearchParams({ pulse_id: String(pulseId), status_label: statusLabel });
  if (pulseName) query.set('pulse_name', pulseName);
  const res = await authFetch(`${API_BASE}/webhooks/monday/simulate-trigger?${query}`, { method: 'POST' });
  if (!res.ok) throw new Error('Could not run the test event');
  return res.json();
}

/**
 * AI tools
 *
 * Read, listen, translate, draft and suggest. Nothing here commits: results a
 * person must act on wait in the review queue. A 503 means AI is off or the
 * local model is not running; its detail says what to do, so it is shown as is.
 */
async function aiCall(path, { method = 'GET', json, form } = {}) {
  const options = { method, cache: 'no-store' };
  if (json !== undefined) {
    options.headers = { 'Content-Type': 'application/json' };
    options.body = JSON.stringify(json);
  } else if (form) {
    options.body = form;
  }
  const res = await authFetch(`${API_BASE}/ai${path}`, options);
  if (!res.ok) {
    let detail = `Request failed (${res.status})`;
    try {
      const body = await res.json();
      if (typeof body.detail === 'string') detail = body.detail;
    } catch {
      // keep the generic message
    }
    throw new Error(detail);
  }
  return res.json();
}

export const aiTranslate = (text, source, target) => aiCall('/translate', { method: 'POST', json: { text, source, target } });
export const aiTriageEmail = (sender, subject, body) => aiCall('/email/triage', { method: 'POST', json: { sender, subject, body } });
export const aiDraftEmail = (kind, facts, language, recipient) =>
  aiCall('/email/draft', { method: 'POST', json: { kind, facts, language, recipient } });
export const aiSummarizeCall = (transcript, fromNumber) =>
  aiCall('/calls', { method: 'POST', json: { transcript, from_number: fromNumber } });
export const aiSuggestItem = (rawText) => aiCall('/items/suggest', { method: 'POST', json: { raw_text: rawText } });
export function aiCompareDrawings(masterFile, supplierFile) {
  const form = new FormData();
  form.append('master', masterFile);
  form.append('supplier', supplierFile);
  return aiCall('/drawings/compare', { method: 'POST', form });
}
async function call(path, { method = 'GET', json, form } = {}) {
  const options = { method, cache: 'no-store' };
  if (json !== undefined) {
    options.headers = { 'Content-Type': 'application/json' };
    options.body = JSON.stringify(json);
  } else if (form) {
    options.body = form;
  }
  const res = await authFetch(`${API_BASE}${path}`, options);
  if (!res.ok) {
    let detail = `Request failed (${res.status})`;
    try {
      const body = await res.json();
      if (typeof body.detail === 'string') detail = body.detail;
      else if (body.detail && typeof body.detail.message === 'string') {
        // A form that isn't complete: keep the sentence for each field.
        const err = new Error(body.detail.message);
        err.fields = body.detail.fields;
        throw err;
      }
    } catch (e) {
      if (e && e.fields) throw e;
      // keep the generic message
    }
    throw new Error(detail);
  }
  return res.json();
}

export function submitDesignDocs(milestoneItemId, files, note, answers, templateId) {
  const form = new FormData();
  for (const f of files) form.append('files', f);
  form.append('note', note || '');
  if (answers) form.append('answers', JSON.stringify(answers));
  if (templateId) form.append('template_id', templateId);
  return call(`/projects/milestones/${encodeURIComponent(milestoneItemId)}/submissions`, { method: 'POST', form });
}
export const reviewSubmission = (id, approve, note) =>
  call(`/projects/submissions/${id}/review`, { method: 'POST', json: { approve, note } });
export const submissionFileUrl = (id, index) => `${API_BASE}/projects/submissions/${id}/files/${index}`;
/** Hands a blob to the browser as a file download. */
function saveBlob(blob, name) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = name || 'document';
  a.style.display = 'none';
  document.body.appendChild(a);
  a.click();
  a.remove();
  // Revoking straight away can cancel the download in some browsers.
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export async function downloadSubmissionFile(id, index, name) {
  const res = await authFetch(submissionFileUrl(id, index));
  if (!res.ok) throw new Error('Could not download the file');
  saveBlob(await res.blob(), name);
}
