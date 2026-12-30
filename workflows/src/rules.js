// Business rules, kept as pure functions so they can be tested without n8n.
// scripts/build_workflows.py copies this file into the Code nodes.

const CHANNELS = ['email', 'portal', 'phone'];

function validateRequest(body) {
  if (body === null || typeof body !== 'object' || Array.isArray(body)) {
    return ['body must be a JSON object'];
  }
  const errors = [];
  const text = (field, min, max) => {
    const value = body[field];
    if (typeof value !== 'string' || value.trim().length < min || value.length > max) {
      errors.push(`${field} must be text of ${min} to ${max} characters`);
    }
  };
  if (typeof body.request_id !== 'string' || !/^REQ-[A-Z0-9-]{4,40}$/.test(body.request_id)) {
    errors.push('request_id must look like REQ-XXXX');
  }
  if (typeof body.client_id !== 'string' || !/^CL-\d{4}$/.test(body.client_id)) {
    errors.push('client_id must look like CL-0000');
  }
  if (!CHANNELS.includes(body.channel)) errors.push(`channel must be one of ${CHANNELS.join(', ')}`);
  text('subject', 3, 120);
  text('description', 10, 2000);
  if (body.amount !== undefined && body.amount !== null
      && (typeof body.amount !== 'number' || !Number.isFinite(body.amount) || body.amount < 0)) {
    errors.push('amount must be a number of 0 or more');
  }
  return errors;
}

// Lower case, no accents, so one pattern covers "accès" and "acces".
function normalise(text) {
  return text.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase().replace(/’/g, "'");
}

// First match wins. Sensitive categories come first on purpose.
const CATEGORY_RULES = [
  ['C1', 'DATA_DELETION', /(delete|erase|purge|remove|supprim|effac|detrui).{0,50}(personal|data|information|records?|profile|donnees|renseignements|dossier)|right to be forgotten|droit a l'oubli/],
  ['C2', 'HR_CONFIDENTIAL', /harass|harcel|salary|salaire|payroll|\bpaie\b|medical leave|conge (de )?maladie|disciplin|grievance|\bgrief/],
  ['C3', 'REFUND', /refund|rembours|reimburs|money back|chargeback|credit note|note de credit/],
  ['C4', 'BILLING', /invoice|factur|billing|billed|charged|payment|paiement/],
  ['C5', 'ACCESS', /password|mot de passe|\baccess\b|\bacces\b|log ?in\b|sign in|permission|locked out|\bvpn\b|\bmfa\b|connecter/],
  ['C6', 'INCIDENT', /\berror|erreur|\bdown\b|outage|panne|crash|not working|stopped working|ne fonctionne|\bslow\b|\blent|\bbug|unavailable|indisponible/],
  ['C7', 'DATA_CHANGE', /(update|change|correct|modif|corrig|mettre a jour|mise a jour).{0,50}(address|phone|name|email|contact|record|adresse|telephone|\bnom\b|courriel|coordonnees|dossier)/],
];
const PRIVILEGED = /\badmin|administrat|\broot\b|superuser|privileged|elevated/;
const MAJOR_OUTAGE = /outage|panne generale|everyone|all users|tous les utilisateurs|completely down/;
const URGENT = /urgent|asap|immediately|immediatement|critical|critique/;

function classify(request, client) {
  const text = normalise(`${request.subject} ${request.description}`);
  const match = CATEGORY_RULES.find(([, , pattern]) => pattern.test(text));
  const [rule, category] = match ?? ['C0', 'GENERAL'];

  let priority = 'P3';
  let priorityRule = 'P-default';
  if (category === 'INCIDENT' && MAJOR_OUTAGE.test(text)) {
    [priority, priorityRule] = ['P1', 'P-major-outage'];
  } else if (URGENT.test(text)) {
    [priority, priorityRule] = ['P2', 'P-urgent'];
  } else if (client && client.tier === 'gold') {
    [priority, priorityRule] = ['P2', 'P-gold-client'];
  }
  return { category, priority, rules: [rule, priorityRule], privileged: PRIVILEGED.test(text) };
}

// Combines the classification, the client record and the MCP policy.
function decideApproval(request, client, classification, policy) {
  const reasons = [];
  let approverRole = policy.approver_role;
  if (policy.always_needs_approval) reasons.push('A1 sensitive category');
  if (policy.approval_above_amount !== null && (request.amount ?? 0) > policy.approval_above_amount) {
    reasons.push(`A2 amount above ${policy.approval_above_amount}`);
  }
  if (policy.approval_above_amount !== null && (request.amount === undefined || request.amount === null)) {
    reasons.push('A3 amount missing');
  }
  if (classification.category === 'ACCESS' && classification.privileged) {
    reasons.push('A4 privileged access');
  }
  if (client.status === 'suspended') {
    if (reasons.length === 0) approverRole = 'account_manager';
    reasons.push('A5 client suspended');
  }
  return { requires_approval: reasons.length > 0, reasons, approver_role: approverRole };
}

// Result of one client API call. `attempt` starts at 1.
const MAX_ATTEMPTS = 4;
const BACKOFF_SECONDS = [0.5, 1, 2];

function assessApiCall(response, attempt) {
  const status = response.statusCode ?? null;
  if (status === 200 && response.body && response.body.client_id) {
    return { outcome: 'ok', attempt, client: response.body };
  }
  if (status === 404) return { outcome: 'not_found', attempt };
  const retryable = status === null || status === 429 || status >= 500;
  const retry = retryable && attempt < MAX_ATTEMPTS;
  const error = response.error;
  const message = status !== null
    ? `Client API answered ${status}`
    : (typeof error === 'string' ? error : error?.message) ?? 'Client API call failed';
  return {
    outcome: 'failed', attempt, http_status: status, message, retry,
    delay_seconds: retry ? BACKOFF_SECONDS[attempt - 1] : null,
  };
}

if (typeof module !== 'undefined') {
  module.exports = { validateRequest, classify, decideApproval, assessApiCall };
}
