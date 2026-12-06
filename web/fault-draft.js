// Offline fault draft: one device fault written down while there is no connection.
//
// The draft lives in this browser's localStorage and nowhere else. Nothing here sends
// it: the page posts it to /api/faults only when the user presses Send (see app.js).

const KEY = "voice-agent.fault-draft";
// Longest value kept per field. The server validates again when the draft is sent.
const LIMITS = { device_id: 64, fault_code: 32, description: 1000, location: 200 };

const clean = (value, max) => (typeof value === "string" ? value.trim().slice(0, max) : "");

/** Trimmed, length-capped draft fields from any object. */
export function normaliseDraft(fields) {
  const source = fields && typeof fields === "object" ? fields : {};
  const draft = {};
  for (const [name, max] of Object.entries(LIMITS)) draft[name] = clean(source[name], max);
  return draft;
}

/** A draft can be saved or sent once it names the device and says what is wrong. */
export function draftComplete(draft) {
  return Boolean(draft && draft.device_id && draft.description);
}

/** The saved draft, or null. */
export function loadDraft() {
  try {
    const draft = normaliseDraft(JSON.parse(localStorage.getItem(KEY)));
    return draftComplete(draft) ? draft : null;
  } catch (_) {
    return null; // nothing saved, storage blocked or not JSON
  }
}

/** @returns {boolean} false when the browser would not store it */
export function saveDraft(fields) {
  const draft = normaliseDraft(fields);
  if (!draftComplete(draft)) return false;
  try {
    localStorage.setItem(KEY, JSON.stringify(draft));
    return true;
  } catch (_) {
    return false;
  }
}

export function clearDraft() {
  try {
    localStorage.removeItem(KEY);
  } catch (_) {
    /* storage blocked: there was nothing to remove */
  }
}

/** The body for POST /api/faults: empty optional fields are left out. */
export function draftBody(draft) {
  const body = { device_id: draft.device_id, description: draft.description };
  if (draft.fault_code) body.fault_code = draft.fault_code;
  if (draft.location) body.location = draft.location;
  return body;
}
