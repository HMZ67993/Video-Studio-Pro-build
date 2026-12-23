// src/worker.js
var MAX_DEVICES_PER_LICENSE = 2;
var MAX_OFFLINE_GRACE_DAYS = 7;
var GRACE_SECONDS = MAX_OFFLINE_GRACE_DAYS * 86400;
var CODE_RE = /^[A-Z][A-Z0-9]{1,11}$/;
var GID_RE = /^[A-Za-z0-9_=-]{8,64}$/;
var BILLING = ["lifetime", "subscription"];
var GUMROAD_PERIOD_MONTHS = Object.freeze({ monthly: 1, quarterly: 3, biannually: 6, yearly: 12 });
var PAYMENT_PROOF_MAX_BYTES = 5 * 1024 * 1024;
var PAYMENT_REQUEST_TTL_SECONDS = 14 * 86400;
var GR = "https://api.gumroad.com/v2";
var RESOURCES = ["sale", "refund", "dispute", "dispute_won", "cancellation", "subscription_updated", "subscription_ended", "subscription_restarted"];
var SEMVER = /^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?$/;
var UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
var enc = new TextEncoder();
var dec = new TextDecoder();
var now = /* @__PURE__ */ __name(() => globalThis.__HMZ_NOW ?? Math.floor(Date.now() / 1e3), "now");
var hex = /* @__PURE__ */ __name((b) => [...new Uint8Array(b)].map((x) => x.toString(16).padStart(2, "0")).join(""), "hex");
var b64 = /* @__PURE__ */ __name((b) => {
  const a = new Uint8Array(b);
  let s = "";
  for (let i = 0; i < a.length; i += 32768) s += String.fromCharCode(...a.subarray(i, i + 32768));
  return btoa(s);
}, "b64");
var unb64 = /* @__PURE__ */ __name((s) => Uint8Array.from(atob(s), (c) => c.charCodeAt(0)), "unb64");
var b64uToBytes = /* @__PURE__ */ __name((s) => unb64(s.replace(/-/g, "+").replace(/_/g, "/") + "=".repeat((4 - s.length % 4) % 4)), "b64uToBytes");
var sha256hex = /* @__PURE__ */ __name(async (s) => hex(await crypto.subtle.digest("SHA-256", enc.encode(s))), "sha256hex");
var sha256bytes = /* @__PURE__ */ __name(async (bytes) => hex(await crypto.subtle.digest("SHA-256", bytes)), "sha256bytes");
async function hmacBytes(keyBytes, value) {
  const key = await crypto.subtle.importKey("raw", keyBytes, { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  return new Uint8Array(await crypto.subtle.sign("HMAC", key, typeof value === "string" ? enc.encode(value) : value));
}
__name(hmacBytes, "hmacBytes");
async function safeEq(a, b) {
  const [x, y] = await Promise.all([crypto.subtle.digest("SHA-256", enc.encode(String(a))), crypto.subtle.digest("SHA-256", enc.encode(String(b)))]);
  const u = new Uint8Array(x), v = new Uint8Array(y);
  let d = 0;
  for (let i = 0; i < u.length; i++) d |= u[i] ^ v[i];
  return d === 0;
}
__name(safeEq, "safeEq");
var PHONE_FIELD_LABELS = /* @__PURE__ */ new Set(["phone", "phone number", "mobile", "mobile number", "whatsapp", "whatsapp number", "telephone", "\u0631\u0642\u0645 \u0627\u0644\u0647\u0627\u062A\u0641", "\u0631\u0642\u0645 \u0627\u0644\u0645\u0648\u0628\u0627\u064A\u0644", "\u0631\u0642\u0645 \u0648\u0627\u062A\u0633\u0627\u0628"]);
function cleanCustomerPhone(value) {
  if (value === null || value === void 0 || typeof value !== "string" && typeof value !== "number") return null;
  const raw = String(value).trim();
  if (!raw || raw.length > 40 || !/[0-9]/.test(raw)) return null;
  const normalized = raw.replace(/[^0-9+]/g, "");
  return /^\+?[0-9]{5,20}$/.test(normalized) ? normalized : null;
}
__name(cleanCustomerPhone, "cleanCustomerPhone");
function phoneFromCustomFields(fields) {
  if (Array.isArray(fields)) {
    for (const item of fields) {
      if (!item || typeof item !== "object") continue;
      const label = String(item.name ?? item.label ?? item.title ?? item.key ?? "").trim().toLowerCase().replace(/[_-]+/g, " ").replace(/\s+/g, " ");
      if (PHONE_FIELD_LABELS.has(label)) {
        const phone = cleanCustomerPhone(item.value ?? item.response ?? item.answer);
        if (phone) return phone;
      }
    }
  } else if (fields && typeof fields === "object") {
    for (const [label0, value] of Object.entries(fields)) {
      const label = String(label0).trim().toLowerCase().replace(/[_-]+/g, " ").replace(/\s+/g, " ");
      if (PHONE_FIELD_LABELS.has(label)) {
        const phone = cleanCustomerPhone(value);
        if (phone) return phone;
      }
    }
  }
  return null;
}
__name(phoneFromCustomFields, "phoneFromCustomFields");
function phoneFromGumroadForm(form) {
  const entries = [...form.entries()];
  for (const [label0, value] of entries) {
    const rawLabel = String(label0).trim();
    const namedCustomField = rawLabel.match(/^custom_fields?\[([^\]]+)\]$/i);
    const label = String(namedCustomField ? namedCustomField[1] : rawLabel).trim().toLowerCase().replace(/[_-]+/g, " ").replace(/\s+/g, " ");
    if (PHONE_FIELD_LABELS.has(label)) {
      const phone = cleanCustomerPhone(value);
      if (phone) return phone;
    }
  }
  const raw = form.get("custom_fields");
  if (raw) {
    try {
      const phone = phoneFromCustomFields(JSON.parse(raw));
      if (phone) return phone;
    } catch {
    }
  }
  const indexed = /* @__PURE__ */ new Map();
  for (const [key, value] of entries) {
    const match = String(key).match(/^custom_fields?\[(\d+)\]\[(name|label|title|key|value|response|answer)\]$/i);
    if (!match) continue;
    const index = match[1], field = match[2].toLowerCase();
    const item = indexed.get(index) || {};
    item[field] = value;
    indexed.set(index, item);
  }
  const indexedPhone = phoneFromCustomFields([...indexed.values()]);
  if (indexedPhone) return indexedPhone;
  return null;
}
__name(phoneFromGumroadForm, "phoneFromGumroadForm");
function canon(v) {
  if (v === null) return "null";
  const t = typeof v;
  if (t === "string" || t === "boolean") return JSON.stringify(v);
  if (t === "number") {
    if (!Number.isInteger(v)) throw new Error("non-integer number in canonical JSON");
    return String(v);
  }
  if (Array.isArray(v)) return "[" + v.map(canon).join(",") + "]";
  if (t === "object") return "{" + Object.keys(v).sort().map((k) => JSON.stringify(k) + ":" + canon(v[k])).join(",") + "}";
  throw new Error("unsupported type in canonical JSON");
}
__name(canon, "canon");
var SECURITY_HEADERS = { "x-content-type-options": "nosniff", "x-frame-options": "DENY", "referrer-policy": "no-referrer", "permissions-policy": "camera=(), microphone=(), geolocation=()", "cross-origin-resource-policy": "same-origin", "strict-transport-security": "max-age=15552000" };
var J = /* @__PURE__ */ __name((o, s = 200, h = {}) => new Response(JSON.stringify(o), { status: s, headers: { "content-type": "application/json; charset=utf-8", "cache-control": "no-store", ...SECURITY_HEADERS, ...h } }), "J");
function secureHtmlResponse(html) {
  const nonce = b64(crypto.getRandomValues(new Uint8Array(18)));
  const body = String(html).replace(/<script(?![^>]*\bnonce=)/gi, `<script nonce="${nonce}"`);
  const csp = `default-src 'none'; script-src 'nonce-${nonce}'; style-src 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'; object-src 'none'`;
  return new Response(body, { headers: { "content-type": "text/html; charset=utf-8", "cache-control": "no-store", "content-security-policy": csp, ...SECURITY_HEADERS } });
}
__name(secureHtmlResponse, "secureHtmlResponse");
async function fetchWithTimeout(input, init = {}, timeoutMs = 1e4) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort("upstream_timeout"), timeoutMs);
  try {
    return await fetch(input, { ...init, signal: controller.signal });
  } finally {
    clearTimeout(timer);
  }
}
__name(fetchWithTimeout, "fetchWithTimeout");
var ERR = {
  INVALID_LICENSE: [404, "The license is not valid."],
  LICENSE_REVOKED: [403, "This license has been revoked."],
  LICENSE_REFUNDED: [403, "This license was refunded."],
  LICENSE_DISPUTED: [403, "This license is under payment dispute."],
  SUBSCRIPTION_ENDED: [403, "The subscription for this license has ended."],
  WRONG_PRODUCT: [403, "This license belongs to a different product."],
  DEVICE_LIMIT_REACHED: [409, "This license is already active on two devices."],
  DEVICE_NOT_REGISTERED: [403, "This device is not registered for this license."],
  EXPIRED_LICENSE: [403, "This license has expired."],
  INVALID_LICENSE_TYPE: [400, "Unsupported license type."],
  RATE_LIMITED: [429, "Too many requests. Try again later."],
  SERVER_ERROR: [500, "Temporary server error."],
  INVALID_REQUEST: [400, "Malformed request."],
  PAYLOAD_TOO_LARGE: [413, "Request body too large."],
  NOT_FOUND: [404, "Not found."],
  UPDATE_NOT_PUBLISHED: [404, "No update has been published for this product."],
  UNKNOWN_PRODUCT: [404, "Unknown product code."],
  FORBIDDEN: [403, "Access denied."],
  CONFLICT: [409, "The request conflicts with existing data."],
  KEY_NOT_RETRIEVABLE: [409, "The original license key is not available for retrieval."],
  KEY_DECRYPTION_FAILED: [500, "The stored license key could not be decrypted."],
  PAYMENT_PROOF_STORAGE_UNAVAILABLE: [503, "Payment proof storage is not configured."],
  PORTAL_DISABLED: [503, "Customer Portal access is temporarily disabled."]
};
var fail = /* @__PURE__ */ __name((code, status, extra = {}) => J({ ok: false, code, message: ERR[code][1], ...extra }, status ?? ERR[code][0]), "fail");
var HttpErr = class extends Error {
  static {
    __name(this, "HttpErr");
  }
  constructor(code) {
    super(code);
    this.code = code;
  }
};
async function readText(req, max) {
  if ((+req.headers.get("content-length") || 0) > max) throw new HttpErr("PAYLOAD_TOO_LARGE");
  if (!req.body) return "";
  const reader = req.body.getReader(), chunks = [];
  let total = 0;
  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      total += value.byteLength;
      if (total > max) {
        await reader.cancel("payload_too_large").catch(() => {
        });
        throw new HttpErr("PAYLOAD_TOO_LARGE");
      }
      chunks.push(value);
    }
  } finally {
    try {
      reader.releaseLock();
    } catch {
    }
  }
  const bytes = new Uint8Array(total);
  let offset = 0;
  for (const chunk of chunks) {
    bytes.set(chunk, offset);
    offset += chunk.byteLength;
  }
  return dec.decode(bytes);
}
__name(readText, "readText");
async function readJson(req, max) {
  const t = await readText(req, max);
  if (!t.trim()) return {};
  try {
    return JSON.parse(t);
  } catch {
    throw new HttpErr("INVALID_REQUEST");
  }
}
__name(readJson, "readJson");
async function rateLimit(env, req, bucket, limit, extra = "") {
  const ip = req.headers.get("cf-connecting-ip") || "unknown";
  if (env.HMZ_RATE_LIMITER && typeof env.HMZ_RATE_LIMITER.limit === "function") {
    try {
      const delta = Math.max(1, Math.ceil(600 / Math.max(1, limit)));
      const key = await sha256hex(`${bucket}:${ip}${extra}`);
      const result = await env.HMZ_RATE_LIMITER.limit({ key, delta });
      return result?.success === true;
    } catch (error) {
      console.error(JSON.stringify({ event: "edge_rate_limiter_error", bucket: String(bucket).slice(0, 32), error_type: String(error?.name || "Error").slice(0, 32) }));
    }
  }
  const w = Math.floor(now() / 60);
  const r = await env.DB.prepare("INSERT INTO rate_limits (k,w,c) VALUES (?,?,1) ON CONFLICT(k) DO UPDATE SET c = CASE WHEN w = excluded.w THEN c + 1 ELSE 1 END, w = excluded.w RETURNING c").bind(`${bucket}:${ip}${extra}`, w).first();
  return r.c <= limit;
}
__name(rateLimit, "rateLimit");
var getSetting = /* @__PURE__ */ __name(async (env, k) => (await env.DB.prepare("SELECT v FROM settings WHERE k=?").bind(k).first())?.v ?? null, "getSetting");
var EMPTY_SHA256 = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855";
function b2Config(env) {
  const endpoint = String(env.B2_S3_ENDPOINT || "").trim();
  const bucket = String(env.B2_BUCKET_NAME || "").trim();
  const keyId = String(env.B2_KEY_ID || "").trim();
  const appKey = String(env.B2_APPLICATION_KEY || "").trim();
  if (!endpoint || !bucket || !keyId || !appKey) return null;
  let u;
  try {
    u = new URL(endpoint);
  } catch {
    return null;
  }
  if (u.protocol !== "https:" || !/^s3\.[a-z0-9-]+\.backblazeb2\.com$/i.test(u.hostname) || u.port || u.username || u.password || u.search || u.hash || u.pathname !== "/" && u.pathname !== "") return null;
  if (!/^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$/.test(bucket)) return null;
  return { origin: u.origin, host: u.host, region: u.hostname.split(".")[1], bucket, keyId, appKey };
}
__name(b2Config, "b2Config");
function encodeS3Key(key) {
  return String(key).split("/").map((part) => encodeURIComponent(part).replace(/[!'()*]/g, (c) => "%" + c.charCodeAt(0).toString(16).toUpperCase())).join("/");
}
__name(encodeS3Key, "encodeS3Key");
async function b2SignedRequest(env, method, objectKey, body = null, contentType = "") {
  const cfg = b2Config(env);
  if (!cfg) throw new Error("b2_storage_not_configured");
  if (!/^[A-Za-z0-9/_-]{1,512}$/.test(objectKey) || objectKey.startsWith("/") || objectKey.includes("//")) throw new Error("b2_invalid_object_key");
  const path = `/${cfg.bucket}/${encodeS3Key(objectKey)}`;
  const url = cfg.origin + path;
  const payloadHash = body === null ? EMPTY_SHA256 : await sha256bytes(body);
  const date = (/* @__PURE__ */ new Date()).toISOString().replace(/[:-]|\.\d{3}/g, "");
  const day = date.slice(0, 8), scope = `${day}/${cfg.region}/s3/aws4_request`;
  const headers = { host: cfg.host, "x-amz-content-sha256": payloadHash, "x-amz-date": date };
  if (contentType) headers["content-type"] = contentType;
  const signedHeaders = Object.keys(headers).sort().join(";");
  const canonicalHeaders = Object.keys(headers).sort().map((k) => `${k}:${String(headers[k]).trim().replace(/\s+/g, " ")}
`).join("");
  const canonicalRequest = `${method}
${path}

${canonicalHeaders}
${signedHeaders}
${payloadHash}`;
  const stringToSign = `AWS4-HMAC-SHA256
${date}
${scope}
${await sha256hex(canonicalRequest)}`;
  const kDate = await hmacBytes(enc.encode("AWS4" + cfg.appKey), day);
  const kRegion = await hmacBytes(kDate, cfg.region);
  const kService = await hmacBytes(kRegion, "s3");
  const kSigning = await hmacBytes(kService, "aws4_request");
  const signature = hex(await hmacBytes(kSigning, stringToSign));
  const authorization = `AWS4-HMAC-SHA256 Credential=${cfg.keyId}/${scope}, SignedHeaders=${signedHeaders}, Signature=${signature}`;
  const requestHeaders = { authorization, "x-amz-content-sha256": payloadHash, "x-amz-date": date };
  if (contentType) requestHeaders["content-type"] = contentType;
  return fetchWithTimeout(url, { method, headers: requestHeaders, ...body === null ? {} : { body } }, 15e3);
}
__name(b2SignedRequest, "b2SignedRequest");
async function b2PutObject(env, key, bytes, contentType) {
  const response = await b2SignedRequest(env, "PUT", key, bytes, contentType);
  if (!response.ok) throw new Error(`b2_storage_put_http_${response.status}`);
  return true;
}
__name(b2PutObject, "b2PutObject");
async function b2GetObject(env, key) {
  const response = await b2SignedRequest(env, "GET", key);
  if (response.status === 404) return null;
  if (!response.ok) throw new Error(`b2_storage_get_http_${response.status}`);
  return response;
}
__name(b2GetObject, "b2GetObject");
async function b2DeleteObject(env, key) {
  const response = await b2SignedRequest(env, "DELETE", key);
  if (!response.ok && response.status !== 404) throw new Error(`b2_storage_delete_http_${response.status}`);
  return true;
}
__name(b2DeleteObject, "b2DeleteObject");

function releaseB2Config(env) {
  const endpoint = String(env.RELEASES_B2_S3_ENDPOINT || "").trim();
  const bucket = String(env.RELEASES_B2_BUCKET_NAME || "").trim();
  const keyId = String(env.RELEASES_B2_KEY_ID || "").trim();
  const appKey = String(env.RELEASES_B2_APPLICATION_KEY || "").trim();
  if (!endpoint || !bucket || !keyId || !appKey) throw new Error("release_b2_not_configured");
  let u;
  try { u = new URL(endpoint); } catch { throw new Error("release_b2_endpoint_invalid"); }
  if (u.protocol !== "https:" || !/^s3\.[a-z0-9-]+\.backblazeb2\.com$/i.test(u.hostname) || u.port || u.username || u.password || u.search || u.hash || (u.pathname !== "/" && u.pathname !== "")) throw new Error("release_b2_endpoint_invalid");
  if (!/^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$/.test(bucket)) throw new Error("release_b2_bucket_invalid");
  return {origin:u.origin,host:u.host,region:u.hostname.split(".")[1],bucket,keyId,appKey};
}
function releaseAwsEncode(value) {
  return encodeURIComponent(String(value)).replace(/[!'()*]/g, c => "%" + c.charCodeAt(0).toString(16).toUpperCase());
}
async function releaseB2SignedRequest(env, method, objectKey, body = null, contentType = "") {
  const cfg = releaseB2Config(env);
  if (!/^[A-Za-z0-9._/-]{1,512}$/.test(objectKey) || objectKey.startsWith("/") || objectKey.includes("//")) throw new Error("release_b2_invalid_object_key");
  const path = "/" + cfg.bucket + "/" + encodeS3Key(objectKey);
  const payloadHash = body === null ? EMPTY_SHA256 : await sha256bytes(body);
  const date = new Date().toISOString().replace(/[:-]|\.\d{3}/g, "");
  const day = date.slice(0,8), scope = day + "/" + cfg.region + "/s3/aws4_request";
  const headers = {host:cfg.host,"x-amz-content-sha256":payloadHash,"x-amz-date":date};
  if (contentType) headers["content-type"] = contentType;
  const signedHeaders = Object.keys(headers).sort().join(";");
  const canonicalHeaders = Object.keys(headers).sort().map(k => k + ":" + String(headers[k]).trim().replace(/\s+/g," ") + "\n").join("");
  const canonicalRequest = method + "\n" + path + "\n\n" + canonicalHeaders + "\n" + signedHeaders + "\n" + payloadHash;
  const stringToSign = "AWS4-HMAC-SHA256\n" + date + "\n" + scope + "\n" + await sha256hex(canonicalRequest);
  const kDate = await hmacBytes(enc.encode("AWS4" + cfg.appKey), day);
  const kRegion = await hmacBytes(kDate, cfg.region);
  const kService = await hmacBytes(kRegion, "s3");
  const kSigning = await hmacBytes(kService, "aws4_request");
  const signature = hex(await hmacBytes(kSigning, stringToSign));
  const authorization = "AWS4-HMAC-SHA256 Credential=" + cfg.keyId + "/" + scope + ", SignedHeaders=" + signedHeaders + ", Signature=" + signature;
  const requestHeaders = {authorization,"x-amz-content-sha256":payloadHash,"x-amz-date":date};
  if (contentType) requestHeaders["content-type"] = contentType;
  return fetchWithTimeout(cfg.origin + path, {method,headers:requestHeaders,...body === null ? {} : {body}}, 20e3);
}
async function releaseB2BucketRequest(env, method, body = null) {
  const cfg = releaseB2Config(env);
  const path = "/" + cfg.bucket + "/";
  const query = "cors=";
  const payloadHash = body === null ? EMPTY_SHA256 : await sha256bytes(typeof body === "string" ? enc.encode(body) : body);
  const date = new Date().toISOString().replace(/[:-]|\.\d{3}/g, "");
  const day = date.slice(0,8), scope = day + "/" + cfg.region + "/s3/aws4_request";
  const contentType = body === null ? "" : "application/xml";
  const headers = {host:cfg.host,"x-amz-content-sha256":payloadHash,"x-amz-date":date};
  if (contentType) headers["content-type"] = contentType;
  const signedHeaders = Object.keys(headers).sort().join(";");
  const canonicalHeaders = Object.keys(headers).sort().map(k => k + ":" + String(headers[k]).trim().replace(/\s+/g," ") + "\n").join("");
  const canonicalRequest = method + "\n" + path + "\n" + query + "\n" + canonicalHeaders + "\n" + signedHeaders + "\n" + payloadHash;
  const stringToSign = "AWS4-HMAC-SHA256\n" + date + "\n" + scope + "\n" + await sha256hex(canonicalRequest);
  const kDate = await hmacBytes(enc.encode("AWS4" + cfg.appKey), day);
  const kRegion = await hmacBytes(kDate, cfg.region);
  const kService = await hmacBytes(kRegion, "s3");
  const kSigning = await hmacBytes(kService, "aws4_request");
  const signature = hex(await hmacBytes(kSigning, stringToSign));
  const authorization = "AWS4-HMAC-SHA256 Credential=" + cfg.keyId + "/" + scope + ", SignedHeaders=" + signedHeaders + ", Signature=" + signature;
  const requestHeaders = {authorization,"x-amz-content-sha256":payloadHash,"x-amz-date":date};
  if (contentType) requestHeaders["content-type"] = contentType;
  return fetchWithTimeout(cfg.origin + path + "?cors=", {method,headers:requestHeaders,...body === null ? {} : {body}}, 15e3);
}
async function ensureReleaseCors(env) {
  const origin = "https://hmz-license-server.hmz-bytes.workers.dev";
  const current = await releaseB2BucketRequest(env,"GET");
  if (current.ok) {
    const xml = await current.text();
    if (xml.includes("<AllowedOrigin>" + origin + "</AllowedOrigin>") && xml.includes("<AllowedMethod>PUT</AllowedMethod>") && xml.includes("<AllowedHeader>*</AllowedHeader>")) return true;
    throw new Error("release_bucket_cors_conflict");
  }
  if (current.status === 401 || current.status === 403) return true;
  if (current.status !== 404) throw new Error("release_bucket_cors_read_failed");
  const xml = '<CORSConfiguration><CORSRule><ID>HMZAdminReleaseUpload</ID><AllowedOrigin>' + origin + '</AllowedOrigin><AllowedMethod>PUT</AllowedMethod><AllowedHeader>*</AllowedHeader><ExposeHeader>ETag</ExposeHeader><MaxAgeSeconds>3600</MaxAgeSeconds></CORSRule></CORSConfiguration>';
  const saved = await releaseB2BucketRequest(env,"PUT",xml);
  if (!saved.ok && (saved.status === 401 || saved.status === 403)) return true;
  if (!saved.ok) throw new Error("release_bucket_cors_write_failed");
  return true;
}
async function releaseB2Presign(env, method, objectKey, expires, metaSha = null) {
  const cfg = releaseB2Config(env);
  if (!/^[A-Za-z0-9._/-]{1,512}$/.test(objectKey) || objectKey.startsWith("/") || objectKey.includes("//")) throw new Error("release_b2_invalid_object_key");
  const path = "/" + cfg.bucket + "/" + encodeS3Key(objectKey);
  const date = new Date().toISOString().replace(/[:-]|\.\d{3}/g, "");
  const day = date.slice(0,8), scope = day + "/" + cfg.region + "/s3/aws4_request";
  const signedHeaders = method === "PUT" && typeof metaSha === "string" && /^[0-9a-f]{64}$/.test(metaSha) ? "host;x-amz-meta-sha256" : "host";
  const canonicalHeaders = signedHeaders === "host" ? "host:" + cfg.host + "\n" : "host:" + cfg.host + "\nx-amz-meta-sha256:" + metaSha + "\n";
  const params = [["X-Amz-Algorithm","AWS4-HMAC-SHA256"],["X-Amz-Credential",cfg.keyId + "/" + scope],["X-Amz-Date",date],["X-Amz-Expires",String(expires)],["X-Amz-SignedHeaders",signedHeaders]];
  const canonicalQuery = params.map(([k,v]) => releaseAwsEncode(k) + "=" + releaseAwsEncode(v)).sort().join("&");
  const canonicalRequest = method + "\n" + path + "\n" + canonicalQuery + "\n" + canonicalHeaders + "\n" + signedHeaders + "\nUNSIGNED-PAYLOAD";
  const stringToSign = "AWS4-HMAC-SHA256\n" + date + "\n" + scope + "\n" + await sha256hex(canonicalRequest);
  const kDate = await hmacBytes(enc.encode("AWS4" + cfg.appKey), day);
  const kRegion = await hmacBytes(kDate, cfg.region);
  const kService = await hmacBytes(kRegion, "s3");
  const kSigning = await hmacBytes(kService, "aws4_request");
  const signature = hex(await hmacBytes(kSigning, stringToSign));
  return cfg.origin + path + "?" + canonicalQuery + "&X-Amz-Signature=" + signature;
}
async function adminReleaseUploadUrl(env, actor, code, b) {
  const app = await getApp(env,code);
  if (!app || !app.enabled) return fail("UNKNOWN_PRODUCT");
  const version = String(b.version || "").trim();
  const fileName = String(b.file_name || "").replace(/\\/g,"/").split("/").pop();
  const extMatch = /\.(exe|msi|msix|zip)$/i.exec(fileName);
  const sha = String(b.sha256 || "").toLowerCase();
  const size = Number(b.size_bytes);
  if (!SEMVER.test(version) || !extMatch || !/^[0-9a-f]{64}$/.test(sha) || !Number.isSafeInteger(size) || size < 1 || size > 2147483648) return badRequest(["valid version, installer file, SHA-256 and size_bytes are required"]);
  try {
    await ensureReleaseCors(env);
    const key = "releases/" + code + "/" + version + "/" + crypto.randomUUID() + extMatch[0].toLowerCase();
    const uploadUrl = await releaseB2Presign(env,"PUT",key,900,sha);
    await audit(env,actor,"release_upload_url_issued","release",code,{version,size_bytes:size,sha256:sha});
    return J({ok:true,upload_url:uploadUrl,object_key:key,content_type:"application/octet-stream",headers:{"Content-Type":"application/octet-stream","x-amz-meta-sha256":sha},expires_in:900});
  } catch (e) {
    const reason = String(e?.message || "");
    const safe = /^release_[a-z0-9_]+$/.test(reason) ? reason : "release_upload_url_failed";
    return J({ok:false,code:"RELEASE_STORAGE_UNAVAILABLE",detail_code:safe},503);
  }
}
async function adminReleasePublish(env, actor, code, b, origin) {
  const version = String(b.version || "").trim();
  const key = String(b.object_key || "");
  const sha = String(b.sha256 || "").toLowerCase();
  const size = Number(b.size_bytes);
  if (!SEMVER.test(version) || !key.startsWith("releases/" + code + "/" + version + "/") || !/^[A-Za-z0-9._/-]{1,512}$/.test(key) || !/^[0-9a-f]{64}$/.test(sha) || !Number.isSafeInteger(size) || size < 1) return badRequest(["uploaded release object, version, SHA-256 and size_bytes are required"]);
  let head;
  try { head = await releaseB2SignedRequest(env,"HEAD",key); }
  catch { return J({ok:false,code:"RELEASE_STORAGE_UNAVAILABLE"},503); }
  if (!head.ok) return J({ok:false,code:"RELEASE_UPLOAD_NOT_FOUND"},409);
  if (Number(head.headers.get("content-length")) !== size || String(head.headers.get("x-amz-meta-sha256") || "").toLowerCase() !== sha) return J({ok:false,code:"RELEASE_UPLOAD_INTEGRITY_MISMATCH"},409);
  const manifest = {
    product_code:code, version, release_date:b.release_date,
    minimum_supported_version:b.minimum_supported_version,
    minimum_sdk_version:b.minimum_sdk_version,
    channel:b.channel, rollout_percentage:b.rollout_percentage,
    mandatory:b.mandatory,
    download_url:origin + "/api/v2/releases/" + code + "/download-url?object_key=" + encodeURIComponent(key),
    sha256:sha, size_bytes:size, notes:b.notes,
    revoked_license_ids:Array.isArray(b.revoked_license_ids) ? b.revoked_license_ids : [],
    payment_info:b.payment_info ?? null,
    draft_id:b.draft_id, publish:true
  };
  const result = await adminUpdates(env,actor,"POST",code,manifest,null);
  if (result.ok) await audit(env,actor,"release_b2_published","release",code,{version,object_key:key,sha256:sha,size_bytes:size});
  return result;
}

async function runReleaseB2StorageSelfTest(env, actor, code) {
  const app = await getApp(env,code);
  if (!app) return fail("UNKNOWN_PRODUCT");
  const id = crypto.randomUUID();
  const key = "system-tests/releases/" + code + "/" + id + "_probe";
  const bytes = crypto.getRandomValues(new Uint8Array(64));
  const expected = await sha256bytes(bytes);
  let put=false,get=false,sha256_match=false,deleted=false,error_code=null;
  const safeError = e => { const m=String(e?.message || "release_storage_test_failed"); return /^(?:release_b2_[a-z0-9_]+|release_bucket_[a-z0-9_]+)$/.test(m) ? m : "release_storage_test_failed"; };
  try {
    const uploaded = await releaseB2SignedRequest(env,"PUT",key,bytes,"application/octet-stream");
    if (!uploaded.ok) throw new Error("release_b2_put_http_" + uploaded.status);
    put=true;
    const response = await releaseB2SignedRequest(env,"GET",key);
    if (!response.ok) throw new Error("release_b2_get_http_" + response.status);
    get=true;
    const received = new Uint8Array(await response.arrayBuffer());
    sha256_match = await sha256bytes(received) === expected;
    if (!sha256_match) throw new Error("release_b2_sha256_mismatch");
  } catch(e) { error_code=safeError(e); }
  finally {
    try {
      const removed=await releaseB2SignedRequest(env,"DELETE",key);
      if (!removed.ok && removed.status!==404) throw new Error("release_b2_delete_http_" + removed.status);
      const remaining=await releaseB2SignedRequest(env,"GET",key);
      deleted=remaining.status===404;
      if (!deleted) throw new Error("release_b2_delete_not_verified");
    } catch(e) { if(!error_code) error_code=safeError(e); }
  }
  const ok=put&&get&&sha256_match&&deleted;
  try { await audit(env,actor,"release_b2_storage_self_test","release_storage_test",id,{product_code:code,put,get,sha256_match,deleted,ok,error_code,object_key:key}); } catch {}
  return J({ok,checks:{put,get,sha256_match,delete_verified:deleted},error_code},ok?200:503);
}

async function issueReleaseDownload(env, req, code) {
  if (!await rateLimit(env,req,"release_download",60)) return fail("RATE_LIMITED");
  let b;
  try { b = await readJson(req,8192); } catch (e) { return fail(e.code || "INVALID_REQUEST"); }
  if (!b || typeof b !== "object" || Array.isArray(b)) return fail("INVALID_REQUEST");
  if (b.product_code !== code) return fail("WRONG_PRODUCT");
  const version = String(b.version || "").trim();
  const channel = b.channel === "beta" ? "beta" : "stable";
  if (!SEMVER.test(version)) return fail("INVALID_REQUEST");
  const row = await env.DB.prepare("SELECT manifest_json FROM update_manifests WHERE product_code=? AND channel=? AND version=? AND published=1 AND is_current=1 AND revoked_at IS NULL LIMIT 1").bind(code,channel,version).first();
  if (!row) return J({ok:false,code:"RELEASE_NOT_AVAILABLE"},404);
  let objectKey = "";
  try { objectKey = new URL(JSON.parse(row.manifest_json).download_url).searchParams.get("object_key") || ""; } catch {}
  if (!objectKey || !objectKey.startsWith("releases/" + code + "/" + version + "/") || !/^[A-Za-z0-9._/-]{1,512}$/.test(objectKey)) return J({ok:false,code:"RELEASE_STORAGE_NOT_CONFIGURED"},503);
  try {
    const downloadUrl = await releaseB2Presign(env,"GET",objectKey,300);
    return J({ok:true,download_url:downloadUrl,expires_in:300,version},200,{"cache-control":"no-store"});
  } catch {
    return J({ok:false,code:"RELEASE_STORAGE_UNAVAILABLE"},503);
  }
}
async function audit(env, admin2, action, type, id, meta) {
  await env.DB.prepare("INSERT INTO admin_audit_log (admin_id,action,target_type,target_id,timestamp,safe_metadata) VALUES (?,?,?,?,?,?)").bind(admin2, action, type || null, id || null, now(), meta ? JSON.stringify(meta).slice(0, 1e3) : null).run();
}
__name(audit, "audit");
async function aesKey(env) {
  const raw = unb64(env.HMZ_LICENSE_ENCRYPTION_KEY || "");
  if (raw.length !== 32) throw new Error("encryption key misconfigured");
  return crypto.subtle.importKey("raw", raw, "AES-GCM", false, ["encrypt", "decrypt"]);
}
__name(aesKey, "aesKey");
async function encrypt(env, text) {
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const ct = new Uint8Array(await crypto.subtle.encrypt({ name: "AES-GCM", iv }, await aesKey(env), enc.encode(text)));
  const o = new Uint8Array(12 + ct.length);
  o.set(iv);
  o.set(ct, 12);
  return "v1:" + b64(o);
}
__name(encrypt, "encrypt");
async function decrypt(env, s) {
  const o = unb64(s.slice(3));
  return dec.decode(await crypto.subtle.decrypt({ name: "AES-GCM", iv: o.slice(0, 12) }, await aesKey(env), o.slice(12)));
}
__name(decrypt, "decrypt");
var keyCache = null;
async function signKey(env) {
  const s = env.HMZ_ED25519_PRIVATE_KEY_B64;
  if (!s) throw new Error("signing key missing");
  if (keyCache && keyCache.s === s) return keyCache.k;
  let raw = unb64(s);
  if (raw.length === 32) {
    const p = new Uint8Array(48);
    p.set([48, 46, 2, 1, 0, 48, 5, 6, 3, 43, 101, 112, 4, 34, 4, 32]);
    p.set(raw, 16);
    raw = p;
  }
  const k = await crypto.subtle.importKey("pkcs8", raw, { name: "Ed25519" }, true, ["sign"]);
  keyCache = { s, k };
  return k;
}
__name(signKey, "signKey");
async function publicKeyB64(env) {
  const jwk = await crypto.subtle.exportKey("jwk", await signKey(env));
  return b64(b64uToBytes(jwk.x));
}
__name(publicKeyB64, "publicKeyB64");
var LIC_PREFIX = "HMZ-LICENSE-GRANT-V1";
var UPD_PREFIX = "HMZ-UPDATE-MANIFEST-V1";
var UPD_V2_PREFIX = "HMZ-UPDATE-MANIFEST-V2";
async function signObj(env, prefix, obj) {
  return b64(await crypto.subtle.sign("Ed25519", await signKey(env), enc.encode(prefix + "\n" + canon(obj))));
}
__name(signObj, "signObj");
var getApp = /* @__PURE__ */ __name((env, code) => env.DB.prepare("SELECT * FROM products WHERE product_code=?").bind(code).first(), "getApp");
var gpByGid = /* @__PURE__ */ __name((env, gid) => env.DB.prepare("SELECT * FROM gumroad_products WHERE gumroad_product_id=?").bind(gid).first(), "gpByGid");
var gpForApp = /* @__PURE__ */ __name(async (env, code, enabledOnly) => (await env.DB.prepare(`SELECT * FROM gumroad_products WHERE product_code=? ${enabledOnly ? "AND enabled=1" : ""} ORDER BY id`).bind(code).all()).results, "gpForApp");
async function licProduct(env, lic) {
  if (lic.gumroad_product_id) return await gpByGid(env, lic.gumroad_product_id) || null;
  return (await gpForApp(env, lic.product_code, false)).find((x) => x.billing_kind === "lifetime") || null;
}
__name(licProduct, "licProduct");
function classify404(_j) {
  return { state: "not_found" };
}
__name(classify404, "classify404");
async function gVerify(pid, key, kind) {
  try {
    const r = await fetchWithTimeout(GR + "/licenses/verify", { method: "POST", body: new URLSearchParams({ product_id: pid, license_key: key, increment_uses_count: "false" }) });
    if (r.status === 404) return classify404(await r.json().catch(() => null));
    if (!r.ok) return { state: "error", http: r.status };
    return interpret(await r.json(), pid, now(), kind);
  } catch {
    return { state: "error" };
  }
}
__name(gVerify, "gVerify");
function interpret(j, pid, t, kind) {
  if (!j || j.success !== true || !j.purchase) return { state: "invalid" };
  const p = j.purchase;
  if (typeof p.product_id !== "string" || !p.product_id) return { state: "invalid" };
  if (p.product_id !== pid) return { state: "wrong_product" };
  if (p.license_disabled === true || p.disabled === true) return { state: "disabled" };
  const base = { email: p.email || null, phone: cleanCustomerPhone(p.phone || p.phone_number || p.mobile || p.mobile_number) || phoneFromCustomFields(p.custom_fields), sale_id: p.sale_id || p.id || null, created: p.created_at ? Math.floor(Date.parse(p.created_at) / 1e3) : null };
  if (p.refunded === true) return { ...base, state: "refunded" };
  if ((p.chargebacked === true || p.disputed === true) && p.dispute_won !== true) return { ...base, state: "disputed" };
  let exp = null;
  if (kind === "subscription") {
    for (const f of ["subscription_ended_at", "subscription_cancelled_at", "subscription_failed_at"]) {
      if (!p[f]) continue;
      const parsed = Date.parse(p[f]);
      if (!Number.isFinite(parsed)) return { ...base, state: "invalid" };
      const ts = Math.floor(parsed / 1e3);
      if (ts <= t) return { ...base, state: "ended" };
      exp = exp === null ? ts : Math.min(exp, ts);
    }
  }
  return { ...base, state: "ok", expires_at: exp };
}
__name(interpret, "interpret");
var STATUS_OF = { refunded: "refunded", disputed: "disputed", ended: "subscription_ended" };
var CODE_OF = { revoked: "LICENSE_REVOKED", refunded: "LICENSE_REFUNDED", disputed: "LICENSE_DISPUTED", subscription_ended: "SUBSCRIPTION_ENDED" };
async function createGumroadLicense(env, code, key, hash, g, t, saleHint, gp) {
  await env.DB.prepare("INSERT OR IGNORE INTO licenses (license_id,license_type,product_code,license_key_hash,encrypted_gumroad_key,gumroad_sale_id,buyer_email,status,issued_at,expires_at,gumroad_sync_status,last_verified_at,created_at,updated_at,gumroad_product_id,billing_kind,customer_phone) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)").bind(crypto.randomUUID(), "gumroad", code, hash, await encrypt(env, key), g.sale_id || saleHint || null, g.email || null, "active", t, g.expires_at ?? null, "none", t, t, t, gp.gumroad_product_id, gp.billing_kind, g.phone || null).run();
  return env.DB.prepare("SELECT * FROM licenses WHERE license_key_hash=?").bind(hash).first();
}
__name(createGumroadLicense, "createGumroadLicense");
async function applyGumroad(env, lic, g, t, kind) {
  let status = lic.status, reason = lic.revoke_reason, revokedAt = lic.revoked_at, exp = lic.expires_at, unconf = lic.gumroad_unconfirmed_since ?? null, verified = t;
  if (lic.status !== "revoked") {
    if (g.state === "ok") {
      status = "active";
      exp = g.expires_at ?? null;
      unconf = null;
    } else if (STATUS_OF[g.state]) {
      status = STATUS_OF[g.state];
      unconf = null;
    } else if (g.state === "disabled") {
      status = "revoked";
      reason = "gumroad_disabled";
      revokedAt = t;
      unconf = null;
    } else if (g.state === "access_expired") {
      unconf = null;
      if (kind === "subscription") status = "subscription_ended";
      else {
        status = "revoked";
        reason = "gumroad_access_revoked";
        revokedAt = t;
      }
    } else {
      unconf = unconf ?? t;
      verified = lic.last_verified_at;
    }
  }
  await env.DB.prepare("UPDATE licenses SET status=?,expires_at=?,revoke_reason=?,revoked_at=?,last_verified_at=?,gumroad_unconfirmed_since=?,updated_at=? WHERE license_id=?").bind(status, exp, reason, revokedAt, verified, unconf, t, lic.license_id).run();
  return { ...lic, status, expires_at: exp, gumroad_unconfirmed_since: unconf };
}
__name(applyGumroad, "applyGumroad");
async function gDisable(env, lic) {
  if (!env.GUMROAD_ACCESS_TOKEN) return { done: false, error: "GUMROAD_ACCESS_TOKEN is not configured" };
  try {
    const gp = await licProduct(env, lic);
    if (!gp) return { done: false, error: "gumroad_product_unknown" };
    const key = await decrypt(env, lic.encrypted_gumroad_key), pid = gp.gumroad_product_id;
    const r = await fetchWithTimeout(GR + "/licenses/disable", { method: "PUT", body: new URLSearchParams({ access_token: env.GUMROAD_ACCESS_TOKEN, product_id: pid, license_key: key }) });
    const j = await r.json().catch(() => null);
    if (!r.ok || !j || j.success !== true) return { done: false, error: `gumroad_disable_http_${r.status}` };
    const explicitFalse = j.purchase?.license_disabled === false || j.purchase?.disabled === false;
    const confirmed = j.success === true && !explicitFalse;
    if (!confirmed) return { done: false, error: "disable_unconfirmed" };
    await env.DB.prepare("UPDATE licenses SET gumroad_sync_status='completed',updated_at=? WHERE license_id=?").bind(now(), lic.license_id).run();
    return { done: true };
  } catch {
    return { done: false, error: "gumroad_unreachable" };
  }
}
__name(gDisable, "gDisable");
var ALPHA = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789";
function newSerial(code) {
  const r = crypto.getRandomValues(new Uint8Array(24));
  const s = [...r].map((n) => ALPHA[n & 31]).join("");
  return `HMZ-${code}-${s.match(/.{4}/g).join("-")}`;
}
__name(newSerial, "newSerial");
function buildGrant(lic, hash, fp, t, active) {
  const cap = t + GRACE_SECONDS, exp = lic.expires_at ?? null;
  const limit = exp === null ? cap : Math.min(cap, exp);
  return { schema_version: 1, license_id: lic.license_id, product_code: lic.product_code, license_source: lic.license_type, status: "active", license_fingerprint: hash, device_fingerprint: fp, issued_at: t, verified_at: t, reverify_after: limit, offline_grace_until: limit, license_expires_at: exp, device_limit: MAX_DEVICES_PER_LICENSE, active_devices: active };
}
__name(buildGrant, "buildGrant");
var countActive = /* @__PURE__ */ __name(async (env, id) => (await env.DB.prepare("SELECT COUNT(*) c FROM license_devices WHERE license_id=? AND status='active'").bind(id).first()).c, "countActive");
async function licenseOp(env, req, op) {
  if (!await rateLimit(env, req, "lic", 60)) return fail("RATE_LIMITED");
  let b;
  try {
    b = await readJson(req, 8192);
  } catch (e) {
    return fail(e.code || "INVALID_REQUEST");
  }
  if (!b || typeof b !== "object" || Array.isArray(b)) return fail("INVALID_REQUEST");
  const { product_code: pc, license_type: lt, license_key: lk, device_id: did } = b;
  if (typeof pc !== "string" || !CODE_RE.test(pc)) return fail("INVALID_REQUEST");
  if (lt !== "gumroad" && lt !== "manual") return fail("INVALID_LICENSE_TYPE");
  if (typeof lk !== "string" || lk.trim().length < 8 || lk.length > 200 || typeof did !== "string" || !/^[\x21-\x7E]{8,256}$/.test(did)) return fail("INVALID_REQUEST");
  let ver = null;
  if (op !== "deactivate") {
    ver = b.app_version;
    if (typeof ver !== "string" || ver.length > 40 || !SEMVER.test(ver)) return fail("INVALID_REQUEST");
  }
  let dname = null;
  if (b.device_name !== void 0) {
    if (typeof b.device_name !== "string" || b.device_name.length > 80) return fail("INVALID_REQUEST");
    dname = b.device_name || null;
  }
  const key = lk.trim(), hash = await sha256hex(key.toUpperCase()), fp = await sha256hex(did);
  if (!await rateLimit(env, req, "lk", 30, ":" + hash)) return fail("RATE_LIMITED");
  const t = now();
  const prod = await getApp(env, pc);
  if (!prod) return fail("INVALID_REQUEST");
  if (!prod.enabled && op !== "deactivate") return fail("WRONG_PRODUCT");
  let lic = await env.DB.prepare("SELECT * FROM licenses WHERE license_key_hash=?").bind(hash).first();
  if (lic) {
    if (lic.product_code !== pc) return fail("WRONG_PRODUCT");
    if (lic.license_type !== lt) return fail("INVALID_LICENSE");
  }
  if (op === "deactivate") {
    if (!lic) return fail("INVALID_LICENSE");
    const r = await env.DB.prepare("UPDATE license_devices SET status='inactive',deactivated_at=? WHERE license_id=? AND device_fingerprint=? AND status='active'").bind(t, lic.license_id, fp).run();
    if (!r.meta.changes) return fail("DEVICE_NOT_REGISTERED");
    return J({ ok: true, code: "DEVICE_DEACTIVATED", device_limit: MAX_DEVICES_PER_LICENSE, active_devices: await countActive(env, lic.license_id) });
  }
  if (!lic) {
    if (lt === "manual" || op !== "activate") return fail("INVALID_LICENSE");
    let hit = null, sawError = false;
    for (const c of await gpForApp(env, pc, true)) {
      const g0 = await gVerify(c.gumroad_product_id, key, c.billing_kind);
      if (g0.state === "error") {
        sawError = true;
        continue;
      }
      if (g0.state === "ok" || STATUS_OF[g0.state]) {
        hit = { g: g0, gp: c };
        break;
      }
    }
    if (!hit) return sawError ? fail("SERVER_ERROR", 503) : fail("INVALID_LICENSE");
    const { g, gp } = hit;
    if (STATUS_OF[g.state]) return fail(CODE_OF[STATUS_OF[g.state]]);
    const after = +await getSetting(env, "gumroad_accept_after") || 0;
    if (g.created === null || g.created < after) return fail("INVALID_LICENSE");
    lic = await createGumroadLicense(env, pc, key, hash, g, t, null, gp);
  } else if (lt === "gumroad" && lic.status !== "revoked") {
    const gp = await licProduct(env, lic);
    if (!gp) return fail("SERVER_ERROR", 503);
    const kind = lic.billing_kind || gp.billing_kind;
    const g = await gVerify(gp.gumroad_product_id, key, kind);
    if (g.state === "error") return fail("SERVER_ERROR", 503);
    lic = await applyGumroad(env, lic, g, t, kind);
    if (kind === "subscription" && lic.gumroad_unconfirmed_since !== null && lic.gumroad_unconfirmed_since !== void 0 && t - lic.gumroad_unconfirmed_since > GRACE_SECONDS) return fail("SUBSCRIPTION_ENDED");
  }
  if (lic.status !== "active") return fail(CODE_OF[lic.status]);
  if (lic.expires_at !== null && lic.expires_at <= t) return fail("EXPIRED_LICENSE");
  let dev = await env.DB.prepare("SELECT * FROM license_devices WHERE license_id=? AND device_fingerprint=?").bind(lic.license_id, fp).first();
  try {
    if (dev && dev.status === "active") {
      await env.DB.prepare("UPDATE license_devices SET last_seen_at=?,app_version=?,device_name=COALESCE(?,device_name) WHERE device_record_id=?").bind(t, ver, dname, dev.device_record_id).run();
    } else if (op === "check") {
      return fail("DEVICE_NOT_REGISTERED");
    } else if (dev) {
      const r = await env.DB.prepare("UPDATE license_devices SET status='active',deactivated_at=NULL,last_seen_at=?,app_version=?,device_name=COALESCE(?,device_name) WHERE device_record_id=? AND status<>'active' AND (SELECT COUNT(*) FROM license_devices WHERE license_id=? AND status='active') < ?").bind(t, ver, dname, dev.device_record_id, lic.license_id, MAX_DEVICES_PER_LICENSE).run();
      if (!r.meta.changes) return fail("DEVICE_LIMIT_REACHED");
    } else {
      await env.DB.prepare("INSERT INTO license_devices (device_record_id,license_id,device_fingerprint,device_name,app_version,first_activated_at,last_seen_at,status) SELECT ?,?,?,?,?,?,?,'active' WHERE (SELECT COUNT(*) FROM license_devices WHERE license_id=? AND status='active') < ? ON CONFLICT(license_id,device_fingerprint) DO NOTHING").bind(crypto.randomUUID(), lic.license_id, fp, dname, ver, t, t, lic.license_id, MAX_DEVICES_PER_LICENSE).run();
      dev = await env.DB.prepare("SELECT * FROM license_devices WHERE license_id=? AND device_fingerprint=?").bind(lic.license_id, fp).first();
      if (!dev || dev.status !== "active") return fail("DEVICE_LIMIT_REACHED");
    }
  } catch (e) {
    if (String(e && e.message).includes("DEVICE_LIMIT")) return fail("DEVICE_LIMIT_REACHED");
    throw e;
  }
  await env.DB.prepare("UPDATE licenses SET last_verified_at=?,updated_at=? WHERE license_id=?").bind(t, t, lic.license_id).run();
  const grant = buildGrant(lic, hash, fp, t, await countActive(env, lic.license_id));
  return J({ ok: true, code: "LICENSE_ACTIVE", grant, signature_algorithm: "Ed25519", signature: await signObj(env, LIC_PREFIX, grant) });
}
__name(licenseOp, "licenseOp");
async function processGumroadEvent(env, ev) {
  const gp = ev.product_id ? await gpByGid(env, ev.product_id) : null;
  if (!gp) return { status: "rejected", error: "unknown_product" };
  const code = gp.product_code;
  if (!ev.license_key) return { status: "processed", note: "no_license_key" };
  const key = ev.license_key.trim(), hash = await sha256hex(key.toUpperCase()), t = now();
  const lic = await env.DB.prepare("SELECT * FROM licenses WHERE license_key_hash=?").bind(hash).first();
  if (lic && (lic.product_code !== code || lic.gumroad_product_id && lic.gumroad_product_id !== gp.gumroad_product_id)) return { status: "rejected", error: "product_mismatch" };
  if (!lic) {
    const app2 = await getApp(env, code);
    if (!gp.enabled || !app2 || !app2.enabled) return { status: "processed", error: "product_disabled_not_imported" };
  }
  const kind = lic?.billing_kind || gp.billing_kind;
  const g = await gVerify(gp.gumroad_product_id, key, kind);
  if (g.state === "error") return { status: "failed", error: "gumroad_unreachable" };
  let created = false;
  if (!lic) {
    if (g.state === "ok") {
      const after = +await getSetting(env, "gumroad_accept_after") || 0;
      if (g.created === null || g.created < after) return { status: "rejected", error: "purchase_before_launch" };
      await createGumroadLicense(env, code, key, hash, g, t, ev.sale_id, gp);
      created = true;
    } else if (g.state === "wrong_product") return { status: "rejected", error: "product_mismatch" };
    else if (!STATUS_OF[g.state]) return { status: "failed", error: "gumroad_verify_invalid" };
  } else await applyGumroad(env, lic, g, t, kind);
  const phone = g.phone || ev.phone || null;
  if (phone) await env.DB.prepare("UPDATE licenses SET customer_phone=COALESCE(NULLIF(customer_phone,''),?),updated_at=? WHERE license_key_hash=?").bind(phone, t, hash).run();
  const current = await env.DB.prepare("SELECT license_id,buyer_email,customer_phone FROM licenses WHERE license_key_hash=?").bind(hash).first();
  const email = String(g.email || lic?.buyer_email || current?.buyer_email || "").trim().toLowerCase();
  const app = await getApp(env, code);
  if (created && ev.resource_name === "sale") {
    await createAdminNotification(env, { key: `gumroad-purchase:${ev.event_key || ev.sale_id || hash}`, event: "gumroad_purchase", severity: "info", title: "\u0639\u0645\u0644\u064A\u0629 \u0634\u0631\u0627\u0621 Gumroad \u062C\u062F\u064A\u062F\u0629", message: `\u062A\u0645 \u0627\u0644\u062A\u062D\u0642\u0642 \u0645\u0646 \u0639\u0645\u0644\u064A\u0629 \u0634\u0631\u0627\u0621 \u062C\u062F\u064A\u062F\u0629 \u0644\u0644\u062A\u0637\u0628\u064A\u0642 ${code}.`, targetType: "license", targetId: current?.license_id || lic?.license_id || null, details: { product_code: code, application_name: app?.product_name || code, buyer_email: email || null, customer_phone: current?.customer_phone || phone || null, sale_id: ev.sale_id || g.sale_id || null, license_id: current?.license_id || lic?.license_id || null } });
  } else if (lic && ["refund", "dispute", "subscription", "subscription_updated", "subscription_ended", "subscription_restarted", "cancellation", "dispute_won"].includes(ev.resource_name)) {
    const severity = ["refund", "dispute", "subscription_ended", "cancellation"].includes(ev.resource_name) ? "warning" : "info";
    await createAdminNotification(env, { key: `gumroad-status:${ev.event_key || ev.resource_name + ":" + (ev.sale_id || ev.subscription_id || hash)}`, event: "gumroad_status", severity, title: "\u062A\u062D\u062F\u064A\u062B \u062D\u0627\u0644\u0629 \u0639\u0645\u0644\u064A\u0629 Gumroad", message: `\u0648\u0631\u062F \u062D\u062F\u062B ${ev.resource_name} \u0644\u0644\u062A\u0631\u062E\u064A\u0635 \u0627\u0644\u0645\u0631\u062A\u0628\u0637 \u0628\u0627\u0644\u062A\u0637\u0628\u064A\u0642 ${code}.`, targetType: "license", targetId: current?.license_id || lic.license_id, details: { product_code: code, application_name: app?.product_name || code, event_type: ev.resource_name, buyer_email: email || null, customer_phone: current?.customer_phone || phone || null, sale_id: ev.sale_id || g.sale_id || null, license_id: current?.license_id || lic.license_id } });
  }
  return { status: "processed" };
}
__name(processGumroadEvent, "processGumroadEvent");
async function finishEvent(env, id, r) {
  await env.DB.prepare("UPDATE webhook_events SET processing_status=?,processed_at=?,error_message=?,attempts=attempts+1 WHERE event_id=?").bind(r.status, now(), r.error || null, id).run();
}
__name(finishEvent, "finishEvent");
function webhookIdempotencyInput(ev, form) {
  const stableFields = [...form.entries()].filter(([key]) => key !== "retry_count").sort(([ak, av], [bk, bv]) => ak.localeCompare(bk) || av.localeCompare(bv));
  const payload = new URLSearchParams(stableFields).toString();
  return ev.sale_id ? `${ev.resource_name}|sale|${ev.sale_id}|${payload}` : ev.subscription_id ? `${ev.resource_name}|subscription|${ev.subscription_id}|${payload}` : `${ev.resource_name}|payload|${payload}`;
}
__name(webhookIdempotencyInput, "webhookIdempotencyInput");
async function webhook(req, env, secret) {
  if (!env.GUMROAD_WEBHOOK_SECRET || !await safeEq(secret, env.GUMROAD_WEBHOOK_SECRET)) return J({ ok: false, code: "NOT_FOUND" }, 404);
  if (!await rateLimit(env, req, "wh", 120)) return fail("RATE_LIMITED");
  let text;
  try {
    text = await readText(req, 32768);
  } catch (e) {
    return fail(e.code);
  }
  const f = new URLSearchParams(text), s = /* @__PURE__ */ __name((k) => (f.get(k) || "").slice(0, 300), "s");
  const ev = { resource_name: s("resource_name") || "sale", product_id: s("product_id"), license_key: s("license_key"), sale_id: s("sale_id") || s("order_number"), subscription_id: s("subscription_id"), email: s("email"), phone: cleanCustomerPhone(s("phone") || s("phone_number") || s("mobile") || s("mobile_number")) || phoneFromGumroadForm(f) };
  if (f.get("test") === "true") {
    const stableTestFields = [...f.entries()].filter(([key]) => key !== "retry_count").sort(([ak, av], [bk, bv]) => ak.localeCompare(bk) || av.localeCompare(bv));
    const testIdem = await sha256hex("gumroad_test|" + new URLSearchParams(stableTestFields).toString());
    const received = now();
    const testEvent = { test: true, resource_name: ev.resource_name, product_id: ev.product_id || null };
    const inserted = await env.DB.prepare("INSERT OR IGNORE INTO webhook_events (event_id,resource_name,sale_id,product_code,received_at,processed_at,processing_status,error_message,idempotency_key,payload_enc) VALUES (?,?,?,?,?,?,?,?,?,?)").bind(crypto.randomUUID(), ev.resource_name, null, null, received, received, "test_ignored", "gumroad_test_ping_ignored", testIdem, await encrypt(env, JSON.stringify(testEvent))).run();
    return J({ ok: true, test: true, ignored: true, duplicate: !inserted.meta.changes });
  }
  const code = (ev.product_id ? (await gpByGid(env, ev.product_id))?.product_code : null) || null;
  const idem = await sha256hex(webhookIdempotencyInput(ev, f));
  ev.event_key = idem;
  let row = await env.DB.prepare("SELECT * FROM webhook_events WHERE idempotency_key=?").bind(idem).first();
  if (row && row.processing_status !== "failed") return J({ ok: true, duplicate: true });
  const id = row ? row.event_id : crypto.randomUUID();
  if (!row) {
    const ins = await env.DB.prepare("INSERT OR IGNORE INTO webhook_events (event_id,resource_name,sale_id,product_code,received_at,processing_status,idempotency_key,payload_enc) VALUES (?,?,?,?,?,?,?,?)").bind(id, ev.resource_name, ev.sale_id || null, code, now(), "received", idem, await encrypt(env, JSON.stringify(ev))).run();
    if (!ins.meta.changes) return J({ ok: true, duplicate: true });
  }
  let r;
  if (!RESOURCES.includes(ev.resource_name)) r = { status: "rejected", error: "invalid_resource_name" };
  else {
    try {
      r = await processGumroadEvent(env, ev);
    } catch {
      r = { status: "failed", error: "processing_exception" };
    }
  }
  await finishEvent(env, id, r);
  if (r.status === "failed") {
    await createOperationalAlert(env, "gumroad_webhook_failed", "critical", `webhook:${id}`, "A Gumroad webhook event failed processing", { event_id: id, resource_name: ev.resource_name, error_code: r.error || "processing_failed" });
    return fail("SERVER_ERROR", 500);
  }
  if (r.status === "rejected") return fail("INVALID_REQUEST");
  return J({ ok: true });
}
__name(webhook, "webhook");
var cmpVer = /* @__PURE__ */ __name((a, b) => {
  const x = a.split(/[-+]/)[0].split(".").map(Number), y = b.split(/[-+]/)[0].split(".").map(Number);
  for (let i = 0; i < 3; i++) if (x[i] !== y[i]) return x[i] < y[i] ? -1 : 1;
  const pa = a.includes("-"), pb = b.includes("-");
  return pa === pb ? 0 : pa ? -1 : 1;
}, "cmpVer");
var PAY_KEYS = ["price", "bank_name", "bank_account", "instapay", "wallet", "whatsapp", "buy_url"];
var MANIFEST_KEYS = ["product_code", "product_name", "version", "release_date", "minimum_supported_version", "mandatory", "download_url", "sha256", "size_bytes", "notes", "revoked_license_ids", "payment_info", "schema_version", "publish", "draft_id", "channel", "rollout_percentage", "minimum_sdk_version"];
function validateManifest(code, b, appName) {
  const e = [];
  if (!b || typeof b !== "object" || Array.isArray(b)) return { errors: ["body must be an object"] };
  for (const k of Object.keys(b)) if (!MANIFEST_KEYS.includes(k)) e.push(`unknown field: ${k}`);
  if (b.product_code !== void 0 && b.product_code !== code) e.push("product_code does not match endpoint");
  if (b.product_name !== void 0 && b.product_name !== appName) e.push("product_name mismatch");
  if (b.schema_version !== void 0 && b.schema_version !== 1) e.push("schema_version must be 1");
  const semver = /* @__PURE__ */ __name((v) => typeof v === "string" && v.length <= 40 && SEMVER.test(v), "semver");
  if (!semver(b.version)) e.push("version must be semantic version");
  if (!semver(b.minimum_supported_version)) e.push("minimum_supported_version must be semantic version");
  else if (semver(b.version) && cmpVer(b.minimum_supported_version, b.version) > 0) e.push("minimum_supported_version cannot exceed version");
  if (typeof b.release_date !== "string" || !/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$/.test(b.release_date) || !Number.isFinite(Date.parse(b.release_date))) e.push("release_date must be UTC ISO-8601 (YYYY-MM-DDTHH:MM:SSZ)");
  if (typeof b.mandatory !== "boolean") e.push("mandatory must be boolean");
  try {
    const u = new URL(b.download_url);
    if (u.protocol !== "https:" || u.username || u.password || b.download_url.length > 2e3) throw 0;
  } catch {
    e.push("download_url must be a valid https URL");
  }
  if (typeof b.sha256 !== "string" || !/^[0-9a-f]{64}$/.test(b.sha256)) e.push("sha256 must be 64 lowercase hex chars");
  if (!Number.isSafeInteger(b.size_bytes) || b.size_bytes <= 0) e.push("size_bytes must be a positive integer");
  const n = b.notes;
  if (!n || typeof n !== "object" || Array.isArray(n) || typeof n.ar !== "string" || typeof n.en !== "string" || !n.ar.trim() || !n.en.trim() || n.ar.length > 4e3 || n.en.length > 4e3 || Object.keys(n).length !== 2) e.push("notes must be {ar,en} non-empty strings");
  const rv = b.revoked_license_ids === void 0 ? [] : b.revoked_license_ids;
  if (!Array.isArray(rv) || rv.length > 1e3 || !rv.every((x) => typeof x === "string" && UUID.test(x))) e.push("revoked_license_ids must be an array of license UUIDs");
  let pay = null;
  if (b.payment_info !== void 0 && b.payment_info !== null) {
    const p = b.payment_info;
    if (typeof p !== "object" || Array.isArray(p) || Object.keys(p).some((k) => !PAY_KEYS.includes(k)) || Object.values(p).some((v) => typeof v !== "string" || v.length > 300)) e.push("payment_info invalid");
    else if (p.buy_url && !/^https:\/\//.test(p.buy_url)) e.push("payment_info.buy_url must be https");
    else {
      pay = {};
      for (const k of PAY_KEYS) pay[k] = p[k] || "";
    }
  }
  const channel = b.channel === void 0 ? "stable" : b.channel;
  if (!["stable", "beta"].includes(channel)) e.push("channel must be stable or beta");
  const rollout = b.rollout_percentage === void 0 ? 100 : b.rollout_percentage;
  if (!Number.isInteger(rollout) || rollout < 0 || rollout > 100) e.push("rollout_percentage must be an integer from 0 to 100");
  const minimumSdk = b.minimum_sdk_version === void 0 ? "1.0.0" : b.minimum_sdk_version;
  if (!semver(minimumSdk)) e.push("minimum_sdk_version must be semantic version");
  if (e.length) return { errors: e };
  return { data: { version: b.version, release_date: b.release_date, minimum_supported_version: b.minimum_supported_version, minimum_sdk_version: minimumSdk, channel, rollout_percentage: rollout, mandatory: b.mandatory, download_url: b.download_url, sha256: b.sha256, size_bytes: b.size_bytes, notes: { ar: n.ar, en: n.en }, revoked_license_ids: [...new Set(rv)].sort(), payment_info: pay } };
}
__name(validateManifest, "validateManifest");
async function buildManifest(env, code, stored, appName) {
  const r = await env.DB.prepare("SELECT license_id FROM licenses WHERE product_code=? AND status IN ('revoked','refunded') ORDER BY updated_at DESC LIMIT 2000").bind(code).all();
  const ids = [.../* @__PURE__ */ new Set([...stored.revoked_license_ids || [], ...r.results.map((x) => x.license_id)])].sort();
  const m = { schema_version: 1, product_code: code, product_name: appName, version: stored.version, release_date: stored.release_date, minimum_supported_version: stored.minimum_supported_version, mandatory: stored.mandatory, download_url: stored.download_url, sha256: stored.sha256, size_bytes: stored.size_bytes, notes: stored.notes, revoked_license_ids: ids, payment_info: stored.payment_info ?? null };
  const signature = await signObj(env, UPD_PREFIX, m);
  return { ...m, signature_algorithm: "Ed25519", signature };
}
__name(buildManifest, "buildManifest");
async function serveUpdate(env, req, code) {
  if (!await rateLimit(env, req, "upd", 120)) return fail("RATE_LIMITED");
  const app = CODE_RE.test(code) ? await getApp(env, code) : null;
  if (!app || !app.enabled) return fail("UNKNOWN_PRODUCT");
  const row = await env.DB.prepare(`SELECT manifest_json FROM update_manifests WHERE product_code=? AND channel='stable' AND published=1 AND is_current=1 AND revoked_at IS NULL`).bind(code).first();
  if (!row) return J({ ok: false, code: "UPDATE_NOT_PUBLISHED" }, 404);
  const releaseMeta = await env.DB.prepare("SELECT rollout_percentage FROM update_manifests WHERE product_code=? AND channel='stable' AND published=1 AND is_current=1 AND revoked_at IS NULL").bind(code).first();
  if (Number(releaseMeta?.rollout_percentage ?? 100) < 100) return J({ ok: false, code: "UPDATE_ROLLOUT_REQUIRES_V2", message: "This staged release requires the v2 update endpoint." }, 409);
  return J(await buildManifest(env, code, JSON.parse(row.manifest_json), app.product_name), 200, { "cache-control": "public, max-age=60" });
}
__name(serveUpdate, "serveUpdate");
async function serveUpdateV2(env, req, code) {
  if (!await rateLimit(env, req, "upd_v2", 120)) return fail("RATE_LIMITED");
  const app = CODE_RE.test(code) ? await getApp(env, code) : null;
  if (!app || !app.enabled) return fail("UNKNOWN_PRODUCT");
  const url = new URL(req.url), channel = url.searchParams.get("channel") || "stable";
  const deviceId = String(url.searchParams.get("device_id") || req.headers.get("x-hmz-device-id") || "").slice(0, 128);
  const sdkVersion = String(url.searchParams.get("sdk_version") || "").slice(0, 40);
  if (!["stable", "beta"].includes(channel) || !/^[A-Za-z0-9._:-]{12,128}$/.test(deviceId) || !SEMVER.test(sdkVersion)) return fail("INVALID_REQUEST");
  let row = await env.DB.prepare("SELECT * FROM update_manifests WHERE product_code=? AND channel=? AND published=1 AND is_current=1 AND revoked_at IS NULL ORDER BY id DESC LIMIT 1").bind(code, channel).first();
  if (!row && channel === "beta") row = await env.DB.prepare("SELECT * FROM update_manifests WHERE product_code=? AND channel='stable' AND published=1 AND is_current=1 AND revoked_at IS NULL ORDER BY id DESC LIMIT 1").bind(code).first();
  if (!row) return J({ ok: true, update_available: false, reason: "NO_PUBLISHED_UPDATE", channel });
  if (cmpVer(sdkVersion, row.minimum_sdk_version || "1.0.0") < 0) return J({ ok: false, code: "CLIENT_SDK_TOO_OLD", minimum_sdk_version: row.minimum_sdk_version }, 426);
  const pct = Number(row.rollout_percentage ?? 100);
  const digest = new Uint8Array(await crypto.subtle.digest("SHA-256", enc.encode(`${code}|${deviceId}|${row.rollout_salt || ""}`)));
  const cohort = ((digest[0] << 24 >>> 0) + (digest[1] << 16) + (digest[2] << 8) + digest[3]) % 100;
  if (cohort >= pct) return J({ ok: true, update_available: false, reason: "ROLLOUT_PENDING", channel: row.channel, rollout_percentage: pct });
  const stored = JSON.parse(row.manifest_json);
  const revoked = await env.DB.prepare("SELECT license_id FROM licenses WHERE product_code=? AND status IN ('revoked','refunded') ORDER BY updated_at DESC LIMIT 2000").bind(code).all();
  const manifest = { schema_version: 2, product_code: code, product_name: app.product_name, version: stored.version, release_date: stored.release_date, minimum_supported_version: stored.minimum_supported_version, minimum_sdk_version: row.minimum_sdk_version || "1.0.0", mandatory: stored.mandatory, download_url: stored.download_url, sha256: stored.sha256, size_bytes: stored.size_bytes, notes: stored.notes, revoked_license_ids: [.../* @__PURE__ */ new Set([...stored.revoked_license_ids || [], ...revoked.results.map((x) => x.license_id)])].sort(), payment_info: stored.payment_info ?? null, channel: row.channel, rollout_percentage: pct, cohort };
  const signature = await signObj(env, UPD_V2_PREFIX, manifest);
  return J({ ...manifest, signature_algorithm: "Ed25519", signature }, 200, { "cache-control": "public, max-age=60" });
}
__name(serveUpdateV2, "serveUpdateV2");
async function revokeUpdateRelease(env, admin2, code, id) {
  const row = await env.DB.prepare("SELECT id,channel,version FROM update_manifests WHERE id=? AND product_code=? AND published=1").bind(id, code).first();
  if (!row) return fail("NOT_FOUND");
  await env.DB.prepare("UPDATE update_manifests SET revoked_at=?,is_current=0,updated_at=? WHERE id=?").bind(now(), now(), id).run();
  await env.DB.prepare("INSERT INTO update_release_history(product_code,manifest_id,action,actor,details_json,created_at) VALUES(?,?,?,?,?,?)").bind(code, id, "revoked", admin2, JSON.stringify({ channel: row.channel, version: row.version }), now()).run();
  await audit(env, admin2, "update_release_revoked", "update", code, { id, channel: row.channel, version: row.version });
  return J({ ok: true, revoked: true, version: row.version, channel: row.channel });
}
__name(revokeUpdateRelease, "revokeUpdateRelease");
async function promoteUpdateRelease(env, admin2, code, id) {
  const row = await env.DB.prepare("SELECT * FROM update_manifests WHERE id=? AND product_code=? AND published=1 AND channel='beta' AND revoked_at IS NULL").bind(id, code).first();
  if (!row) return fail("NOT_FOUND");
  const t = now(), data = JSON.parse(row.manifest_json);
  data.channel = "stable";
  data.rollout_percentage = 100;
  await env.DB.prepare("UPDATE update_manifests SET is_current=0 WHERE product_code=? AND channel='stable'").bind(code).run();
  const inserted = await env.DB.prepare("INSERT INTO update_manifests(product_code,version,manifest_json,published,published_at,is_current,created_at,updated_at,channel,rollout_percentage,minimum_sdk_version,rollout_salt) VALUES(?,?,?,1,?,1,?,?, 'stable',100,?,?)").bind(code, row.version, JSON.stringify(data), t, t, t, row.minimum_sdk_version || "1.0.0", randomToken(12)).run();
  const newId = inserted.meta.last_row_id;
  await env.DB.prepare("INSERT INTO update_release_history(product_code,manifest_id,action,actor,details_json,created_at) VALUES(?,?,?,?,?,?)").bind(code, newId, "promoted", admin2, JSON.stringify({ from_manifest_id: id, version: row.version }), t).run();
  await audit(env, admin2, "update_promoted", "update", code, { from_manifest_id: id, to_manifest_id: newId, version: row.version });
  return J({ ok: true, manifest_id: newId, version: row.version, channel: "stable" });
}
__name(promoteUpdateRelease, "promoteUpdateRelease");
var jwksCache = null;
async function verifyAccess(req, env) {
  try {
    const tok = req.headers.get("cf-access-jwt-assertion");
    if (!tok || tok.length > 8192 || !env.ACCESS_TEAM_DOMAIN || !env.ACCESS_AUD) return null;
    const parts = tok.split(".");
    if (parts.length !== 3 || parts.some((part) => !part || part.length > 4096)) return null;
    const [h, p, s] = parts;
    const head = JSON.parse(dec.decode(b64uToBytes(h))), pay = JSON.parse(dec.decode(b64uToBytes(p)));
    if (head.alg !== "RS256" || !head.kid) return null;
    const team = String(env.ACCESS_TEAM_DOMAIN).replace(/^https?:\/\//, "");
    if (!jwksCache || jwksCache.team !== team || now() - jwksCache.at > 600 || !jwksCache.keys.some((k) => k.kid === head.kid)) {
      const r = await fetchWithTimeout(`https://${team}/cdn-cgi/access/certs`, {}, 5e3);
      if (!r.ok) return null;
      jwksCache = { team, at: now(), keys: (await r.json()).keys || [] };
    }
    const jwk = jwksCache.keys.find((k) => k.kid === head.kid);
    if (!jwk) return null;
    const key = await crypto.subtle.importKey("jwk", jwk, { name: "RSASSA-PKCS1-v1_5", hash: "SHA-256" }, false, ["verify"]);
    if (!await crypto.subtle.verify("RSASSA-PKCS1-v1_5", key, b64uToBytes(s), enc.encode(h + "." + p))) return null;
    const aud = Array.isArray(pay.aud) ? pay.aud : [pay.aud];
    const t = now();
    if (!aud.includes(env.ACCESS_AUD) || pay.iss !== `https://${team}` || !Number.isFinite(pay.exp) || pay.exp < t || pay.nbf !== void 0 && (!Number.isFinite(pay.nbf) || pay.nbf > t + 60) || pay.iat !== void 0 && (!Number.isFinite(pay.iat) || pay.iat > t + 60)) return null;
    return { email: String(pay.email || pay.common_name || pay.sub || "unknown").slice(0, 120) };
  } catch {
    return null;
  }
}
__name(verifyAccess, "verifyAccess");
var likeEsc = /* @__PURE__ */ __name((s) => "%" + s.replace(/[\\%_]/g, "") + "%", "likeEsc");
var maskFp = /* @__PURE__ */ __name((h) => h.slice(0, 8) + "\u2026", "maskFp");
async function listLicenses(env, url) {
  const w = [], a = [], sp = url.searchParams, t = now();
  if (sp.get("product")) {
    w.push("l.product_code=?");
    a.push(sp.get("product"));
  }
  if (sp.get("source")) {
    w.push("l.license_type=?");
    a.push(sp.get("source"));
  }
  const st = sp.get("status");
  if (st === "active") {
    w.push("l.status='active' AND (l.expires_at IS NULL OR l.expires_at>?)");
    a.push(t);
  } else if (st === "expired") {
    w.push("l.status='active' AND l.expires_at IS NOT NULL AND l.expires_at<=?");
    a.push(t);
  } else if (st === "pending") w.push("l.gumroad_sync_status='pending'");
  else if (["revoked", "refunded", "disputed"].includes(st)) {
    w.push("l.status=?");
    a.push(st);
  }
  if (sp.get("unconfirmed") === "1") w.push("l.gumroad_unconfirmed_since IS NOT NULL");
  const q = (sp.get("q") || "").trim().slice(0, 100);
  if (q) {
    w.push("(l.license_id=? OR l.gumroad_sale_id=? OR l.license_key_hash=? OR l.buyer_email LIKE ? ESCAPE '\\' OR COALESCE(l.customer_phone,m.customer_phone,'') LIKE ? ESCAPE '\\' OR m.customer_label LIKE ? ESCAPE '\\')");
    a.push(q, q, await sha256hex(q.toUpperCase()), likeEsc(q), likeEsc(q), likeEsc(q));
  }
  const r = await env.DB.prepare(`SELECT l.license_id,l.license_type,l.product_code,l.license_key_hash,l.gumroad_sale_id,l.gumroad_product_id,l.billing_kind,l.gumroad_unconfirmed_since,l.buyer_email,l.customer_phone,l.status,l.issued_at,l.expires_at,l.revoked_at,l.gumroad_sync_status,l.last_verified_at,m.customer_label,m.plan,(SELECT COUNT(*) FROM license_devices d WHERE d.license_id=l.license_id AND d.status='active') AS devices FROM licenses l LEFT JOIN manual_license_metadata m ON m.license_id=l.license_id ${w.length ? "WHERE " + w.join(" AND ") : ""} ORDER BY l.created_at DESC LIMIT 200`).bind(...a).all();
  return r.results.map((x) => ({ ...x, license_key_hash: void 0, key_mask: maskFp(x.license_key_hash) }));
}
__name(listLicenses, "listLicenses");
async function issueManual(env, admin2, b) {
  const pc = b.product_code;
  const app = typeof pc === "string" && CODE_RE.test(pc) ? await getApp(env, pc) : null;
  if (!app) return fail("INVALID_REQUEST");
  if (!app.enabled) return fail("INVALID_REQUEST", 400, { detail: "application is disabled" });
  const plan = String(b.plan || "standard").slice(0, 40), label = String(b.customer_label || "").slice(0, 80), notes = String(b.notes || "").slice(0, 500);
  const customerEmail = typeof b.customer_email === "string" ? b.customer_email.trim().toLowerCase() : "";
  const customerPhone = cleanCustomerPhone(b.customer_phone);
  if (b.customer_phone !== void 0 && b.customer_phone !== null && String(b.customer_phone).trim() && !customerPhone) return badRequest(["customer_phone must be a valid phone number"]);
  if (customerEmail && (customerEmail.length > 254 || !EMAIL_RE.test(customerEmail))) return badRequest(["customer_email must be valid"]);
  let exp = null;
  if (b.expires_at !== void 0 && b.expires_at !== null && b.expires_at !== "") {
    exp = typeof b.expires_at === "number" ? b.expires_at : Math.floor(Date.parse(b.expires_at) / 1e3);
    if (!Number.isInteger(exp) || exp <= now()) return fail("INVALID_REQUEST", 400, { detail: "expires_at must be a future date" });
  }
  const serial = newSerial(pc), hash = await sha256hex(serial), encryptedSerial = await encrypt(env, serial), id = crypto.randomUUID(), t = now();
  await env.DB.batch([
    env.DB.prepare("INSERT INTO licenses (license_id,license_type,product_code,license_key_hash,encrypted_manual_serial,status,issued_at,expires_at,gumroad_sync_status,created_at,updated_at,buyer_email,customer_phone) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)").bind(id, "manual", pc, hash, encryptedSerial, "active", t, exp, "none", t, t, customerEmail || null, customerPhone),
    env.DB.prepare("INSERT INTO manual_license_metadata (license_id,customer_label,customer_email,customer_phone,plan,issued_by,notes) VALUES (?,?,?,?,?,?,?)").bind(id, label, customerEmail || null, customerPhone, plan, admin2, notes)
  ]);
  await audit(env, admin2, "manual_license_issued", "license", id, { product_code: pc, plan, expires_at: exp, key_retained_encrypted: true });
  return J({ ok: true, license_id: id, product_code: pc, serial, expires_at: exp, notice: "\u062A\u0645 \u062D\u0641\u0638 \u0627\u0644\u0645\u0641\u062A\u0627\u062D \u0628\u0635\u0648\u0631\u0629 \u0645\u0634\u0641\u0631\u0629\u060C \u0648\u064A\u0645\u0643\u0646 \u0627\u0633\u062A\u0631\u062C\u0627\u0639\u0647 \u0644\u0627\u062D\u0642\u064B\u0627 \u0645\u0646 \u062A\u0628\u0648\u064A\u0628 \u0627\u0644\u062A\u0631\u0627\u062E\u064A\u0635 \u0644\u0644\u0645\u0634\u0631\u0641 \u0627\u0644\u0645\u0635\u0631\u062D \u0644\u0647." }, 201);
}
__name(issueManual, "issueManual");
async function revokeLicense(env, admin2, id, reason) {
  const lic = await env.DB.prepare("SELECT * FROM licenses WHERE license_id=?").bind(id).first();
  if (!lic) return fail("NOT_FOUND");
  const t = now(), isG = lic.license_type === "gumroad";
  if (lic.status !== "revoked") await env.DB.prepare("UPDATE licenses SET status='revoked',revoked_at=?,revoke_reason=?,gumroad_sync_status=?,updated_at=? WHERE license_id=?").bind(t, String(reason || "admin_revoked").slice(0, 200), isG ? "pending" : "none", t, id).run();
  let sync = null;
  if (isG) {
    sync = await gDisable(env, lic);
  }
  await audit(env, admin2, "license_revoked", "license", id, { gumroad_sync: sync ? sync.done ? "completed" : "pending:" + sync.error : "n/a" });
  return J({ ok: true, status: "revoked", gumroad_sync_status: isG ? sync.done ? "completed" : "pending" : "none", gumroad_sync_error: sync && !sync.done ? sync.error : void 0, note: isG ? "Disabling a Gumroad license key does NOT cancel the customer\u2019s membership subscription." : void 0 });
}
__name(revokeLicense, "revokeLicense");
async function licenseDetail(env, id) {
  const lic = await env.DB.prepare("SELECT l.*,m.customer_label,m.customer_name,COALESCE(l.customer_phone,m.customer_phone) AS customer_phone,m.customer_email,m.plan,m.issued_by,m.notes FROM licenses l LEFT JOIN manual_license_metadata m ON m.license_id=l.license_id WHERE l.license_id=?").bind(id).first();
  if (!lic) return fail("NOT_FOUND");
  const devs = await env.DB.prepare("SELECT device_record_id,device_name,app_version,first_activated_at,last_seen_at,status,deactivated_at,device_fingerprint FROM license_devices WHERE license_id=? ORDER BY first_activated_at").bind(id).all();
  const au = await env.DB.prepare("SELECT admin_id,action,timestamp,safe_metadata FROM admin_audit_log WHERE target_id=? ORDER BY id DESC LIMIT 50").bind(id).all();
  const { license_key_hash, encrypted_gumroad_key, encrypted_manual_serial, ...pub } = lic;
  return J({ ok: true, license: { ...pub, key_mask: maskFp(license_key_hash) }, devices: devs.results.map((d) => ({ ...d, device_fingerprint: maskFp(d.device_fingerprint) })), audit: au.results });
}
__name(licenseDetail, "licenseDetail");
async function updateLicenseDetails(env, admin2, id, b) {
  const lic = await env.DB.prepare("SELECT license_id,license_type,expires_at,buyer_email,customer_phone FROM licenses WHERE license_id=?").bind(id).first();
  if (!lic) return fail("NOT_FOUND");
  const allowed = ["customer_label", "customer_name", "customer_phone", "customer_email", "plan", "notes", "expires_at"];
  const errors = [];
  for (const k of Object.keys(b)) if (!allowed.includes(k)) errors.push("unknown field: " + k);
  const meta = {};
  if (b.customer_email !== void 0) {
    const v = typeof b.customer_email === "string" ? b.customer_email.trim().toLowerCase() : "";
    if (lic.license_type !== "manual") errors.push("Gumroad buyer email is managed by Gumroad");
    else if (v && (v.length > 254 || !EMAIL_RE.test(v))) errors.push("customer_email must be a valid email address");
    else meta.customer_email = v || null;
  }
  for (const k of ["customer_label", "customer_name", "customer_phone", "plan", "notes"]) {
    if (b[k] === void 0) continue;
    const max = k === "notes" ? 500 : k === "customer_phone" ? 40 : k === "plan" ? 40 : 120;
    if (b[k] !== null && typeof b[k] !== "string") errors.push(k + " must be text");
    else if (typeof b[k] === "string" && b[k].length > max) errors.push(k + " is too long");
    else meta[k] = trimOrNull(b[k], max);
  }
  let expires = void 0;
  if (b.expires_at !== void 0) {
    if (lic.license_type !== "manual") errors.push("Gumroad expiry is managed by Gumroad and cannot be edited here");
    else if (b.expires_at === null || b.expires_at === "") expires = null;
    else {
      expires = typeof b.expires_at === "number" ? b.expires_at : Math.floor(Date.parse(b.expires_at) / 1e3);
      if (!Number.isInteger(expires) || expires <= now()) errors.push("expires_at must be a future date or null");
    }
  }
  if (errors.length) return badRequest(errors);
  if (!Object.keys(meta).length && expires === void 0) return badRequest(["nothing to update"]);
  const t = now();
  if (Object.keys(meta).length) {
    const existing = await env.DB.prepare("SELECT license_id FROM manual_license_metadata WHERE license_id=?").bind(id).first();
    if (existing) await env.DB.prepare("UPDATE manual_license_metadata SET " + Object.keys(meta).map((k) => k + "=?").join(",") + " WHERE license_id=?").bind(...Object.values(meta), id).run();
    else await env.DB.prepare("INSERT INTO manual_license_metadata (license_id,customer_label,customer_name,customer_phone,plan,notes,customer_email) VALUES (?,?,?,?,?,?,?)").bind(id, meta.customer_label ?? null, meta.customer_name ?? null, meta.customer_phone ?? null, meta.plan ?? null, meta.notes ?? null, meta.customer_email ?? null).run();
    if (meta.customer_phone !== void 0) await env.DB.prepare("UPDATE licenses SET customer_phone=?,updated_at=? WHERE license_id=?").bind(meta.customer_phone, t, id).run();
  }
  if (meta.customer_email !== void 0) {
    const oldEmail = String(lic.buyer_email || "").toLowerCase();
    if (oldEmail && oldEmail !== String(meta.customer_email || "")) await env.DB.prepare("DELETE FROM customer_license_links WHERE license_id=? AND customer_id IN (SELECT customer_id FROM customers WHERE email=?)").bind(id, oldEmail).run();
    await env.DB.prepare("UPDATE licenses SET buyer_email=?,updated_at=? WHERE license_id=? AND license_type='manual'").bind(meta.customer_email, t, id).run();
    await env.DB.prepare("UPDATE manual_subscriptions SET customer_id=(SELECT customer_id FROM customers WHERE email=?),updated_at=? WHERE license_id=?").bind(meta.customer_email, t, id).run();
  }
  if (expires !== void 0) await env.DB.prepare("UPDATE licenses SET expires_at=?,updated_at=? WHERE license_id=?").bind(expires, t, id).run();
  await audit(env, admin2, "license_details_updated", "license", id, { fields: [...Object.keys(meta), ...expires !== void 0 ? ["expires_at"] : []], license_type: lic.license_type });
  return J({ ok: true, license: await env.DB.prepare("SELECT l.license_id,l.license_type,l.product_code,l.buyer_email,COALESCE(l.customer_phone,m.customer_phone) AS customer_phone,l.status,l.issued_at,l.expires_at,m.customer_label,m.customer_name,m.customer_email,m.plan,m.notes FROM licenses l LEFT JOIN manual_license_metadata m ON m.license_id=l.license_id WHERE l.license_id=?").bind(id).first() });
}
__name(updateLicenseDetails, "updateLicenseDetails");
async function revealLicenseKey(env, admin2, id) {
  const lic = await env.DB.prepare("SELECT license_id,license_type,encrypted_manual_serial,encrypted_gumroad_key FROM licenses WHERE license_id=?").bind(id).first();
  if (!lic) return fail("NOT_FOUND");
  let ciphertext = lic.license_type === "gumroad" ? lic.encrypted_gumroad_key : lic.encrypted_manual_serial;
  let source = lic.license_type === "gumroad" ? "gumroad_license_record" : "manual_license_record";
  if (!ciphertext && lic.license_type === "manual") {
    const request = await env.DB.prepare("SELECT issued_serial_enc FROM manual_payment_requests WHERE issued_license_id=? AND status='approved' ORDER BY reviewed_at DESC LIMIT 1").bind(id).first();
    if (request?.issued_serial_enc) {
      ciphertext = request.issued_serial_enc;
      source = "payment_request_record";
    }
  }
  if (!ciphertext) return fail("KEY_NOT_RETRIEVABLE", 409, { detail: "\u0647\u0630\u0627 \u0627\u0644\u062A\u0631\u062E\u064A\u0635 \u0623\u064F\u0635\u062F\u0631 \u0642\u0628\u0644 \u062A\u0641\u0639\u064A\u0644 \u0627\u0644\u062D\u0641\u0638 \u0627\u0644\u0645\u0634\u0641\u0631 \u0644\u0644\u0645\u0641\u062A\u0627\u062D\u060C \u0648\u0644\u0645 \u062A\u0648\u062C\u062F \u0646\u0633\u062E\u0629 \u0642\u0627\u0628\u0644\u0629 \u0644\u0644\u0627\u0633\u062A\u0631\u062C\u0627\u0639. \u0642\u064A\u0645\u0629 \u0627\u0644\u062A\u062C\u0632\u0626\u0629 \u0648\u062D\u062F\u0647\u0627 \u0644\u0627 \u062A\u0633\u0645\u062D \u0628\u0627\u0633\u062A\u0639\u0627\u062F\u0629 \u0627\u0644\u0645\u0641\u062A\u0627\u062D \u0627\u0644\u0623\u0635\u0644\u064A." });
  let key;
  try {
    key = await decrypt(env, ciphertext);
  } catch {
    return fail("KEY_DECRYPTION_FAILED", 500);
  }
  await audit(env, admin2, "license_key_revealed", "license", id, { license_type: lic.license_type, source });
  return J({ ok: true, license_id: id, license_type: lic.license_type, serial: key });
}
__name(revealLicenseKey, "revealLicenseKey");
async function diagnostics(env, origin) {
  const d = { ok: true, checked_at: now() };
  try {
    await env.DB.prepare("SELECT 1").first();
    d.d1 = "connected";
  } catch {
    d.d1 = "error";
  }
  d.secrets = Object.fromEntries(["GUMROAD_ACCESS_TOKEN", "GUMROAD_WEBHOOK_SECRET", "HMZ_LICENSE_ENCRYPTION_KEY", "HMZ_ED25519_PRIVATE_KEY_B64"].map((k) => [k, env[k] ? "configured" : "missing"]));
  d.access = { ACCESS_TEAM_DOMAIN: env.ACCESS_TEAM_DOMAIN ? "configured" : "missing", ACCESS_AUD: env.ACCESS_AUD ? "configured" : "missing" };
  d.notifications = { customer_email_delivery: "disabled", admin_delivery: "dashboard_only", unread: (await env.DB.prepare("SELECT COUNT(*) c FROM admin_notifications WHERE status='unread'").first()).c, legacy_email_outbox_pending: (await env.DB.prepare("SELECT COUNT(*) c FROM notification_outbox WHERE status IN ('queued','retry','sending')").first()).c, legacy_email_outbox_dead: (await env.DB.prepare("SELECT COUNT(*) c FROM notification_outbox WHERE status='dead'").first()).c };
  d.manual_subscriptions = { total: (await env.DB.prepare("SELECT COUNT(*) c FROM manual_subscriptions").first()).c, due: (await env.DB.prepare("SELECT COUNT(*) c FROM manual_subscriptions WHERE status IN ('renewal_due','grace','past_due')").first()).c };
  d.backups = { enabled: String(env.BACKUP_ENABLED || "").toLowerCase() === "true", last: await env.DB.prepare("SELECT created_at,status,size_bytes FROM backup_inventory ORDER BY created_at DESC LIMIT 1").first() };
  try {
    const apps = (await env.DB.prepare("SELECT COUNT(*) c FROM products").first()).c, gps = (await env.DB.prepare("SELECT COUNT(*) c FROM gumroad_products").first()).c;
    const orphan = (await env.DB.prepare("SELECT COUNT(*) c FROM licenses l WHERE l.license_type='gumroad' AND (l.gumroad_product_id IS NULL OR NOT EXISTS (SELECT 1 FROM gumroad_products g WHERE g.gumroad_product_id=l.gumroad_product_id))").first()).c;
    d.catalog = { applications: apps, gumroad_products: gps, licenses_without_known_product: orphan };
    d.product_registry = orphan === 0 && gps > 0 ? "ok" : "mismatch";
  } catch {
    d.product_registry = "error";
  }
  try {
    d.signing = { ed25519: "available", public_key_b64: await publicKeyB64(env) };
  } catch {
    d.signing = { ed25519: "unavailable" };
  }
  try {
    const probe = await env.DB.prepare("SELECT gumroad_product_id FROM gumroad_products ORDER BY id LIMIT 1").first();
    if (!probe) d.gumroad_api = "no_products_configured";
    else {
      const r = await fetchWithTimeout(GR + "/licenses/verify", { method: "POST", body: new URLSearchParams({ product_id: probe.gumroad_product_id, license_key: "HMZ-DIAGNOSTIC-PROBE", increment_uses_count: "false" }) });
      d.gumroad_api = r.status < 500 && r.status !== 429 ? "reachable" : "error";
    }
  } catch {
    d.gumroad_api = "unreachable";
  }
  if (env.GUMROAD_ACCESS_TOKEN) {
    d.webhook_subscriptions = {};
    for (const res of RESOURCES) {
      try {
        const r = await fetchWithTimeout(`${GR}/resource_subscriptions?` + new URLSearchParams({ access_token: env.GUMROAD_ACCESS_TOKEN, resource_name: res }), {}, 8e3);
        const j = await r.json().catch(() => null);
        const list = Array.isArray(j?.resource_subscriptions) ? j.resource_subscriptions : [];
        const expected = `${origin}/api/v1/webhooks/gumroad/${env.GUMROAD_WEBHOOK_SECRET}`;
        d.webhook_subscriptions[res] = r.ok && j?.success === true ? list.some((x) => x && (!x.resource_name || x.resource_name === res) && x.post_url === expected) ? "registered" : list.length ? "wrong_url" : "not_registered" : "unknown";
      } catch {
        d.webhook_subscriptions[res] = "unknown";
      }
    }
  } else d.webhook_subscriptions = "unknown (GUMROAD_ACCESS_TOKEN missing)";
  d.unconfirmed_gumroad_licenses = (await env.DB.prepare("SELECT COUNT(*) c FROM licenses WHERE gumroad_unconfirmed_since IS NOT NULL").first()).c;
  d.pending_gumroad_sync = (await env.DB.prepare("SELECT COUNT(*) c FROM licenses WHERE gumroad_sync_status='pending'").first()).c;
  d.published_manifests = (await env.DB.prepare("SELECT product_code,version,channel,published_at FROM update_manifests WHERE published=1 AND is_current=1").all()).results;
  const ev = /* @__PURE__ */ __name(async (w) => await env.DB.prepare(`SELECT event_id,resource_name,processing_status,received_at,processed_at,error_message FROM webhook_events ${w} ORDER BY received_at DESC LIMIT 1`).first() || null, "ev");
  d.webhook = { last_received: await ev(""), last_processed: await ev("WHERE processing_status='processed'"), failed: (await env.DB.prepare("SELECT COUNT(*) c FROM webhook_events WHERE processing_status='failed'").first()).c, secret_url: "hidden" };
  return J(d);
}
__name(diagnostics, "diagnostics");
async function registerSubscriptions(env, origin) {
  if (!env.GUMROAD_ACCESS_TOKEN || !env.GUMROAD_WEBHOOK_SECRET) return J({ ok: false, code: "SERVER_ERROR", message: "GUMROAD_ACCESS_TOKEN and GUMROAD_WEBHOOK_SECRET must be configured first." }, 409);
  const post_url = `${origin}/api/v1/webhooks/gumroad/${env.GUMROAD_WEBHOOK_SECRET}`, out = {};
  const readResource = /* @__PURE__ */ __name(async (resource) => {
    const qs = new URLSearchParams({ access_token: env.GUMROAD_ACCESS_TOKEN, resource_name: resource });
    const r = await fetchWithTimeout(`${GR}/resource_subscriptions?${qs}`, {}, 8e3);
    const j = await r.json().catch(() => null);
    if (!r.ok || j?.success !== true || !Array.isArray(j.resource_subscriptions)) throw new Error("subscription_list_unavailable");
    return j.resource_subscriptions;
  }, "readResource");
  for (const res of RESOURCES) {
    try {
      const before = await readResource(res);
      const current = before.find((x) => x && (!x.resource_name || x.resource_name === res) && typeof x.post_url === "string" && x.post_url === post_url);
      if (current) {
        out[res] = "already_registered";
        continue;
      }
      const put = await fetchWithTimeout(GR + "/resource_subscriptions", { method: "PUT", body: new URLSearchParams({ access_token: env.GUMROAD_ACCESS_TOKEN, resource_name: res, post_url }) });
      const pj = await put.json().catch(() => null);
      if (!put.ok || pj?.success !== true) {
        out[res] = `failed_http_${put.status}`;
        continue;
      }
      const after = await readResource(res);
      out[res] = after.some((x) => x && (!x.resource_name || x.resource_name === res) && x.post_url === post_url) ? "registered" : "verification_failed";
    } catch {
      out[res] = "failed_or_unverified";
    }
  }
  return J({ ok: Object.values(out).every((v) => v === "registered" || v === "already_registered"), subscriptions: out });
}
__name(registerSubscriptions, "registerSubscriptions");
async function adminUpdates(env, admin2, m, code, b, tail) {
  const app = await getApp(env, code);
  if (!app) return fail("UNKNOWN_PRODUCT");
  const t = now();
  if (tail === "rollback" && m === "POST") {
    const channel = b.channel === "beta" ? "beta" : "stable";
    const cur = await env.DB.prepare("SELECT id FROM update_manifests WHERE product_code=? AND channel=? AND is_current=1").bind(code, channel).first();
    if (!cur) return fail("UPDATE_NOT_PUBLISHED");
    const prev = await env.DB.prepare("SELECT id,version FROM update_manifests WHERE product_code=? AND channel=? AND published=1 AND revoked_at IS NULL AND id<? ORDER BY id DESC LIMIT 1").bind(code, channel, cur.id).first();
    if (!prev) return J({ ok: false, code: "NOT_FOUND", message: "No previous manifest to roll back to." }, 409);
    await env.DB.batch([env.DB.prepare("UPDATE update_manifests SET is_current=0 WHERE product_code=? AND channel=?").bind(code, channel), env.DB.prepare("UPDATE update_manifests SET is_current=1,updated_at=? WHERE id=?").bind(t, prev.id)]);
    await env.DB.prepare("INSERT INTO update_release_history(product_code,manifest_id,action,actor,details_json,created_at) VALUES(?,?,?,?,?,?)").bind(code, prev.id, "rollback", admin2, JSON.stringify({ channel, to_version: prev.version }), t).run();
    await audit(env, admin2, "update_rollback", "update", code, { channel, to_version: prev.version });
    return J({ ok: true, version: prev.version });
  }
  if (m === "GET") {
    const r = await env.DB.prepare("SELECT id,version,published,is_current,published_at,created_at,manifest_json,channel,rollout_percentage,minimum_sdk_version,revoked_at FROM update_manifests WHERE product_code=? ORDER BY id DESC LIMIT 50").bind(code).all();
    return J({ ok: true, product_code: code, manifests: r.results.map((x) => ({ ...x, manifest: JSON.parse(x.manifest_json), manifest_json: void 0 })) });
  }
  if (m !== "POST") return fail("NOT_FOUND");
  let row = null;
  if (b.draft_id !== void 0 && b.draft_id !== null) {
    row = await env.DB.prepare("SELECT * FROM update_manifests WHERE id=? AND product_code=?").bind(b.draft_id, code).first();
    if (!row) return fail("NOT_FOUND");
  }
  const input = { ...b };
  delete input.draft_id;
  delete input.publish;
  const v = validateManifest(code, input, app.product_name);
  if (v.errors) return J({ ok: false, code: "INVALID_REQUEST", message: "Manifest validation failed.", errors: v.errors }, 400);
  const data = v.data;
  const publish = b.publish === true;
  const editDraft = row && !row.published;
  if (publish) await env.DB.prepare("UPDATE update_manifests SET is_current=0 WHERE product_code=? AND channel=?").bind(code, data.channel).run();
  let id = null;
  if (editDraft) {
    id = row.id;
    await env.DB.prepare("UPDATE update_manifests SET version=?,manifest_json=?,published=?,published_at=?,is_current=?,updated_at=?,channel=?,rollout_percentage=?,minimum_sdk_version=?,rollout_salt=? WHERE id=?").bind(data.version, JSON.stringify(data), publish ? 1 : 0, publish ? t : row.published_at, publish ? 1 : row.is_current, t, data.channel, data.rollout_percentage, data.minimum_sdk_version, randomToken(12), row.id).run();
  } else {
    id = (await env.DB.prepare("INSERT INTO update_manifests (product_code,version,manifest_json,published,published_at,is_current,created_at,updated_at,channel,rollout_percentage,minimum_sdk_version,rollout_salt) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)").bind(code, data.version, JSON.stringify(data), publish ? 1 : 0, publish ? t : null, publish ? 1 : 0, t, t, data.channel, data.rollout_percentage, data.minimum_sdk_version, randomToken(12)).run()).meta.last_row_id;
  }
  if (publish) await env.DB.prepare("INSERT INTO update_release_history(product_code,manifest_id,action,actor,details_json,created_at) VALUES(?,?,?,?,?,?)").bind(code, id, "published", admin2, JSON.stringify({ channel: data.channel, rollout_percentage: data.rollout_percentage }), t).run();
  await audit(env, admin2, publish ? "update_published" : "update_draft_saved", "update", code, { version: data.version, channel: data.channel, rollout_percentage: data.rollout_percentage });
  return J({ ok: true, id, published: publish, version: data.version });
}
__name(adminUpdates, "adminUpdates");
var trimOrNull = /* @__PURE__ */ __name((v, max) => typeof v === "string" && v.trim() ? v.trim().slice(0, max) : null, "trimOrNull");
var APP_FIELDS = ["product_name", "description", "homepage_url", "enabled"];
var GP_FIELDS = ["label", "enabled", "gumroad_product_id", "billing_kind", "purchase_url", "purchase_price_amount", "purchase_currency", "purchase_options", "sort_order"];
function badRequest(errors) {
  return J({ ok: false, code: "INVALID_REQUEST", message: ERR.INVALID_REQUEST[1], errors }, 400);
}
__name(badRequest, "badRequest");
var isUniqueErr = /* @__PURE__ */ __name((e) => /UNIQUE|constraint/i.test(String(e && e.message)), "isUniqueErr");
var inUseErr = /* @__PURE__ */ __name((e) => /APP_IN_USE|PRODUCT_IN_USE|APP_CODE_IMMUTABLE/.test(String(e && e.message)), "inUseErr");
var parseJsonArray = /* @__PURE__ */ __name((raw) => {
  try {
    const v = JSON.parse(raw || "[]");
    return Array.isArray(v) ? v : [];
  } catch {
    return [];
  }
}, "parseJsonArray");
function gumroadCheckoutUrl(value) {
  if (typeof value !== "string" || value.length > 500) return false;
  try {
    const u = new URL(value);
    return u.protocol === "https:" && !u.username && !u.password && !u.hash && (u.hostname === "gumroad.com" || u.hostname.endsWith(".gumroad.com"));
  } catch {
    return false;
  }
}
__name(gumroadCheckoutUrl, "gumroadCheckoutUrl");
function validateGumroadPurchaseOptions(value, billingKind) {
  const errors = [], out = [];
  if (value === void 0 || value === null) value = [];
  if (!Array.isArray(value) || value.length > 8) return { errors: ["purchase_options must be an array with at most 8 entries"] };
  if (billingKind === "lifetime" && value.length) errors.push("lifetime products cannot have recurring purchase_options");
  const seen = /* @__PURE__ */ new Set();
  for (const [i, item] of value.entries()) {
    if (!item || typeof item !== "object" || Array.isArray(item)) {
      errors.push(`purchase_options[${i}] must be an object`);
      continue;
    }
    for (const k of Object.keys(item)) if (!["period", "label", "checkout_url", "price_amount", "currency", "enabled", "sort_order"].includes(k)) errors.push(`purchase_options[${i}] has unknown field ${k}`);
    const period = item.period;
    if (!Object.hasOwn(GUMROAD_PERIOD_MONTHS, period)) errors.push(`purchase_options[${i}].period is unsupported`);
    if (seen.has(period)) errors.push(`purchase_options contains duplicate period ${period}`);
    seen.add(period);
    if (typeof item.label !== "string" || !item.label.trim() || item.label.length > 60) errors.push(`purchase_options[${i}].label must be 1-60 characters`);
    if (!gumroadCheckoutUrl(item.checkout_url)) errors.push(`purchase_options[${i}].checkout_url must be an HTTPS Gumroad URL`);
    const price = item.price_amount === void 0 || item.price_amount === null || item.price_amount === "" ? null : String(item.price_amount);
    if (price !== null && (!/^(?:0|[1-9]\d{0,8})(?:\.\d{1,2})?$/.test(price) || Number(price) < 0)) errors.push(`purchase_options[${i}].price_amount must be a non-negative amount with up to 2 decimals`);
    const currency = item.currency === void 0 || item.currency === null || item.currency === "" ? null : String(item.currency).toUpperCase();
    if (currency !== null && !/^[A-Z]{3}$/.test(currency)) errors.push(`purchase_options[${i}].currency must be a 3-letter currency code`);
    if (item.enabled !== void 0 && typeof item.enabled !== "boolean") errors.push(`purchase_options[${i}].enabled must be boolean`);
    const sort = item.sort_order === void 0 ? i : item.sort_order;
    if (!Number.isInteger(sort) || sort < 0 || sort > 1e4) errors.push(`purchase_options[${i}].sort_order must be an integer from 0 to 10000`);
    out.push({ period, label: typeof item.label === "string" ? item.label.trim() : "", checkout_url: item.checkout_url, price_amount: price, currency, enabled: item.enabled !== false, sort_order: sort, duration_months: GUMROAD_PERIOD_MONTHS[period] || null });
  }
  return errors.length ? { errors } : { data: out.sort((a, b) => a.sort_order - b.sort_order) };
}
__name(validateGumroadPurchaseOptions, "validateGumroadPurchaseOptions");
function checkApp(b, creating) {
  const e = [], out = {};
  for (const k of Object.keys(b)) if (!(creating ? ["product_code", ...APP_FIELDS] : APP_FIELDS).includes(k)) e.push(k === "product_code" ? "product_code is permanent and cannot be changed" : `unknown field: ${k}`);
  if (creating && !(typeof b.product_code === "string" && CODE_RE.test(b.product_code))) e.push("product_code must be 2-12 chars: A-Z and 0-9, starting with a letter");
  if (b.product_name !== void 0 || creating) {
    const n = trimOrNull(b.product_name, 80);
    if (!n) e.push("product_name is required (max 80 chars)");
    else out.product_name = n;
  }
  if (b.description !== void 0) {
    if (b.description !== null && typeof b.description !== "string") e.push("description must be text");
    else out.description = trimOrNull(b.description, 1e3);
  }
  if (b.homepage_url !== void 0) {
    if (b.homepage_url === null || b.homepage_url === "") out.homepage_url = null;
    else {
      try {
        const u = new URL(b.homepage_url);
        if (u.protocol !== "https:" || u.username || u.password || b.homepage_url.length > 300) throw 0;
        out.homepage_url = b.homepage_url;
      } catch {
        e.push("homepage_url must be a valid https URL");
      }
    }
  }
  if (b.enabled !== void 0) {
    if (typeof b.enabled !== "boolean") e.push("enabled must be boolean");
    else out.enabled = b.enabled ? 1 : 0;
  }
  return e.length ? { errors: e } : { data: out };
}
__name(checkApp, "checkApp");
var APP_SELECT = `SELECT p.product_code,p.product_name,p.description,p.homepage_url,p.enabled,p.created_at,p.updated_at,
 (SELECT COUNT(*) FROM gumroad_products g WHERE g.product_code=p.product_code) AS gumroad_products,
 (SELECT COUNT(*) FROM licenses l WHERE l.product_code=p.product_code) AS licenses,
 (SELECT COUNT(*) FROM licenses l WHERE l.product_code=p.product_code AND l.status='active' AND (l.expires_at IS NULL OR l.expires_at>?)) AS active_licenses,
 (SELECT COUNT(*) FROM license_devices d JOIN licenses l ON l.license_id=d.license_id WHERE l.product_code=p.product_code AND d.status='active') AS active_devices,
 (SELECT u.version FROM update_manifests u WHERE u.product_code=p.product_code AND u.channel='stable' AND u.published=1 AND u.is_current=1) AS current_version
 FROM products p`;
var pubApp = /* @__PURE__ */ __name((x) => ({ ...x, enabled: !!x.enabled }), "pubApp");
var pubGp = /* @__PURE__ */ __name((x) => ({ ...x, enabled: !!x.enabled, purchase_options: parseJsonArray(x.purchase_options_json), purchase_options_json: void 0 }), "pubGp");
var GP_SELECT = "SELECT g.id,g.product_code,g.gumroad_product_id,g.billing_kind,g.label,g.enabled,g.purchase_url,g.purchase_price_amount,g.purchase_currency,g.purchase_options_json,g.sort_order,g.created_at,g.updated_at,(SELECT COUNT(*) FROM licenses l WHERE l.gumroad_product_id=g.gumroad_product_id) AS licenses FROM gumroad_products g";
async function adminApps(env, admin2, m, p, b) {
  let x;
  if (p === "/apps" && m === "GET") return J({ ok: true, apps: (await env.DB.prepare(APP_SELECT + " ORDER BY p.created_at, p.product_code").bind(now()).all()).results.map(pubApp) });
  if (p === "/apps" && m === "POST") {
    const v = checkApp(b, true);
    if (v.errors) return badRequest(v.errors);
    const code = b.product_code, t = now();
    if (await getApp(env, code)) return fail("CONFLICT", 409, { detail: "an application with this product_code already exists" });
    try {
      await env.DB.prepare("INSERT INTO products (product_code,product_name,gumroad_product_id,enabled,created_at,updated_at,description,homepage_url) VALUES (?,?,?,?,?,?,?,?)").bind(code, v.data.product_name, "app-only:" + code, v.data.enabled ?? 1, t, t, v.data.description ?? null, v.data.homepage_url ?? null).run();
      await env.DB.prepare("INSERT INTO manual_payment_methods (product_code,method_code,display_name,provider_name,recipient_name,account_identifier,instructions,currency,enabled,sort_order,created_at,updated_at) SELECT ?,method_code,display_name,provider_name,recipient_name,account_identifier,instructions,currency,enabled,sort_order,?,? FROM shared_payment_methods WHERE 1 ON CONFLICT(product_code,method_code) DO UPDATE SET display_name=excluded.display_name,provider_name=excluded.provider_name,recipient_name=excluded.recipient_name,account_identifier=excluded.account_identifier,instructions=excluded.instructions,currency=excluded.currency,enabled=excluded.enabled,sort_order=excluded.sort_order,updated_at=excluded.updated_at").bind(code, t, t).run();
      await env.DB.prepare("INSERT OR IGNORE INTO app_configs (product_code,config_json,config_version,created_at,updated_at) VALUES (?,?,?,?,?)").bind(code, JSON.stringify(DEFAULT_APP_CONFIG), 1, t, t).run();
    } catch (e) {
      if (isUniqueErr(e)) return fail("CONFLICT", 409);
      throw e;
    }
    await audit(env, admin2, "app_created", "app", code, { product_name: v.data.product_name });
    return J({ ok: true, app: pubApp(await env.DB.prepare(APP_SELECT + " WHERE p.product_code=?").bind(now(), code).first()) }, 201);
  }
  if (x = /^\/apps\/([A-Z][A-Z0-9]{1,11})$/.exec(p)) {
    const code = x[1], app = await getApp(env, code);
    if (!app) return fail("UNKNOWN_PRODUCT");
    if (m === "GET") {
      const row = await env.DB.prepare(APP_SELECT + " WHERE p.product_code=?").bind(now(), code).first();
      const gps = (await env.DB.prepare(GP_SELECT + " WHERE g.product_code=? ORDER BY g.sort_order, g.id").bind(code).all()).results;
      const man = (await env.DB.prepare("SELECT id,version,published,is_current,published_at,created_at FROM update_manifests WHERE product_code=? ORDER BY id DESC LIMIT 20").bind(code).all()).results;
      return J({ ok: true, app: pubApp(row), gumroad_products: gps.map(pubGp), manifests: man });
    }
    if (m === "POST") {
      const v = checkApp(b, false);
      if (v.errors) return badRequest(v.errors);
      const keys = Object.keys(v.data);
      if (!keys.length) return badRequest(["nothing to update"]);
      const t = now();
      await env.DB.prepare(`UPDATE products SET ${keys.map((k) => k + "=?").join(",")},updated_at=? WHERE product_code=?`).bind(...keys.map((k) => v.data[k]), t, code).run();
      await audit(env, admin2, v.data.enabled === 0 ? "app_disabled" : v.data.enabled === 1 && !app.enabled ? "app_enabled" : "app_updated", "app", code, { fields: keys });
      return J({ ok: true, app: pubApp(await env.DB.prepare(APP_SELECT + " WHERE p.product_code=?").bind(now(), code).first()) });
    }
  }
  if (p === "/gumroad-products" && m === "GET") return J({ ok: true, gumroad_products: (await env.DB.prepare(GP_SELECT + " ORDER BY g.product_code, g.sort_order, g.id").all()).results.map(pubGp) });
  if (p === "/gumroad-products" && m === "POST") {
    const e = [];
    for (const k of Object.keys(b)) if (!["product_code", ...GP_FIELDS].includes(k)) e.push(`unknown field: ${k}`);
    if (!(typeof b.product_code === "string" && CODE_RE.test(b.product_code))) e.push("product_code is required");
    if (!(typeof b.gumroad_product_id === "string" && GID_RE.test(b.gumroad_product_id))) e.push("gumroad_product_id is invalid");
    if (b.billing_kind !== "lifetime") e.push("Gumroad checkout products must be Lifetime one-time purchases; use manual payment plans for subscriptions");
    if (b.enabled !== void 0 && typeof b.enabled !== "boolean") e.push("enabled must be boolean");
    if (b.label !== void 0 && b.label !== null && typeof b.label !== "string") e.push("label must be text");
    if (b.purchase_url !== void 0 && b.purchase_url !== null && b.purchase_url !== "" && !gumroadCheckoutUrl(b.purchase_url)) e.push("purchase_url must be an HTTPS Gumroad URL");
    const purchasePrice = b.purchase_price_amount === void 0 || b.purchase_price_amount === null || b.purchase_price_amount === "" ? null : String(b.purchase_price_amount);
    if (purchasePrice !== null && (!/^(?:0|[1-9]\d{0,8})(?:\.\d{1,2})?$/.test(purchasePrice) || Number(purchasePrice) <= 0)) e.push("purchase_price_amount must be a positive amount with up to 2 decimals");
    const purchaseCurrency = b.purchase_currency === void 0 || b.purchase_currency === null || b.purchase_currency === "" ? null : String(b.purchase_currency).toUpperCase();
    if (purchaseCurrency !== null && !/^[A-Z]{3}$/.test(purchaseCurrency)) e.push("purchase_currency must be a 3-letter currency code");
    if (purchasePrice !== null && !purchaseCurrency) e.push("purchase_currency is required when purchase_price_amount is set");
    const po = validateGumroadPurchaseOptions(b.purchase_options, b.billing_kind);
    if (po.errors) e.push(...po.errors);
    if (b.sort_order !== void 0 && (!Number.isInteger(b.sort_order) || b.sort_order < 0 || b.sort_order > 1e4)) e.push("sort_order must be an integer from 0 to 10000");
    if (e.length) return badRequest(e);
    const app = await getApp(env, b.product_code);
    if (!app) return fail("UNKNOWN_PRODUCT");
    if (await gpByGid(env, b.gumroad_product_id)) return fail("CONFLICT", 409, { detail: "this Gumroad product id is already registered" });
    const t = now();
    try {
      const r = await env.DB.prepare("INSERT INTO gumroad_products (product_code,gumroad_product_id,billing_kind,label,enabled,purchase_url,purchase_price_amount,purchase_currency,purchase_options_json,sort_order,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)").bind(b.product_code, b.gumroad_product_id, b.billing_kind, trimOrNull(b.label, 80), b.enabled === false ? 0 : 1, trimOrNull(b.purchase_url, 500), purchasePrice, purchaseCurrency, JSON.stringify(po.data || []), b.sort_order ?? 0, t, t).run();
      await audit(env, admin2, "gumroad_product_created", "gumroad_product", String(r.meta.last_row_id), { product_code: b.product_code, billing_kind: b.billing_kind });
      return J({ ok: true, gumroad_product: pubGp(await env.DB.prepare(GP_SELECT + " WHERE g.id=?").bind(r.meta.last_row_id).first()) }, 201);
    } catch (err) {
      if (isUniqueErr(err)) return fail("CONFLICT", 409);
      throw err;
    }
  }
  if ((x = /^\/gumroad-products\/(\d{1,12})$/.exec(p)) && m === "POST") {
    const id = +x[1], gp = await env.DB.prepare(GP_SELECT + " WHERE g.id=?").bind(id).first();
    if (!gp) return fail("NOT_FOUND");
    const e = [], out = {};
    for (const k of Object.keys(b)) if (!GP_FIELDS.includes(k)) e.push(k === "product_code" ? "product_code cannot be changed" : `unknown field: ${k}`);
    if (b.label !== void 0) {
      if (b.label !== null && typeof b.label !== "string") e.push("label must be text");
      else out.label = trimOrNull(b.label, 80);
    }
    if (b.enabled !== void 0) {
      if (typeof b.enabled !== "boolean") e.push("enabled must be boolean");
      else out.enabled = b.enabled ? 1 : 0;
    }
    if (b.billing_kind !== void 0 && b.billing_kind !== gp.billing_kind) {
      if (b.billing_kind !== "lifetime") e.push("New Gumroad subscription products are disabled; subscriptions must use manual payment plans");
      else out.billing_kind = b.billing_kind;
    }
    const targetKind = out.billing_kind || gp.billing_kind;
    if (b.purchase_url !== void 0) {
      if (b.purchase_url !== null && b.purchase_url !== "" && !gumroadCheckoutUrl(b.purchase_url)) e.push("purchase_url must be an HTTPS Gumroad URL");
      else out.purchase_url = trimOrNull(b.purchase_url, 500);
    }
    if (b.purchase_price_amount !== void 0) {
      const v = b.purchase_price_amount === null || b.purchase_price_amount === "" ? null : String(b.purchase_price_amount);
      if (v !== null && (!/^(?:0|[1-9]\d{0,8})(?:\.\d{1,2})?$/.test(v) || Number(v) <= 0)) e.push("purchase_price_amount must be a positive amount with up to 2 decimals");
      else out.purchase_price_amount = v;
    }
    if (b.purchase_currency !== void 0) {
      const v = b.purchase_currency === null || b.purchase_currency === "" ? null : String(b.purchase_currency).toUpperCase();
      if (v !== null && !/^[A-Z]{3}$/.test(v)) e.push("purchase_currency must be a 3-letter currency code");
      else out.purchase_currency = v;
    }
    if ((out.purchase_price_amount || gp.purchase_price_amount) && !(out.purchase_currency || gp.purchase_currency)) e.push("purchase_currency is required when purchase_price_amount is set");
    if (b.purchase_options !== void 0) {
      const po = validateGumroadPurchaseOptions(b.purchase_options, targetKind);
      if (po.errors) e.push(...po.errors);
      else out.purchase_options_json = JSON.stringify(po.data);
    }
    if (b.sort_order !== void 0) {
      if (!Number.isInteger(b.sort_order) || b.sort_order < 0 || b.sort_order > 1e4) e.push("sort_order must be an integer from 0 to 10000");
      else out.sort_order = b.sort_order;
    }
    if (b.gumroad_product_id !== void 0 && b.gumroad_product_id !== gp.gumroad_product_id) {
      if (!(typeof b.gumroad_product_id === "string" && GID_RE.test(b.gumroad_product_id))) e.push("gumroad_product_id is invalid");
      else out.gumroad_product_id = b.gumroad_product_id;
    }
    if (out.billing_kind && b.purchase_options === void 0) {
      const existingOptions = parseJsonArray(gp.purchase_options_json);
      const po = validateGumroadPurchaseOptions(existingOptions, targetKind);
      if (po.errors) e.push(...po.errors);
    }
    if ((out.billing_kind || out.gumroad_product_id) && gp.licenses > 0) e.push("billing_kind and gumroad_product_id are frozen once licenses were issued from this product; disable it and add a new one");
    if (e.length) return badRequest(e);
    const keys = Object.keys(out);
    if (!keys.length) return badRequest(["nothing to update"]);
    try {
      await env.DB.prepare(`UPDATE gumroad_products SET ${keys.map((k) => k + "=?").join(",")},updated_at=? WHERE id=?`).bind(...keys.map((k) => out[k]), now(), id).run();
    } catch (err) {
      if (inUseErr(err) || isUniqueErr(err)) return fail("CONFLICT", 409);
      throw err;
    }
    await audit(env, admin2, out.enabled === 0 ? "gumroad_product_disabled" : out.enabled === 1 && !gp.enabled ? "gumroad_product_enabled" : "gumroad_product_updated", "gumroad_product", String(id), { fields: keys });
    return J({ ok: true, gumroad_product: pubGp(await env.DB.prepare(GP_SELECT + " WHERE g.id=?").bind(id).first()) });
  }
  return null;
}
__name(adminApps, "adminApps");
var METHOD_FIELDS = ["method_code", "display_name", "provider_name", "recipient_name", "account_identifier", "instructions", "currency", "enabled", "sort_order"];
var MANUAL_OPTION_FIELDS = ["option_code", "display_name", "billing_kind", "duration_unit", "duration_count", "price_amount", "currency", "description", "proof_required", "enabled", "sort_order", "method_ids", "grace_days"];
var PAYMENT_DURATION_UNITS = ["day", "week", "month", "year"];
var positiveAmount = /* @__PURE__ */ __name((v) => typeof v === "string" && /^(?:0|[1-9]\d{0,8})(?:\.\d{1,2})?$/.test(v) && Number(v) > 0, "positiveAmount");
var currencyCode = /* @__PURE__ */ __name((v) => typeof v === "string" && /^[A-Z]{3}$/.test(v), "currencyCode");
function publicMethod(row) {
  return { id: row.id, method_code: row.method_code, display_name: row.display_name, provider_name: row.provider_name, recipient_name: row.recipient_name, account_identifier: row.account_identifier, instructions: row.instructions, currency: row.currency, sort_order: row.sort_order };
}
__name(publicMethod, "publicMethod");
async function publicPaymentMethods(env, code) {
  const r = await env.DB.prepare("SELECT id,method_code,display_name,provider_name,recipient_name,account_identifier,instructions,currency,sort_order FROM manual_payment_methods WHERE product_code=? AND enabled=1 ORDER BY sort_order,id").bind(code).all();
  return r.results;
}
__name(publicPaymentMethods, "publicPaymentMethods");
async function publicManualPlans(env, code) {
  const rows = await env.DB.prepare("SELECT * FROM manual_purchase_options WHERE product_code=? AND enabled=1 ORDER BY sort_order,id").bind(code).all();
  const out = [];
  for (const p of rows.results) {
    const mr = await env.DB.prepare("SELECT m.id,m.method_code,m.display_name,m.provider_name,m.recipient_name,m.account_identifier,m.instructions,m.currency,m.sort_order FROM manual_payment_methods m JOIN manual_purchase_option_methods x ON x.method_id=m.id WHERE x.option_id=? AND m.enabled=1 AND m.product_code=? ORDER BY m.sort_order,m.id").bind(p.id, code).all();
    const methods = mr.results.filter((m) => m.currency === p.currency);
    if (!methods.length) continue;
    out.push({ id: p.id, option_code: p.option_code, display_name: p.display_name, billing_kind: p.billing_kind, duration_unit: p.duration_unit, duration_count: p.duration_count, price_amount: p.price_amount, currency: p.currency, description: p.description, proof_required: !!p.proof_required, grace_days: p.grace_days ?? 3, sort_order: p.sort_order, payment_methods: methods });
  }
  return out;
}
__name(publicManualPlans, "publicManualPlans");
async function publicGumroadPurchaseOptions(env, code) {
  const rows = await env.DB.prepare(GP_SELECT + " WHERE g.product_code=? AND g.enabled=1 ORDER BY g.sort_order,g.id").bind(code).all();
  const out = [];
  for (const row of rows.results) {
    if (row.billing_kind === "lifetime") {
      if (!gumroadCheckoutUrl(row.purchase_url)) continue;
      out.push({ source: "gumroad", billing_kind: "lifetime", product_id: row.id, gumroad_product_id: row.gumroad_product_id, label: row.label || "Lifetime", billing_period: "lifetime", duration_months: null, price_amount: row.purchase_price_amount || null, currency: row.purchase_currency || null, checkout_url: row.purchase_url, sort_order: row.sort_order });
      continue;
    }
    for (const opt of parseJsonArray(row.purchase_options_json)) {
      if (!opt || opt.enabled === false || !Object.hasOwn(GUMROAD_PERIOD_MONTHS, opt.period) || !gumroadCheckoutUrl(opt.checkout_url)) continue;
      out.push({ source: "gumroad", billing_kind: "subscription", product_id: row.id, gumroad_product_id: row.gumroad_product_id, label: opt.label || row.label || "Subscription", billing_period: opt.period, duration_months: GUMROAD_PERIOD_MONTHS[opt.period], price_amount: opt.price_amount || null, currency: opt.currency || null, checkout_url: opt.checkout_url, sort_order: row.sort_order + (opt.sort_order || 0) });
    }
  }
  return out.sort((a, b) => a.sort_order - b.sort_order);
}
__name(publicGumroadPurchaseOptions, "publicGumroadPurchaseOptions");
async function publicPurchaseCatalog(env, req, code) {
  if (!await rateLimit(env, req, "catalog", 120)) return fail("RATE_LIMITED");
  const app = CODE_RE.test(code) ? await getApp(env, code) : null;
  if (!app || !app.enabled) return fail("UNKNOWN_PRODUCT");
  const [gumroad, manual] = await Promise.all([publicGumroadPurchaseOptions(env, code), publicManualPlans(env, code)]);
  return J({ ok: true, product_code: code, application_name: app.product_name, gumroad_purchase_options: gumroad, manual_purchase_options: manual });
}
__name(publicPurchaseCatalog, "publicPurchaseCatalog");
var DEFAULT_APP_CONFIG = Object.freeze({
  support: { url: null, email: null },
  links: { documentation: null, privacy: null, terms: null },
  features: {},
  client: { minimum_sdk_version: "1.0.0", minimum_app_version: "0.0.0" },
  updates: { channel: "stable", check_interval_hours: 24 },
  maintenance: { enabled: false, message: { ar: "", en: "" } }
});
function plainObject(value) {
  return !!value && typeof value === "object" && !Array.isArray(value);
}
__name(plainObject, "plainObject");
function cloneAppConfig(value) {
  let parsed = {};
  try {
    parsed = typeof value === "string" ? JSON.parse(value || "{}") : value || {};
  } catch {
    parsed = {};
  }
  if (!plainObject(parsed)) parsed = {};
  return {
    support: { ...DEFAULT_APP_CONFIG.support, ...plainObject(parsed.support) ? parsed.support : {} },
    links: { ...DEFAULT_APP_CONFIG.links, ...plainObject(parsed.links) ? parsed.links : {} },
    features: plainObject(parsed.features) ? { ...parsed.features } : {},
    client: { ...DEFAULT_APP_CONFIG.client, ...plainObject(parsed.client) ? parsed.client : {} },
    updates: { ...DEFAULT_APP_CONFIG.updates, ...plainObject(parsed.updates) ? parsed.updates : {} },
    maintenance: { ...DEFAULT_APP_CONFIG.maintenance, ...plainObject(parsed.maintenance) ? parsed.maintenance : {}, message: { ...DEFAULT_APP_CONFIG.maintenance.message, ...plainObject(parsed.maintenance?.message) ? parsed.maintenance.message : {} } }
  };
}
__name(cloneAppConfig, "cloneAppConfig");
function mergeAppConfig(current, patch) {
  const out = cloneAppConfig(current);
  for (const section of ["support", "links", "features", "client", "updates", "maintenance"]) {
    if (patch[section] === void 0) continue;
    if (section === "features") out.features = { ...patch.features };
    else if (section === "maintenance") out.maintenance = { ...out.maintenance, ...patch.maintenance, message: { ...out.maintenance.message, ...patch.maintenance.message || {} } };
    else out[section] = { ...out[section], ...patch[section] };
  }
  return out;
}
__name(mergeAppConfig, "mergeAppConfig");
function validateAppConfig(value) {
  const errors = [];
  if (!plainObject(value)) return { errors: ["config must be an object"] };
  const allowed = ["support", "links", "features", "client", "updates", "maintenance"];
  for (const k of Object.keys(value)) if (!allowed.includes(k)) errors.push("unknown config section: " + k);
  const keys = {
    support: ["url", "email"],
    links: ["documentation", "privacy", "terms"],
    client: ["minimum_sdk_version", "minimum_app_version"],
    updates: ["channel", "check_interval_hours"],
    maintenance: ["enabled", "message"]
  };
  for (const [section, allowedKeys] of Object.entries(keys)) {
    const part = value[section];
    if (part === void 0) continue;
    if (!plainObject(part)) {
      errors.push(section + " must be an object");
      continue;
    }
    for (const k of Object.keys(part)) if (!allowedKeys.includes(k)) errors.push("unknown field: " + section + "." + k);
  }
  for (const k of ["url"]) {
    const v = value.support?.[k];
    if (v !== void 0 && v !== null && v !== "") {
      try {
        const u = new URL(v);
        if (typeof v !== "string" || u.protocol !== "https:" || u.username || u.password || v.length > 500) throw 0;
      } catch {
        errors.push("support.url must be an HTTPS URL");
      }
    }
  }
  if (value.support?.email !== void 0 && value.support.email !== null && value.support.email !== "" && (typeof value.support.email !== "string" || value.support.email.length > 254 || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(value.support.email))) errors.push("support.email must be a valid email address");
  for (const k of ["documentation", "privacy", "terms"]) {
    const v = value.links?.[k];
    if (v !== void 0 && v !== null && v !== "") {
      try {
        const u = new URL(v);
        if (typeof v !== "string" || u.protocol !== "https:" || u.username || u.password || v.length > 500) throw 0;
      } catch {
        errors.push("links." + k + " must be an HTTPS URL");
      }
    }
  }
  if (value.features !== void 0) {
    if (!plainObject(value.features) || Object.keys(value.features).length > 100) errors.push("features must be an object with at most 100 feature flags");
    else for (const [k, v] of Object.entries(value.features)) if (!/^[a-z][a-z0-9_.-]{0,63}$/.test(k) || typeof v !== "boolean") errors.push("features." + k + " must be a valid feature name with a boolean value");
  }
  for (const k of ["minimum_sdk_version", "minimum_app_version"]) {
    const v = value.client?.[k];
    if (v !== void 0 && (typeof v !== "string" || v.length > 40 || !SEMVER.test(v))) errors.push("client." + k + " must be semantic version");
  }
  if (value.updates?.channel !== void 0 && !["stable", "beta"].includes(value.updates.channel)) errors.push("updates.channel must be stable or beta");
  if (value.updates?.check_interval_hours !== void 0 && (!Number.isInteger(value.updates.check_interval_hours) || value.updates.check_interval_hours < 1 || value.updates.check_interval_hours > 720)) errors.push("updates.check_interval_hours must be an integer from 1 to 720");
  if (value.maintenance !== void 0) {
    if (value.maintenance.enabled !== void 0 && typeof value.maintenance.enabled !== "boolean") errors.push("maintenance.enabled must be boolean");
    if (value.maintenance.message !== void 0) {
      const msg = value.maintenance.message;
      if (!plainObject(msg) || Object.keys(msg).some((k) => !["ar", "en"].includes(k)) || ["ar", "en"].some((k) => msg[k] !== void 0 && (typeof msg[k] !== "string" || msg[k].length > 500))) errors.push("maintenance.message must contain optional ar/en text up to 500 characters");
    }
  }
  return errors.length ? { errors } : { data: cloneAppConfig(value) };
}
__name(validateAppConfig, "validateAppConfig");
async function getStoredAppConfig(env, code) {
  const row = await env.DB.prepare("SELECT config_json,config_version,updated_at FROM app_configs WHERE product_code=?").bind(code).first();
  return { config: cloneAppConfig(row?.config_json), config_version: row?.config_version ?? 1, updated_at: row?.updated_at ?? 0 };
}
__name(getStoredAppConfig, "getStoredAppConfig");
async function publicAppConfig(env, req, code) {
  if (!await rateLimit(env, req, "app_config", 120)) return fail("RATE_LIMITED");
  const app = CODE_RE.test(code) ? await getApp(env, code) : null;
  if (!app || !app.enabled) return fail("UNKNOWN_PRODUCT");
  const [stored, paymentInfo, paymentMethods, manualPlans, gumroadOptions] = await Promise.all([
    getStoredAppConfig(env, code),
    readPaymentInfo(env, code),
    publicPaymentMethods(env, code),
    publicManualPlans(env, code),
    publicGumroadPurchaseOptions(env, code)
  ]);
  const updateChannel = stored.config.updates?.channel === "beta" ? "beta" : "stable";
  let manifestRow = await env.DB.prepare("SELECT version,published_at,manifest_json FROM update_manifests WHERE product_code=? AND channel=? AND published=1 AND is_current=1 AND revoked_at IS NULL ORDER BY id DESC LIMIT 1").bind(code, updateChannel).first();
  if (!manifestRow && updateChannel === "beta") manifestRow = await env.DB.prepare("SELECT version,published_at,manifest_json FROM update_manifests WHERE product_code=? AND channel='stable' AND published=1 AND is_current=1 AND revoked_at IS NULL ORDER BY id DESC LIMIT 1").bind(code).first();
  let manifest = null;
  try {
    manifest = manifestRow ? JSON.parse(manifestRow.manifest_json) : null;
  } catch {
    manifest = null;
  }
  const cfg = stored.config;
  const payload = {
    ok: true,
    api_version: "v1",
    schema_version: 1,
    config_version: stored.config_version,
    config_updated_at: stored.updated_at,
    application: { product_code: app.product_code, name: app.product_name, description: app.description || "", homepage_url: app.homepage_url || null, enabled: true },
    branding: { name: "HMZ-Bytes" },
    support: { ...cfg.support, whatsapp: paymentInfo.whatsapp || null },
    links: { homepage: app.homepage_url || null, ...cfg.links, customer_portal: new URL("/portal", req.url).toString() },
    features: cfg.features,
    client: cfg.client,
    licensing: { device_limit: MAX_DEVICES_PER_LICENSE, offline_grace_days: MAX_OFFLINE_GRACE_DAYS, activation_endpoint: "/api/v1/licenses/activate", check_endpoint: "/api/v1/licenses/check", deactivate_endpoint: "/api/v1/licenses/deactivate-device" },
    payments: { legacy: paymentInfo, methods: paymentMethods, manual_purchase_options: manualPlans, gumroad_purchase_options: gumroadOptions, catalog_endpoint: `/api/v1/purchase-catalog/${code}.json`, payment_info_endpoint: `/api/v1/payment-info/${code}.json` },
    updates: { channel: cfg.updates.channel, check_interval_hours: cfg.updates.check_interval_hours, endpoint: `/api/v1/updates/${code}.json`, endpoint_v2: `/api/v2/updates/${code}.json`, manifest_schema_version: 2, current_version: manifest?.version || null, minimum_supported_version: manifest?.minimum_supported_version || null, mandatory: manifest?.mandatory ?? false, published_at: manifestRow?.published_at || null },
    maintenance: cfg.maintenance
  };
  const body = JSON.stringify(payload);
  const etag = '"' + await sha256hex(body) + '"';
  const headers = { "content-type": "application/json; charset=utf-8", "cache-control": "public, max-age=60, stale-while-revalidate=300", "etag": etag, "vary": "Accept-Encoding", ...SECURITY_HEADERS };
  if (req.headers.get("if-none-match") === etag) return new Response(null, { status: 304, headers });
  return new Response(body, { status: 200, headers });
}
__name(publicAppConfig, "publicAppConfig");
function validatePaymentMethod(b, creating) {
  const errors = [], out = {};
  for (const k of Object.keys(b)) if (!METHOD_FIELDS.includes(k)) errors.push(`unknown field: ${k}`);
  if (creating && !(typeof b.method_code === "string" && /^[a-z][a-z0-9_-]{1,31}$/.test(b.method_code))) errors.push("method_code must be 2-32 lowercase letters, digits, _ or -");
  if (b.display_name !== void 0 || creating) {
    if (typeof b.display_name !== "string" || !b.display_name.trim() || b.display_name.length > 80) errors.push("display_name must be 1-80 characters");
    else out.display_name = b.display_name.trim();
  }
  for (const key of ["provider_name", "recipient_name", "account_identifier", "instructions"]) {
    if (b[key] !== void 0 || creating && key === "account_identifier") {
      if (key === "account_identifier" && (typeof b[key] !== "string" || !b[key].trim())) errors.push("account_identifier is required");
      else if (b[key] !== null && typeof b[key] !== "string") errors.push(`${key} must be text`);
      else if (typeof b[key] === "string" && b[key].length > (key === "instructions" ? 2e3 : 160)) errors.push(`${key} is too long`);
      else out[key] = trimOrNull(b[key], key === "instructions" ? 2e3 : 160);
    }
  }
  if (b.currency !== void 0 || creating) {
    const v = typeof b.currency === "string" ? b.currency.toUpperCase() : "";
    if (!currencyCode(v)) errors.push("currency must be a 3-letter currency code");
    else out.currency = v;
  }
  if (b.enabled !== void 0) {
    if (typeof b.enabled !== "boolean") errors.push("enabled must be boolean");
    else out.enabled = b.enabled ? 1 : 0;
  }
  if (b.sort_order !== void 0) {
    if (!Number.isInteger(b.sort_order) || b.sort_order < 0 || b.sort_order > 1e4) errors.push("sort_order must be an integer from 0 to 10000");
    else out.sort_order = b.sort_order;
  }
  if (creating) out.method_code = b.method_code;
  return errors.length ? { errors } : { data: out };
}
__name(validatePaymentMethod, "validatePaymentMethod");
function validateManualOption(b, creating) {
  const errors = [], out = {};
  for (const k of Object.keys(b)) if (!MANUAL_OPTION_FIELDS.includes(k)) errors.push(`unknown field: ${k}`);
  if (creating && !(typeof b.option_code === "string" && /^[a-z][a-z0-9_-]{1,31}$/.test(b.option_code))) errors.push("option_code must be 2-32 lowercase letters, digits, _ or -");
  if (b.display_name !== void 0 || creating) {
    if (typeof b.display_name !== "string" || !b.display_name.trim() || b.display_name.length > 80) errors.push("display_name must be 1-80 characters");
    else out.display_name = b.display_name.trim();
  }
  const billing = b.billing_kind;
  if (b.billing_kind !== void 0 || creating) {
    if (!BILLING.includes(billing)) errors.push("billing_kind must be lifetime or subscription");
    else out.billing_kind = billing;
  }
  const unit = b.duration_unit;
  if (b.duration_unit !== void 0 || creating) {
    if (!(unit === "lifetime" || PAYMENT_DURATION_UNITS.includes(unit))) errors.push("duration_unit must be lifetime, day, week, month or year");
    else out.duration_unit = unit;
  }
  const count = b.duration_count;
  if (b.duration_count !== void 0 || creating) {
    if (!Number.isInteger(count)) errors.push("duration_count must be an integer");
    else out.duration_count = count;
  }
  const effectiveBilling = billing || b._current_billing_kind, effectiveUnit = unit || b._current_duration_unit, effectiveCount = count ?? b._current_duration_count;
  if (effectiveBilling === "lifetime" && (effectiveUnit !== "lifetime" || effectiveCount !== 0)) errors.push("lifetime plans require duration_unit=lifetime and duration_count=0");
  if (effectiveBilling === "subscription" && (!PAYMENT_DURATION_UNITS.includes(effectiveUnit) || !Number.isInteger(effectiveCount) || effectiveCount < 1 || effectiveCount > 2400)) errors.push("subscription plans require a duration of 1-2400 day/week/month/year units");
  if (b.price_amount !== void 0 || creating) {
    const v = String(b.price_amount ?? "");
    if (!positiveAmount(v)) errors.push("price_amount must be greater than zero with up to 2 decimals");
    else out.price_amount = v;
  }
  if (b.currency !== void 0 || creating) {
    const v = typeof b.currency === "string" ? b.currency.toUpperCase() : "";
    if (!currencyCode(v)) errors.push("currency must be a 3-letter currency code");
    else out.currency = v;
  }
  if (b.description !== void 0) {
    if (b.description !== null && typeof b.description !== "string") errors.push("description must be text");
    else if (typeof b.description === "string" && b.description.length > 500) errors.push("description is too long");
    else out.description = trimOrNull(b.description, 500);
  }
  if (b.proof_required !== void 0 || creating) {
    const v = b.proof_required === void 0 ? true : b.proof_required;
    if (typeof v !== "boolean") errors.push("proof_required must be boolean");
    else out.proof_required = v ? 1 : 0;
  }
  if (b.grace_days !== void 0 || creating) {
    const v = b.grace_days === void 0 ? 3 : b.grace_days;
    if (!Number.isInteger(v) || v < 0 || v > 30) errors.push("grace_days must be an integer from 0 to 30");
    else out.grace_days = v;
  }
  if (b.enabled !== void 0) {
    if (typeof b.enabled !== "boolean") errors.push("enabled must be boolean");
    else out.enabled = b.enabled ? 1 : 0;
  }
  if (b.sort_order !== void 0) {
    if (!Number.isInteger(b.sort_order) || b.sort_order < 0 || b.sort_order > 1e4) errors.push("sort_order must be an integer from 0 to 10000");
    else out.sort_order = b.sort_order;
  }
  if (creating) out.option_code = b.option_code;
  if (b.method_ids !== void 0) {
    const ids = b.method_ids;
    if (!Array.isArray(ids) || !ids.length || ids.length > 30 || ids.some((x) => !Number.isInteger(x) || x < 1) || new Set(ids).size !== ids.length) errors.push("method_ids must be a non-empty array of unique payment method IDs");
    else out.method_ids = ids;
  }
  delete b._current_billing_kind;
  delete b._current_duration_unit;
  delete b._current_duration_count;
  return errors.length ? { errors } : { data: out };
}
__name(validateManualOption, "validateManualOption");
async function adminPaymentMethods(env, admin2, method, code, id, body) {
  const app = await getApp(env, code);
  if (!app) return fail("UNKNOWN_PRODUCT");
  if (method === "GET" && id === null) {
    const r = await env.DB.prepare("SELECT * FROM manual_payment_methods WHERE product_code=? ORDER BY sort_order,id").bind(code).all();
    return J({ ok: true, product_code: code, payment_methods: r.results.map((x) => ({ ...publicMethod(x), enabled: !!x.enabled, created_at: x.created_at, updated_at: x.updated_at })) });
  }
  if (method !== "POST") return fail("NOT_FOUND");
  if (id === null) {
    const v2 = validatePaymentMethod(body, true);
    if (v2.errors) return badRequest(v2.errors);
    const t = now(), d2 = v2.data;
    try {
      const r = await env.DB.prepare("INSERT INTO manual_payment_methods (product_code,method_code,display_name,provider_name,recipient_name,account_identifier,instructions,currency,enabled,sort_order,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)").bind(code, d2.method_code, d2.display_name, d2.provider_name ?? null, d2.recipient_name ?? null, d2.account_identifier, d2.instructions ?? null, d2.currency, d2.enabled ?? 1, d2.sort_order ?? 0, t, t).run();
      await audit(env, admin2, "payment_method_created", "payment_method", String(r.meta.last_row_id), { product_code: code, method_code: d2.method_code });
      const row2 = await env.DB.prepare("SELECT * FROM manual_payment_methods WHERE id=?").bind(r.meta.last_row_id).first();
      return J({ ok: true, payment_method: { ...publicMethod(row2), enabled: !!row2.enabled } }, 201);
    } catch (e) {
      if (isUniqueErr(e)) return fail("CONFLICT", 409);
      throw e;
    }
  }
  const row = await env.DB.prepare("SELECT * FROM manual_payment_methods WHERE id=? AND product_code=?").bind(id, code).first();
  if (!row) return fail("NOT_FOUND");
  const v = validatePaymentMethod(body, false);
  if (v.errors) return badRequest(v.errors);
  const d = v.data, keys = Object.keys(d);
  if (!keys.length) return badRequest(["nothing to update"]);
  await env.DB.prepare(`UPDATE manual_payment_methods SET ${keys.map((k) => k + "=?").join(",")},updated_at=? WHERE id=? AND product_code=?`).bind(...keys.map((k) => d[k]), now(), id, code).run();
  await audit(env, admin2, d.enabled === 0 ? "payment_method_disabled" : d.enabled === 1 && !row.enabled ? "payment_method_enabled" : "payment_method_updated", "payment_method", String(id), { fields: keys });
  const updated = await env.DB.prepare("SELECT * FROM manual_payment_methods WHERE id=?").bind(id).first();
  return J({ ok: true, payment_method: { ...publicMethod(updated), enabled: !!updated.enabled } });
}
__name(adminPaymentMethods, "adminPaymentMethods");
async function validateMethodIds(env, code, ids) {
  if (!Array.isArray(ids) || !ids.length) return false;
  const marks = ids.map(() => "?").join(",");
  const r = await env.DB.prepare(`SELECT COUNT(*) AS c FROM manual_payment_methods WHERE product_code=? AND id IN (${marks})`).bind(code, ...ids).first();
  return r.c === ids.length;
}
__name(validateMethodIds, "validateMethodIds");
async function replaceOptionMethods(env, optionId, ids) {
  const stmts = [env.DB.prepare("DELETE FROM manual_purchase_option_methods WHERE option_id=?").bind(optionId), ...ids.map((id) => env.DB.prepare("INSERT INTO manual_purchase_option_methods (option_id,method_id,created_at) VALUES (?,?,?)").bind(optionId, id, now()))];
  await env.DB.batch(stmts);
}
__name(replaceOptionMethods, "replaceOptionMethods");
async function adminManualOptions(env, admin2, method, code, id, body) {
  const app = await getApp(env, code);
  if (!app) return fail("UNKNOWN_PRODUCT");
  if (method === "GET" && id === null) {
    const rows = await env.DB.prepare("SELECT * FROM manual_purchase_options WHERE product_code=? ORDER BY sort_order,id").bind(code).all();
    const plans = [];
    for (const x of rows.results) {
      const links = await env.DB.prepare("SELECT method_id FROM manual_purchase_option_methods WHERE option_id=? ORDER BY method_id").bind(x.id).all();
      plans.push({ ...x, proof_required: !!x.proof_required, enabled: !!x.enabled, method_ids: links.results.map((y) => y.method_id) });
    }
    return J({ ok: true, product_code: code, purchase_options: plans });
  }
  if (method !== "POST") return fail("NOT_FOUND");
  if (id === null) {
    const v2 = validateManualOption(body, true);
    if (v2.errors) return badRequest(v2.errors);
    const d2 = v2.data;
    if (!d2.method_ids) {
      const all = (await env.DB.prepare("SELECT id FROM manual_payment_methods WHERE product_code=? AND enabled=1 ORDER BY sort_order,id").bind(code).all()).results;
      d2.method_ids = all.map((x) => x.id);
    }
    if (!await validateMethodIds(env, code, d2.method_ids)) return badRequest(["no enabled payment methods are configured for this application, or method_ids are invalid"]);
    const t = now();
    let created;
    try {
      const r = await env.DB.prepare("INSERT INTO manual_purchase_options (product_code,option_code,display_name,billing_kind,duration_unit,duration_count,price_amount,currency,description,proof_required,enabled,sort_order,created_at,updated_at,grace_days) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)").bind(code, d2.option_code, d2.display_name, d2.billing_kind, d2.duration_unit, d2.duration_count, d2.price_amount, d2.currency, d2.description ?? null, d2.proof_required, d2.enabled ?? 1, d2.sort_order ?? 0, t, t, d2.grace_days ?? 3).run();
      created = r.meta.last_row_id;
      await replaceOptionMethods(env, created, d2.method_ids);
    } catch (e) {
      if (created) await env.DB.prepare("DELETE FROM manual_purchase_options WHERE id=?").bind(created).run().catch(() => {
      });
      if (isUniqueErr(e)) return fail("CONFLICT", 409);
      throw e;
    }
    await audit(env, admin2, "manual_purchase_option_created", "manual_purchase_option", String(created), { product_code: code, billing_kind: d2.billing_kind, duration_unit: d2.duration_unit, duration_count: d2.duration_count });
    return J({ ok: true, purchase_option: { id: created, ...d2 } }, 201);
  }
  const row = await env.DB.prepare("SELECT * FROM manual_purchase_options WHERE id=? AND product_code=?").bind(id, code).first();
  if (!row) return fail("NOT_FOUND");
  const input = { ...body, _current_billing_kind: row.billing_kind, _current_duration_unit: row.duration_unit, _current_duration_count: row.duration_count };
  const v = validateManualOption(input, false);
  if (v.errors) return badRequest(v.errors);
  const d = v.data;
  if (d.method_ids && !await validateMethodIds(env, code, d.method_ids)) return badRequest(["method_ids must reference payment methods belonging to this application"]);
  const methods = d.method_ids;
  delete d.method_ids;
  const keys = Object.keys(d);
  if (!keys.length && !methods) return badRequest(["nothing to update"]);
  if (keys.length) await env.DB.prepare(`UPDATE manual_purchase_options SET ${keys.map((k) => k + "=?").join(",")},updated_at=? WHERE id=?`).bind(...keys.map((k) => d[k]), now(), id).run();
  if (methods) await replaceOptionMethods(env, id, methods);
  await audit(env, admin2, d.enabled === 0 ? "manual_purchase_option_disabled" : d.enabled === 1 && !row.enabled ? "manual_purchase_option_enabled" : "manual_purchase_option_updated", "manual_purchase_option", String(id), { fields: [...keys, ...methods ? ["method_ids"] : []] });
  const updated = await env.DB.prepare("SELECT * FROM manual_purchase_options WHERE id=?").bind(id).first();
  return J({ ok: true, purchase_option: { ...updated, proof_required: !!updated.proof_required, enabled: !!updated.enabled, method_ids: (await env.DB.prepare("SELECT method_id FROM manual_purchase_option_methods WHERE option_id=? ORDER BY method_id").bind(id).all()).results.map((x) => x.method_id) } });
}
__name(adminManualOptions, "adminManualOptions");
async function syncSharedMethodToLegacy(env, methodCode, row) {
  await env.DB.prepare("UPDATE manual_payment_methods SET display_name=?,provider_name=?,recipient_name=?,account_identifier=?,instructions=?,currency=?,enabled=?,sort_order=?,updated_at=? WHERE method_code=?").bind(row.display_name, row.provider_name, row.recipient_name, row.account_identifier, row.instructions, row.currency, row.enabled, row.sort_order, now(), methodCode).run();
  const legacyKey = methodCode === "bank_transfer" ? "bank_account" : methodCode === "instapay" ? "instapay" : methodCode === "mobile_wallet" ? "wallet" : null;
  if (legacyKey) await env.DB.prepare("INSERT INTO shared_payment_settings (setting_key,setting_value,updated_at) VALUES (?,?,?) ON CONFLICT(setting_key) DO UPDATE SET setting_value=excluded.setting_value,updated_at=excluded.updated_at").bind(legacyKey, row.account_identifier, now()).run();
  if (methodCode === "bank_transfer") await env.DB.prepare("INSERT INTO shared_payment_settings (setting_key,setting_value,updated_at) VALUES (?,?,?) ON CONFLICT(setting_key) DO UPDATE SET setting_value=excluded.setting_value,updated_at=excluded.updated_at").bind("bank_name", row.provider_name || "", now()).run();
}
__name(syncSharedMethodToLegacy, "syncSharedMethodToLegacy");
async function adminSharedPaymentMethods(env, admin2, method, code, body) {
  if (method === "GET" && code === null) {
    const rows = (await env.DB.prepare("SELECT * FROM shared_payment_methods ORDER BY sort_order,id").all()).results;
    return J({ ok: true, payment_methods: rows.map((x) => ({ ...x, enabled: !!x.enabled })), whatsapp: (await env.DB.prepare("SELECT setting_value FROM shared_payment_settings WHERE setting_key='whatsapp'").first())?.setting_value || "" });
  }
  if (method !== "POST") return fail("NOT_FOUND");
  if (code === null) {
    const v2 = validatePaymentMethod(body, true);
    if (v2.errors) return badRequest(v2.errors);
    const d2 = v2.data, t = now();
    try {
      await env.DB.batch([
        env.DB.prepare("INSERT INTO shared_payment_methods (method_code,display_name,provider_name,recipient_name,account_identifier,instructions,currency,enabled,sort_order,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)").bind(d2.method_code, d2.display_name, d2.provider_name ?? null, d2.recipient_name ?? null, d2.account_identifier, d2.instructions ?? null, d2.currency, d2.enabled ?? 1, d2.sort_order ?? 0, t, t),
        env.DB.prepare("INSERT INTO manual_payment_methods (product_code,method_code,display_name,provider_name,recipient_name,account_identifier,instructions,currency,enabled,sort_order,created_at,updated_at) SELECT product_code,?,?,?,?,?,?,?,?,?,?,? FROM products WHERE 1 ON CONFLICT(product_code,method_code) DO UPDATE SET display_name=excluded.display_name,provider_name=excluded.provider_name,recipient_name=excluded.recipient_name,account_identifier=excluded.account_identifier,instructions=excluded.instructions,currency=excluded.currency,enabled=excluded.enabled,sort_order=excluded.sort_order,updated_at=excluded.updated_at").bind(d2.method_code, d2.display_name, d2.provider_name ?? null, d2.recipient_name ?? null, d2.account_identifier, d2.instructions ?? null, d2.currency, d2.enabled ?? 1, d2.sort_order ?? 0, t, t),
        env.DB.prepare("INSERT OR IGNORE INTO manual_purchase_option_methods (option_id,method_id,created_at) SELECT o.id,m.id,? FROM manual_purchase_options o JOIN manual_payment_methods m ON m.product_code=o.product_code AND m.method_code=?").bind(t, d2.method_code)
      ]);
    } catch (e) {
      if (isUniqueErr(e)) return fail("CONFLICT", 409, { detail: "payment method code already exists" });
      throw e;
    }
    const created = await env.DB.prepare("SELECT * FROM shared_payment_methods WHERE method_code=?").bind(d2.method_code).first();
    await syncSharedMethodToLegacy(env, d2.method_code, created);
    await audit(env, admin2, "shared_payment_method_created", "shared_payment_method", d2.method_code, { applications: (await env.DB.prepare("SELECT COUNT(*) c FROM products").first()).c });
    return J({ ok: true, payment_method: { ...created, enabled: !!created.enabled } }, 201);
  }
  const row = await env.DB.prepare("SELECT * FROM shared_payment_methods WHERE method_code=?").bind(code).first();
  if (!row) return fail("NOT_FOUND");
  const v = validatePaymentMethod(body, false);
  if (v.errors) return badRequest(v.errors);
  const d = v.data, keys = Object.keys(d);
  if (!keys.length) return badRequest(["nothing to update"]);
  try {
    await env.DB.prepare(`UPDATE shared_payment_methods SET ${keys.map((k) => k + "=?").join(",")},updated_at=? WHERE method_code=?`).bind(...keys.map((k) => d[k]), now(), code).run();
  } catch (e) {
    if (isUniqueErr(e)) return fail("CONFLICT", 409);
    throw e;
  }
  const updated = await env.DB.prepare("SELECT * FROM shared_payment_methods WHERE method_code=?").bind(code).first();
  await syncSharedMethodToLegacy(env, code, updated);
  await audit(env, admin2, updated.enabled === 0 ? "shared_payment_method_disabled" : updated.enabled === 1 && !row.enabled ? "shared_payment_method_enabled" : "shared_payment_method_updated", "shared_payment_method", code, { fields: keys });
  return J({ ok: true, payment_method: { ...updated, enabled: !!updated.enabled } });
}
__name(adminSharedPaymentMethods, "adminSharedPaymentMethods");
async function adminSharedPaymentSettings(env, admin2, method, body) {
  if (method === "GET") return J({ ok: true, whatsapp: (await env.DB.prepare("SELECT setting_value FROM shared_payment_settings WHERE setting_key='whatsapp'").first())?.setting_value || "" });
  if (method !== "POST") return fail("NOT_FOUND");
  for (const k of Object.keys(body)) if (k !== "whatsapp") return badRequest(["unknown field: " + k]);
  if (typeof body.whatsapp !== "string" || body.whatsapp.length > 100) return badRequest(["whatsapp must be text (max 100 characters)"]);
  await env.DB.prepare("INSERT INTO shared_payment_settings (setting_key,setting_value,updated_at) VALUES (?,?,?) ON CONFLICT(setting_key) DO UPDATE SET setting_value=excluded.setting_value,updated_at=excluded.updated_at").bind("whatsapp", body.whatsapp.trim(), now()).run();
  await audit(env, admin2, "shared_payment_settings_updated", "payment_settings", "global", { fields: ["whatsapp"] });
  return J({ ok: true, whatsapp: body.whatsapp.trim() });
}
__name(adminSharedPaymentSettings, "adminSharedPaymentSettings");
var PAYMENT_KEYS = ["price", "bank_name", "bank_account", "instapay", "wallet", "whatsapp"];
var paymentSettingKey = /* @__PURE__ */ __name((code) => "payment_info:" + code, "paymentSettingKey");
async function readPaymentInfo(env, code) {
  const raw = await getSetting(env, paymentSettingKey(code));
  let legacy = {};
  try {
    legacy = raw ? JSON.parse(raw) : {};
  } catch {
  }
  const getShared = /* @__PURE__ */ __name(async (k) => (await env.DB.prepare("SELECT setting_value FROM shared_payment_settings WHERE setting_key=?").bind(k).first())?.setting_value, "getShared");
  const [bankName, bankAccount, instapay, wallet, whatsapp] = await Promise.all(["bank_name", "bank_account", "instapay", "wallet", "whatsapp"].map(getShared));
  const bank = await env.DB.prepare("SELECT provider_name,account_identifier FROM shared_payment_methods WHERE method_code='bank_transfer'").first();
  const insta = await env.DB.prepare("SELECT account_identifier FROM shared_payment_methods WHERE method_code='instapay'").first();
  const mobile = await env.DB.prepare("SELECT account_identifier FROM shared_payment_methods WHERE method_code='mobile_wallet'").first();
  return {
    price: typeof legacy.price === "string" ? legacy.price : "",
    bank_name: bankName ?? bank?.provider_name ?? (typeof legacy.bank_name === "string" ? legacy.bank_name : ""),
    bank_account: bankAccount ?? bank?.account_identifier ?? (typeof legacy.bank_account === "string" ? legacy.bank_account : ""),
    instapay: instapay ?? insta?.account_identifier ?? (typeof legacy.instapay === "string" ? legacy.instapay : ""),
    wallet: wallet ?? mobile?.account_identifier ?? (typeof legacy.wallet === "string" ? legacy.wallet : ""),
    whatsapp: whatsapp ?? (typeof legacy.whatsapp === "string" ? legacy.whatsapp : "")
  };
}
__name(readPaymentInfo, "readPaymentInfo");
async function publicPaymentInfo(env, req, code) {
  if (!await rateLimit(env, req, "payment", 120)) return fail("RATE_LIMITED");
  const app = CODE_RE.test(code) ? await getApp(env, code) : null;
  if (!app || !app.enabled) return fail("UNKNOWN_PRODUCT");
  const [paymentMethods, manualOptions] = await Promise.all([publicPaymentMethods(env, code), publicManualPlans(env, code)]);
  return J({ ok: true, product_code: code, payment_info: await readPaymentInfo(env, code), payment_methods: paymentMethods, manual_purchase_options: manualOptions });
}
__name(publicPaymentInfo, "publicPaymentInfo");
function base64Url(bytes) {
  return b64(bytes).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/g, "");
}
__name(base64Url, "base64Url");
function randomToken(bytes = 32) {
  return base64Url(crypto.getRandomValues(new Uint8Array(bytes)));
}
__name(randomToken, "randomToken");
function requestReference() {
  return "HMZPAY-" + randomToken(8).toUpperCase().replace(/[^A-Z0-9]/g, "").slice(0, 12);
}
__name(requestReference, "requestReference");
function addPlanDuration(issuedAt, unit, count) {
  if (unit === "lifetime") return null;
  if (!Number.isInteger(count) || count < 1) throw new Error("invalid_duration");
  if (unit === "day") return issuedAt + count * 86400;
  if (unit === "week") return issuedAt + count * 7 * 86400;
  if (unit !== "month" && unit !== "year") throw new Error("invalid_duration");
  const months = unit === "year" ? count * 12 : count;
  const date = new Date(issuedAt * 1e3), originalDay = date.getUTCDate();
  date.setUTCDate(1);
  date.setUTCMonth(date.getUTCMonth() + months);
  const lastDay = new Date(Date.UTC(date.getUTCFullYear(), date.getUTCMonth() + 1, 0)).getUTCDate();
  date.setUTCDate(Math.min(originalDay, lastDay));
  return Math.floor(date.getTime() / 1e3);
}
__name(addPlanDuration, "addPlanDuration");
async function getRequestWithToken(env, req, id) {
  const row = await env.DB.prepare("SELECT * FROM manual_payment_requests WHERE request_id=?").bind(id).first();
  if (!row) return { error: fail("NOT_FOUND") };
  const token = req.headers.get("x-payment-request-token") || String(req.headers.get("authorization") || "").replace(/^Bearer\s+/i, "");
  if (!token || token.length < 32 || token.length > 128) return { error: fail("FORBIDDEN") };
  if (!await safeEq(await sha256hex(token), row.request_token_hash)) return { error: fail("FORBIDDEN") };
  return { row };
}
__name(getRequestWithToken, "getRequestWithToken");
function publicRequestStatus(row, proofCount) {
  return { request_id: row.request_id, request_reference: row.request_reference, product_code: row.product_code, status: row.status, public_note: row.public_note, amount: row.amount_snapshot, currency: row.currency_snapshot, proof_count: proofCount, proof_submitted_at: row.proof_submitted_at, created_at: row.created_at, expires_at: row.expires_at, reviewed_at: row.reviewed_at, license_issued: !!row.issued_license_id };
}
__name(publicRequestStatus, "publicRequestStatus");
async function createPublicPaymentRequest(env, req) {
  if (!await rateLimit(env, req, "payment_create", 8)) return fail("RATE_LIMITED");
  let b;
  try {
    b = await readJson(req, 8192);
  } catch (e) {
    return fail(e.code || "INVALID_REQUEST");
  }
  if (!b || typeof b !== "object" || Array.isArray(b)) return fail("INVALID_REQUEST");
  for (const k of Object.keys(b)) if (!["product_code", "purchase_option_id", "payment_method_id", "customer_name", "customer_email", "customer_phone", "subscription_id"].includes(k)) return badRequest([`unknown field: ${k}`]);
  const idempotency = req.headers.get("idempotency-key") || "";
  if (!/^[A-Za-z0-9._:-]{16,128}$/.test(idempotency)) return badRequest(["Idempotency-Key header must contain 16-128 safe characters"]);
  const code = b.product_code;
  if (typeof code !== "string" || !CODE_RE.test(code) || !Number.isInteger(b.purchase_option_id) || !Number.isInteger(b.payment_method_id)) return fail("INVALID_REQUEST");
  const customerName = typeof b.customer_name === "string" ? b.customer_name.trim() : "";
  const customerEmail = typeof b.customer_email === "string" ? b.customer_email.trim().toLowerCase() : "";
  const customerPhone = cleanCustomerPhone(b.customer_phone);
  if (b.customer_phone !== void 0 && b.customer_phone !== null && String(b.customer_phone).trim() && !customerPhone) return badRequest(["customer_phone must be a valid phone number"]);
  if (customerName.length < 2 || customerName.length > 80) return badRequest(["customer_name must be 2-80 characters"]);
  if (customerEmail && (customerEmail.length > 254 || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(customerEmail))) return badRequest(["customer_email must be a valid email address"]);
  const app = await getApp(env, code);
  if (!app || !app.enabled) return fail("UNKNOWN_PRODUCT");
  const option = await env.DB.prepare("SELECT * FROM manual_purchase_options WHERE id=? AND product_code=? AND enabled=1").bind(b.purchase_option_id, code).first();
  if (!option) return fail("NOT_FOUND");
  if (option.billing_kind === "subscription" && !customerEmail) return badRequest(["customer_email is required for subscription plans"]);
  const method = await env.DB.prepare("SELECT m.* FROM manual_payment_methods m JOIN manual_purchase_option_methods x ON x.method_id=m.id WHERE x.option_id=? AND m.id=? AND m.product_code=? AND m.enabled=1").bind(option.id, b.payment_method_id, code).first();
  if (!method || method.currency !== option.currency) return fail("INVALID_REQUEST");
  const subscriptionId = typeof b.subscription_id === "string" ? b.subscription_id : null;
  let renewalSubscription = null;
  if (subscriptionId) {
    renewalSubscription = await env.DB.prepare(`SELECT s.*,l.buyer_email FROM manual_subscriptions s JOIN licenses l ON l.license_id=s.license_id WHERE s.subscription_id=? AND s.product_code=?`).bind(subscriptionId, code).first();
    if (!renewalSubscription || !customerEmail || String(renewalSubscription.buyer_email || "").toLowerCase() !== customerEmail || !["active", "renewal_due", "grace", "past_due"].includes(renewalSubscription.status) || renewalSubscription.plan_code !== option.option_code || option.billing_kind !== "subscription") return fail("INVALID_REQUEST");
  }
  const bodyHash = await sha256hex(canon({ product_code: code, purchase_option_id: option.id, payment_method_id: method.id, customer_name: customerName, customer_email: customerEmail, customer_phone: customerPhone, subscription_id: subscriptionId }));
  const idempotencyHash = await sha256hex(idempotency);
  const existing = await env.DB.prepare("SELECT * FROM manual_payment_requests WHERE idempotency_key_hash=?").bind(idempotencyHash).first();
  if (existing) {
    if (!await safeEq(existing.request_body_hash, bodyHash)) return fail("CONFLICT", 409, { detail: "Idempotency-Key was already used with different request data" });
    const [token2, purchase2, payment2] = await Promise.all([decrypt(env, existing.request_token_enc), decrypt(env, existing.purchase_snapshot_enc), decrypt(env, existing.payment_snapshot_enc)]);
    return J({ ok: true, reused: true, request_id: existing.request_id, request_reference: existing.request_reference, request_token: token2, status: existing.status, expires_at: existing.expires_at, purchase_option: JSON.parse(purchase2), payment_method: JSON.parse(payment2) });
  }
  const id = crypto.randomUUID(), ref = requestReference(), token = randomToken(32), t = now();
  const purchase = { id: option.id, option_code: option.option_code, display_name: option.display_name, billing_kind: option.billing_kind, duration_unit: option.duration_unit, duration_count: option.duration_count, price_amount: option.price_amount, currency: option.currency, proof_required: !!option.proof_required, grace_days: Number(option.grace_days ?? 3) };
  const payment = publicMethod(method);
  try {
    await env.DB.prepare("INSERT INTO manual_payment_requests (request_id,request_reference,product_code,purchase_option_id,payment_method_id,idempotency_key_hash,request_body_hash,request_token_hash,request_token_enc,customer_data_enc,purchase_snapshot_enc,payment_snapshot_enc,amount_snapshot,currency_snapshot,status,expires_at,created_at,updated_at,subscription_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)").bind(id, ref, code, option.id, method.id, idempotencyHash, bodyHash, await sha256hex(token), await encrypt(env, token), await encrypt(env, JSON.stringify({ customer_name: customerName, customer_email: customerEmail, customer_phone: customerPhone })), await encrypt(env, JSON.stringify(purchase)), await encrypt(env, JSON.stringify(payment)), option.price_amount, option.currency, "pending_payment", t + PAYMENT_REQUEST_TTL_SECONDS, t, t, subscriptionId).run();
  } catch (e) {
    if (isUniqueErr(e)) return fail("CONFLICT", 409);
    throw e;
  }
  await audit(env, "public-customer", "payment_request_created", "payment_request", id, { product_code: code, purchase_option_id: option.id, payment_method_id: method.id });
  await createAdminNotification(env, { key: `manual-payment-created:${id}`, event: "payment_request_created", severity: "info", title: "\u0637\u0644\u0628 \u062F\u0641\u0639 \u064A\u062F\u0648\u064A \u062C\u062F\u064A\u062F", message: `\u062A\u0645 \u0625\u0646\u0634\u0627\u0621 \u0637\u0644\u0628 \u062F\u0641\u0639 \u062C\u062F\u064A\u062F ${ref} \u0644\u0644\u062A\u0637\u0628\u064A\u0642 ${code}.`, targetType: "payment_request", targetId: id, details: { request_id: id, request_reference: ref, product_code: code, customer_name: customerName, customer_email: customerEmail || null, customer_phone: customerPhone, amount: option.price_amount, currency: option.currency, status: "pending_payment" } });
  return J({ ok: true, reused: false, request_id: id, request_reference: ref, request_token: token, status: "pending_payment", expires_at: t + PAYMENT_REQUEST_TTL_SECONDS, purchase_option: purchase, payment_method: payment }, 201);
}
__name(createPublicPaymentRequest, "createPublicPaymentRequest");
async function publicPaymentRequestStatus(env, req, id) {
  if (!await rateLimit(env, req, "payment_status", 60)) return fail("RATE_LIMITED");
  const auth = await getRequestWithToken(env, req, id);
  if (auth.error) return auth.error;
  let row = auth.row;
  if (row.expires_at <= now() && ["pending_payment", "proof_submitted"].includes(row.status)) {
    await env.DB.prepare("UPDATE manual_payment_requests SET status='expired',updated_at=? WHERE request_id=? AND status IN ('pending_payment','proof_submitted')").bind(now(), id).run();
    row = await env.DB.prepare("SELECT * FROM manual_payment_requests WHERE request_id=?").bind(id).first();
  }
  const proofs = await env.DB.prepare("SELECT COUNT(*) AS c FROM manual_payment_proofs WHERE request_id=?").bind(id).first();
  return J({ ok: true, payment_request: publicRequestStatus(row, proofs.c) });
}
__name(publicPaymentRequestStatus, "publicPaymentRequestStatus");
async function publicPaymentRequestLicense(env, req, id) {
  if (!await rateLimit(env, req, "payment_redeem", 8)) return fail("RATE_LIMITED");
  const auth = await getRequestWithToken(env, req, id);
  if (auth.error) return auth.error;
  const row = await env.DB.prepare("SELECT status,product_code,issued_license_id,issued_serial_enc,expires_at FROM manual_payment_requests WHERE request_id=?").bind(id).first();
  if (!row || row.status !== "approved" || !row.issued_license_id || !row.issued_serial_enc) return fail("CONFLICT", 409, { detail: "license is not ready for retrieval" });
  const serial = await decrypt(env, row.issued_serial_enc);
  return J({ ok: true, request_id: id, product_code: row.product_code, license_id: row.issued_license_id, serial, expires_at: row.expires_at, activation_endpoint: "/api/v1/licenses/activate" }, 200, { "cache-control": "no-store, private", "pragma": "no-cache" });
}
__name(publicPaymentRequestLicense, "publicPaymentRequestLicense");
function proofMimeMatches(type, bytes) {
  const b = bytes;
  if (type === "application/pdf") return b.length >= 5 && b[0] === 37 && b[1] === 80 && b[2] === 68 && b[3] === 70 && b[4] === 45;
  if (type === "image/png") return b.length >= 8 && b[0] === 137 && b[1] === 80 && b[2] === 78 && b[3] === 71 && b[4] === 13 && b[5] === 10 && b[6] === 26 && b[7] === 10;
  if (type === "image/jpeg") return b.length >= 3 && b[0] === 255 && b[1] === 216 && b[2] === 255;
  if (type === "image/webp") return b.length >= 12 && String.fromCharCode(...b.slice(0, 4)) === "RIFF" && String.fromCharCode(...b.slice(8, 12)) === "WEBP";
  return false;
}
__name(proofMimeMatches, "proofMimeMatches");
async function readBoundedBody(stream, maxBytes) {
  if (!stream) return new Uint8Array(0);
  const reader = stream.getReader(), chunks = [];
  let total = 0;
  try {
    while (true) {
      const part = await reader.read();
      if (part.done) break;
      const value = part.value instanceof Uint8Array ? part.value : new Uint8Array(part.value);
      total += value.byteLength;
      if (total > maxBytes) {
        await reader.cancel();
        return null;
      }
      chunks.push(value);
    }
  } finally {
    try {
      reader.releaseLock();
    } catch {
    }
  }
  const out = new Uint8Array(total);
  let offset = 0;
  for (const chunk of chunks) {
    out.set(chunk, offset);
    offset += chunk.byteLength;
  }
  return out;
}
__name(readBoundedBody, "readBoundedBody");
async function uploadPaymentProof(env, req, id) {
  if (!await rateLimit(env, req, "payment_proof", 12)) return fail("RATE_LIMITED");
  const auth = await getRequestWithToken(env, req, id);
  if (auth.error) return auth.error;
  const row = auth.row;
  if (row.expires_at <= now() || !["pending_payment", "proof_submitted"].includes(row.status)) return fail("CONFLICT", 409, { detail: "payment request is no longer accepting proof files" });
  if (!b2Config(env)) return fail("PAYMENT_PROOF_STORAGE_UNAVAILABLE", 503);
  const length = Number(req.headers.get("content-length") || 0);
  if (length > PAYMENT_PROOF_MAX_BYTES + 65536) return fail("PAYLOAD_TOO_LARGE");
  let rawBody;
  try {
    rawBody = await readBoundedBody(req.body, PAYMENT_PROOF_MAX_BYTES + 65536);
  } catch {
    return fail("INVALID_REQUEST");
  }
  if (!rawBody) return fail("PAYLOAD_TOO_LARGE");
  let form;
  try {
    form = await new Request(req.url, { method: "POST", headers: { "content-type": req.headers.get("content-type") || "" }, body: rawBody }).formData();
  } catch {
    return fail("INVALID_REQUEST");
  }
  const file = form.get("proof");
  if (!file || typeof file.arrayBuffer !== "function") return badRequest(["proof file is required"]);
  if (file.size < 1 || file.size > PAYMENT_PROOF_MAX_BYTES) return fail("PAYLOAD_TOO_LARGE");
  const allowed = ["image/jpeg", "image/png", "image/webp", "application/pdf"];
  if (!allowed.includes(file.type)) return badRequest(["proof must be JPEG, PNG, WEBP or PDF"]);
  const bytes = new Uint8Array(await file.arrayBuffer());
  if (!proofMimeMatches(file.type, bytes)) return badRequest(["proof content does not match its declared file type"]);
  const proofId = crypto.randomUUID(), key = `payment-proofs/${row.product_code}/${id}/${proofId}`;
  const sha = hex(await crypto.subtle.digest("SHA-256", bytes));
  const safeName = String(file.name || "payment-proof").replace(/[\\/\";\x00-\x1f\x7f]/g, "_").slice(0, 120) || "payment-proof";
  const reserved = await env.DB.prepare("UPDATE manual_payment_requests SET proof_count=proof_count+1,updated_at=? WHERE request_id=? AND expires_at>? AND status IN ('pending_payment','proof_submitted') AND proof_count<3 RETURNING proof_count").bind(now(), id, now()).first();
  if (!reserved) return fail("CONFLICT", 409, { detail: "payment request expired, is no longer accepting proof files, or already has 3 proof files" });
  try {
    await b2PutObject(env, key, bytes, file.type);
    const written = await env.DB.batch([
      env.DB.prepare("INSERT INTO manual_payment_proofs (proof_id,request_id,object_key,content_type,file_size,sha256,original_name,uploaded_at) SELECT ?,?,?,?,?,?,?,? WHERE EXISTS (SELECT 1 FROM manual_payment_requests WHERE request_id=? AND status IN ('pending_payment','proof_submitted','under_review') AND proof_count BETWEEN 1 AND 3)").bind(proofId, id, key, file.type, bytes.length, sha, safeName, now(), id),
      env.DB.prepare("UPDATE manual_payment_requests SET status=CASE WHEN status='pending_payment' THEN 'proof_submitted' ELSE status END,proof_submitted_at=COALESCE(proof_submitted_at,?),updated_at=? WHERE request_id=? AND status IN ('pending_payment','proof_submitted','under_review')").bind(now(), now(), id)
    ]);
    if (!written[0]?.meta?.changes) throw new Error("payment_request_changed_during_proof_upload");
  } catch (e) {
    await createOperationalAlert(env, "payment_proof_storage_failed", "critical", `payment-proof:${id}:${proofId}`, "A payment proof could not be stored safely", { request_id: id, error_code: String(e?.message || "storage_failed").slice(0, 80) }).catch(() => {
    });
    await b2DeleteObject(env, key).catch(() => {
    });
    await env.DB.prepare("UPDATE manual_payment_requests SET proof_count=CASE WHEN proof_count>0 THEN proof_count-1 ELSE 0 END,updated_at=? WHERE request_id=?").bind(now(), id).run().catch(() => {
    });
    throw e;
  }
  const finalStatus = (await env.DB.prepare("SELECT status FROM manual_payment_requests WHERE request_id=?").bind(id).first())?.status || "proof_submitted";
  try {
    const customer = JSON.parse(await decrypt(env, row.customer_data_enc));
    await createAdminNotification(env, { key: `payment-proof-received:${proofId}`, event: "payment_proof_received", severity: "info", title: "\u0627\u0633\u062A\u0644\u0627\u0645 \u0625\u062B\u0628\u0627\u062A \u062F\u0641\u0639 \u062C\u062F\u064A\u062F", message: `\u062A\u0645 \u0631\u0641\u0639 \u0625\u062B\u0628\u0627\u062A \u062F\u0641\u0639 \u0644\u0644\u0637\u0644\u0628 ${row.request_reference} (${row.product_code}).`, targetType: "payment_request", targetId: id, details: { request_id: id, request_reference: row.request_reference, proof_id: proofId, product_code: row.product_code, customer_name: customer.customer_name || null, customer_email: customer.customer_email || null, customer_phone: customer.customer_phone || null, file_name: safeName, file_size: bytes.length } });
  } catch {
  }
  return J({ ok: true, request_id: id, proof_id: proofId, status: finalStatus, file_size: bytes.length, sha256: sha }, 201);
}
__name(uploadPaymentProof, "uploadPaymentProof");
async function listAdminPaymentRequests(env, url) {
  const sp = url.searchParams, w = [], a = [];
  const status = sp.get("status"), product = sp.get("product");
  if (status && ["pending_payment", "proof_submitted", "under_review", "approved", "rejected", "cancelled", "expired"].includes(status)) {
    w.push("status=?");
    a.push(status);
  }
  if (product && CODE_RE.test(product)) {
    w.push("product_code=?");
    a.push(product);
  }
  const r = await env.DB.prepare(`SELECT request_id,request_reference,product_code,amount_snapshot,currency_snapshot,status,public_note,proof_submitted_at,expires_at,reviewed_at,issued_license_id,created_at,customer_data_enc FROM manual_payment_requests ${w.length ? "WHERE " + w.join(" AND ") : ""} ORDER BY created_at DESC LIMIT 200`).bind(...a).all();
  const out = [];
  for (const x of r.results) {
    let customer = {};
    try {
      customer = JSON.parse(await decrypt(env, x.customer_data_enc));
    } catch {
    }
    out.push({ ...x, customer_name: customer.customer_name || "", customer_email: customer.customer_email || "", customer_phone: customer.customer_phone || "", customer_data_enc: void 0 });
  }
  return out;
}
__name(listAdminPaymentRequests, "listAdminPaymentRequests");
async function adminPaymentRequestDetail(env, id) {
  const row = await env.DB.prepare("SELECT * FROM manual_payment_requests WHERE request_id=?").bind(id).first();
  if (!row) return fail("NOT_FOUND");
  const [customer, purchase, payment, proofs] = await Promise.all([decrypt(env, row.customer_data_enc), decrypt(env, row.purchase_snapshot_enc), decrypt(env, row.payment_snapshot_enc), env.DB.prepare("SELECT proof_id,content_type,file_size,sha256,original_name,uploaded_at FROM manual_payment_proofs WHERE request_id=? ORDER BY uploaded_at").bind(id).all()]);
  return J({ ok: true, payment_request: { request_id: row.request_id, request_reference: row.request_reference, product_code: row.product_code, status: row.status, amount: row.amount_snapshot, currency: row.currency_snapshot, public_note: row.public_note, admin_note: row.admin_note, created_at: row.created_at, expires_at: row.expires_at, proof_submitted_at: row.proof_submitted_at, reviewed_at: row.reviewed_at, reviewed_by: row.reviewed_by, issued_license_id: row.issued_license_id, customer: JSON.parse(customer), purchase_option: JSON.parse(purchase), payment_method: JSON.parse(payment), proofs: proofs.results } });
}
__name(adminPaymentRequestDetail, "adminPaymentRequestDetail");
async function adminDownloadPaymentProof(env, id, proofId) {
  const proof = await env.DB.prepare("SELECT * FROM manual_payment_proofs WHERE proof_id=? AND request_id=?").bind(proofId, id).first();
  if (!proof) return fail("NOT_FOUND");
  if (!b2Config(env)) return fail("PAYMENT_PROOF_STORAGE_UNAVAILABLE", 503);
  const obj = await b2GetObject(env, proof.object_key);
  if (!obj) return fail("NOT_FOUND");
  return new Response(obj.body, { headers: { "content-type": proof.content_type, "content-length": String(proof.file_size), "content-disposition": `attachment; filename="${proof.original_name.replace(/[^A-Za-z0-9._-]/g, "_")}"`, "cache-control": "no-store", "content-security-policy": "default-src 'none'; sandbox", ...SECURITY_HEADERS } });
}
__name(adminDownloadPaymentProof, "adminDownloadPaymentProof");
async function reviewPaymentRequest(env, admin2, id, b) {
  const row = await env.DB.prepare("SELECT * FROM manual_payment_requests WHERE request_id=?").bind(id).first();
  if (!row) return fail("NOT_FOUND");
  const target = b.status;
  if (!["under_review", "approved", "rejected", "cancelled"].includes(target)) return badRequest(["status must be under_review, approved, rejected or cancelled"]);
  const adminNote = typeof b.admin_note === "string" ? b.admin_note.trim().slice(0, 500) : "";
  const publicNote = typeof b.public_note === "string" ? b.public_note.trim().slice(0, 300) : "";
  if (b.admin_note !== void 0 && typeof b.admin_note !== "string") return badRequest(["admin_note must be text"]);
  if (b.public_note !== void 0 && typeof b.public_note !== "string") return badRequest(["public_note must be text"]);
  if (row.expires_at <= now() && ["pending_payment", "proof_submitted"].includes(row.status)) {
    await env.DB.prepare("UPDATE manual_payment_requests SET status='expired',updated_at=? WHERE request_id=?").bind(now(), id).run();
    return fail("CONFLICT", 409, { detail: "payment request has expired" });
  }
  const allowed = row.status === "proof_submitted" || row.status === "under_review" || row.status === "pending_payment" && ["under_review", "approved", "rejected", "cancelled"].includes(target);
  if (!allowed || row.issued_license_id) return fail("CONFLICT", 409, { detail: "payment request is not in a reviewable state" });
  if (target === "under_review") {
    if (!["pending_payment", "proof_submitted"].includes(row.status)) return fail("CONFLICT", 409);
    await env.DB.prepare("UPDATE manual_payment_requests SET status='under_review',admin_note=?,reviewed_at=?,reviewed_by=?,updated_at=? WHERE request_id=? AND status IN ('pending_payment','proof_submitted') AND issued_license_id IS NULL").bind(adminNote || null, now(), admin2, now(), id).run();
    await audit(env, admin2, "payment_request_under_review", "payment_request", id, {});
    await createAdminNotification(env, { key: `payment-under-review:${id}`, event: "payment_request_under_review", severity: "info", title: "\u0637\u0644\u0628 \u062F\u0641\u0639 \u0642\u064A\u062F \u0627\u0644\u0645\u0631\u0627\u062C\u0639\u0629", message: `\u062A\u0645 \u0646\u0642\u0644 \u0627\u0644\u0637\u0644\u0628 ${row.request_reference} \u0625\u0644\u0649 \u0642\u064A\u062F \u0627\u0644\u0645\u0631\u0627\u062C\u0639\u0629.`, targetType: "payment_request", targetId: id, details: { request_id: id, request_reference: row.request_reference, product_code: row.product_code } });
    return J({ ok: true, status: "under_review" });
  }
  if (target === "rejected" || target === "cancelled") {
    const note = publicNote || (target === "rejected" ? "\u0644\u0645 \u062A\u062A\u0645 \u0627\u0644\u0645\u0648\u0627\u0641\u0642\u0629 \u0639\u0644\u0649 \u0637\u0644\u0628 \u0627\u0644\u062F\u0641\u0639." : "\u062A\u0645 \u0625\u0644\u063A\u0627\u0621 \u0637\u0644\u0628 \u0627\u0644\u062F\u0641\u0639.");
    const r = await env.DB.prepare("UPDATE manual_payment_requests SET status=?,public_note=?,admin_note=?,reviewed_at=?,reviewed_by=?,updated_at=? WHERE request_id=? AND status IN ('pending_payment','proof_submitted','under_review') AND issued_license_id IS NULL").bind(target, note, adminNote || null, now(), admin2, now(), id).run();
    if (!r.meta.changes) return fail("CONFLICT", 409);
    try {
      const customer2 = JSON.parse(await decrypt(env, row.customer_data_enc));
      await createAdminNotification(env, { key: `payment-${target}:${id}`, event: `payment_request_${target}`, severity: target === "rejected" ? "warning" : "info", title: target === "rejected" ? "\u0631\u0641\u0636 \u0637\u0644\u0628 \u062F\u0641\u0639" : "\u0625\u0644\u063A\u0627\u0621 \u0637\u0644\u0628 \u062F\u0641\u0639", message: `\u062A\u0645 ${target === "rejected" ? "\u0631\u0641\u0636" : "\u0625\u0644\u063A\u0627\u0621"} \u0627\u0644\u0637\u0644\u0628 ${row.request_reference} (${row.product_code}).`, targetType: "payment_request", targetId: id, details: { request_id: id, request_reference: row.request_reference, product_code: row.product_code, customer_name: customer2.customer_name || null, customer_email: customer2.customer_email || null, customer_phone: customer2.customer_phone || null, admin_note: adminNote || null, public_note: note } });
    } catch {
    }
    await audit(env, admin2, "payment_request_" + target, "payment_request", id, {});
    return J({ ok: true, status: target, public_note: note });
  }
  const [proofCount, purchaseRaw, customerRaw] = await Promise.all([env.DB.prepare("SELECT COUNT(*) AS c FROM manual_payment_proofs WHERE request_id=?").bind(id).first(), decrypt(env, row.purchase_snapshot_enc), decrypt(env, row.customer_data_enc)]);
  const purchase = JSON.parse(purchaseRaw), customer = JSON.parse(customerRaw);
  if (purchase.proof_required && proofCount.c < 1) return badRequest(["at least one valid payment proof is required before approval"]);
  const app = await getApp(env, row.product_code);
  if (!app || !app.enabled) return fail("UNKNOWN_PRODUCT");
  const t = now(), planLabel = String(purchase.display_name || purchase.option_code || "manual").slice(0, 40);
  if (row.subscription_id) {
    const sub = await env.DB.prepare("SELECT * FROM manual_subscriptions WHERE subscription_id=? AND product_code=?").bind(row.subscription_id, row.product_code).first();
    if (!sub || !["active", "renewal_due", "grace", "past_due"].includes(sub.status) || sub.plan_code !== purchase.option_code) return fail("CONFLICT", 409, { detail: "subscription is not eligible for renewal" });
    const base = Math.max(t, Number(sub.period_end));
    const nextEnd = addPlanDuration(base, purchase.duration_unit, purchase.duration_count);
    if (!nextEnd) return fail("INVALID_REQUEST");
    const renewalBatch = await env.DB.batch([
      env.DB.prepare("UPDATE manual_payment_requests SET status='approved',public_note=?,admin_note=?,reviewed_at=?,reviewed_by=?,issued_license_id=?,updated_at=? WHERE request_id=? AND status IN ('pending_payment','proof_submitted','under_review') AND issued_license_id IS NULL").bind("\u062A\u0645 \u0627\u0639\u062A\u0645\u0627\u062F \u0627\u0644\u062A\u062C\u062F\u064A\u062F \u0648\u062A\u062D\u062F\u064A\u062B \u0645\u062F\u0629 \u0627\u0644\u0627\u0634\u062A\u0631\u0627\u0643.", adminNote || null, t, admin2, sub.license_id, t, id),
      env.DB.prepare("UPDATE manual_subscriptions SET period_start=?,period_end=?,status='active',cancel_at_period_end=0,reminder_7d_at=NULL,reminder_1d_at=NULL,reminder_due_at=NULL,updated_at=? WHERE subscription_id=? AND status IN ('active','renewal_due','grace','past_due')").bind(base, nextEnd, t, sub.subscription_id),
      env.DB.prepare("UPDATE licenses SET expires_at=?,updated_at=? WHERE license_id=?").bind(nextEnd + Number(sub.grace_days || 0) * 86400, t, sub.license_id),
      env.DB.prepare("INSERT INTO manual_subscription_events(event_id,subscription_id,event_type,idempotency_key,actor,event_json,created_at) VALUES(?,?,?,?,?,?,?)").bind(crypto.randomUUID(), sub.subscription_id, "renewal_approved", `renewal:${id}`, admin2, JSON.stringify({ payment_request_id: id, period_start: base, period_end: nextEnd }), t)
    ]);
    if (!renewalBatch.every((x) => x?.meta?.changes)) return fail("CONFLICT", 409);
    await audit(env, admin2, "subscription_renewed", "subscription", sub.subscription_id, { payment_request_id: id, period_end: nextEnd });
    await createAdminNotification(env, { key: `payment-approved:${id}`, event: "payment_request_approved", severity: "info", title: "\u0627\u0639\u062A\u0645\u0627\u062F \u0637\u0644\u0628 \u062F\u0641\u0639 \u0648\u062A\u062C\u062F\u064A\u062F \u0627\u0634\u062A\u0631\u0627\u0643", message: `\u062A\u0645 \u0627\u0639\u062A\u0645\u0627\u062F \u062A\u062C\u062F\u064A\u062F \u0627\u0644\u0627\u0634\u062A\u0631\u0627\u0643 \u0644\u0644\u0637\u0644\u0628 ${row.request_reference} (${row.product_code}).`, targetType: "payment_request", targetId: id, details: { request_id: id, request_reference: row.request_reference, product_code: row.product_code, customer_name: customer.customer_name || null, customer_email: customer.customer_email || null, customer_phone: customer.customer_phone || null, license_id: sub.license_id, subscription_id: sub.subscription_id, expires_at: nextEnd } });
    return J({ ok: true, status: "approved", renewed: true, subscription_id: sub.subscription_id, license_id: sub.license_id, expires_at: nextEnd, notice: "\u062A\u0645 \u062A\u062C\u062F\u064A\u062F \u0627\u0644\u0627\u0634\u062A\u0631\u0627\u0643. \u0644\u0627 \u064A\u0644\u0632\u0645 \u0625\u0635\u062F\u0627\u0631 \u0645\u0641\u062A\u0627\u062D \u062C\u062F\u064A\u062F." });
  }
  const periodEnd = addPlanDuration(t, purchase.duration_unit, purchase.duration_count), graceDays = purchase.billing_kind === "subscription" ? Number(purchase.grace_days ?? 3) : 0, expiresAt = periodEnd === null ? null : periodEnd + graceDays * 86400, serial = newSerial(row.product_code), hash = await sha256hex(serial), licenseId = crypto.randomUUID(), encSerial = await encrypt(env, serial);
  const isSubscription = purchase.billing_kind === "subscription" && periodEnd !== null;
  const subscriptionId = isSubscription ? crypto.randomUUID() : null;
  const owner = isSubscription && customer.customer_email ? await env.DB.prepare("SELECT customer_id FROM customers WHERE email=?").bind(customer.customer_email.toLowerCase()).first() : null;
  const planSnapshot = isSubscription ? JSON.stringify({ option_code: purchase.option_code, display_name: purchase.display_name, billing_kind: purchase.billing_kind, duration_unit: purchase.duration_unit, duration_count: purchase.duration_count, amount: purchase.price_amount, currency: purchase.currency }) : null;
  const statements = [
    env.DB.prepare("INSERT INTO licenses (license_id,license_type,product_code,license_key_hash,encrypted_manual_serial,status,issued_at,expires_at,gumroad_sync_status,created_at,updated_at,billing_kind,buyer_email,customer_phone) SELECT ?,'manual',?,?,?,'active',?,? ,'none',?,?,?,?,? WHERE EXISTS (SELECT 1 FROM manual_payment_requests WHERE request_id=? AND status IN ('pending_payment','proof_submitted','under_review') AND issued_license_id IS NULL)").bind(licenseId, row.product_code, hash, encSerial, t, expiresAt, t, t, purchase.billing_kind, customer.customer_email || null, customer.customer_phone || null, id),
    env.DB.prepare("UPDATE manual_payment_requests SET status='approved',public_note=?,admin_note=?,reviewed_at=?,reviewed_by=?,issued_license_id=?,issued_serial_enc=?,updated_at=? WHERE request_id=? AND status IN ('pending_payment','proof_submitted','under_review') AND issued_license_id IS NULL AND EXISTS (SELECT 1 FROM licenses WHERE license_id=? AND license_key_hash=?)").bind("\u062A\u0645\u062A \u0627\u0644\u0645\u0648\u0627\u0641\u0642\u0629 \u0639\u0644\u0649 \u0627\u0644\u062F\u0641\u0639 \u0648\u0625\u0635\u062F\u0627\u0631 \u0627\u0644\u062A\u0631\u062E\u064A\u0635.", adminNote || null, t, admin2, licenseId, encSerial, t, id, licenseId, hash),
    env.DB.prepare("INSERT INTO manual_license_metadata (license_id,customer_label,customer_email,customer_phone,plan,issued_by,notes) SELECT ?,?,?,?,?,?,? WHERE EXISTS (SELECT 1 FROM manual_payment_requests WHERE request_id=? AND status='approved' AND issued_license_id=?)").bind(licenseId, String(customer.customer_name || "").slice(0, 80), customer.customer_email || null, customer.customer_phone || null, planLabel, admin2, `Approved payment request ${row.request_reference}`, id, licenseId)
  ];
  if (isSubscription) {
    statements.push(env.DB.prepare(`INSERT INTO manual_subscriptions(subscription_id,customer_id,license_id,payment_request_id,product_code,plan_code,plan_snapshot_json,amount_snapshot,currency_snapshot,period_start,period_end,grace_days,status,created_at,updated_at)
      SELECT ?,?,?,?,?,?,?,?,?,?,?,?,'active',?,? WHERE EXISTS(SELECT 1 FROM manual_payment_requests WHERE request_id=? AND status='approved' AND issued_license_id=?)`).bind(subscriptionId, owner?.customer_id || null, licenseId, id, row.product_code, purchase.option_code, planSnapshot, purchase.price_amount, purchase.currency, t, periodEnd, graceDays, t, t, id, licenseId));
    statements.push(env.DB.prepare("INSERT INTO manual_subscription_events(event_id,subscription_id,event_type,idempotency_key,actor,event_json,created_at) SELECT ?,?,?,?,?,?,? WHERE EXISTS(SELECT 1 FROM manual_subscriptions WHERE subscription_id=?)").bind(crypto.randomUUID(), subscriptionId, "created", `subscription-created:${licenseId}`, admin2, JSON.stringify({ payment_request_id: id, license_id: licenseId }), t, subscriptionId));
  }
  const batch = await env.DB.batch(statements);
  if (!batch.every((x) => x?.meta?.changes)) return fail("CONFLICT", 409, { detail: "payment request was already processed; refresh its details" });
  await createAdminNotification(env, { key: `payment-approved:${id}`, event: "payment_request_approved", severity: "info", title: "\u0627\u0639\u062A\u0645\u0627\u062F \u0637\u0644\u0628 \u062F\u0641\u0639 \u0648\u0625\u0635\u062F\u0627\u0631 \u062A\u0631\u062E\u064A\u0635", message: `\u062A\u0645 \u0627\u0639\u062A\u0645\u0627\u062F \u0627\u0644\u0637\u0644\u0628 ${row.request_reference} \u0648\u0625\u0635\u062F\u0627\u0631 \u062A\u0631\u062E\u064A\u0635 \u0644\u0644\u062A\u0637\u0628\u064A\u0642 ${row.product_code}.`, targetType: "license", targetId: licenseId, details: { request_id: id, request_reference: row.request_reference, product_code: row.product_code, customer_name: customer.customer_name || null, customer_email: customer.customer_email || null, customer_phone: customer.customer_phone || null, license_id: licenseId, expires_at: expiresAt, subscription_id: subscriptionId } });
  await audit(env, admin2, "payment_request_approved", "payment_request", id, { license_id: licenseId, product_code: row.product_code, expires_at: expiresAt });
  await audit(env, admin2, "manual_license_issued", "license", licenseId, { product_code: row.product_code, plan: planLabel, expires_at: expiresAt, payment_request_id: id });
  return J({ ok: true, status: "approved", license_id: licenseId, product_code: row.product_code, serial, expires_at: expiresAt, subscription_id: subscriptionId, notice: "Copy this serial now. It can be revealed again only by an authorized administrator." });
}
__name(reviewPaymentRequest, "reviewPaymentRequest");
async function revealPaymentRequestSerial(env, admin2, id) {
  const row = await env.DB.prepare("SELECT issued_serial_enc,issued_license_id FROM manual_payment_requests WHERE request_id=? AND status='approved'").bind(id).first();
  if (!row || !row.issued_serial_enc) return fail("NOT_FOUND");
  const serial = await decrypt(env, row.issued_serial_enc);
  await audit(env, admin2, "payment_request_serial_revealed", "payment_request", id, { license_id: row.issued_license_id });
  return J({ ok: true, license_id: row.issued_license_id, serial });
}
__name(revealPaymentRequestSerial, "revealPaymentRequestSerial");
var CUSTOMER_SESSION_SECONDS = 7 * 86400;
var EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
async function createAdminNotification(env, { key, event, severity = "info", title, message, targetType = null, targetId = null, details = {} }) {
  if (!key || !event || !title || !message) return false;
  try {
    const encryptedDetails = await encrypt(env, JSON.stringify(details || {}));
    const inserted = await env.DB.prepare(`INSERT INTO admin_notifications
      (notification_id,idempotency_key,event_type,severity,title,message,target_type,target_id,details_enc,status,created_at)
      VALUES(?,?,?,?,?,?,?,?,?,'unread',?) ON CONFLICT(idempotency_key) DO NOTHING`).bind(crypto.randomUUID(), String(key).slice(0, 180), String(event).slice(0, 80), ["info", "warning", "critical"].includes(severity) ? severity : "info", String(title).slice(0, 120), String(message).slice(0, 500), targetType ? String(targetType).slice(0, 40) : null, targetId ? String(targetId).slice(0, 180) : null, encryptedDetails, now()).run();
    return !!inserted?.meta?.changes;
  } catch (error) {
    console.error(JSON.stringify({ event: "admin_notification_write_failed", notification_type: String(event).replace(/[^a-zA-Z0-9_-]/g, "_").slice(0, 48), error_type: String(error?.name || "Error").slice(0, 32) }));
    return false;
  }
}
__name(createAdminNotification, "createAdminNotification");
function redactAdminNotificationDetails(value) {
  if (Array.isArray(value)) return value.map(redactAdminNotificationDetails);
  if (!value || typeof value !== "object") return value;
  const out = {};
  for (const [key, item] of Object.entries(value)) {
    if (/(?:email|phone|mobile|whatsapp|customer_name|contact|admin_note|public_note)/i.test(key)) continue;
    out[key] = redactAdminNotificationDetails(item);
  }
  return out;
}
__name(redactAdminNotificationDetails, "redactAdminNotificationDetails");
async function listAdminNotifications(env, { redactCustomerData = false } = {}) {
  const [rows, count] = await Promise.all([
    env.DB.prepare("SELECT notification_id,event_type,severity,title,message,target_type,target_id,details_enc,status,created_at,read_at,archived_at FROM admin_notifications WHERE status<>'archived' ORDER BY CASE severity WHEN 'critical' THEN 0 WHEN 'warning' THEN 1 ELSE 2 END,created_at DESC LIMIT 200").all(),
    env.DB.prepare("SELECT COUNT(*) AS c FROM admin_notifications WHERE status='unread'").first()
  ]);
  const notifications = [];
  for (const row of rows.results) {
    let details = {};
    try {
      details = JSON.parse(await decrypt(env, row.details_enc));
    } catch {
      details = { unavailable: true };
    }
    const { details_enc, ...item } = row;
    notifications.push({ ...item, details: redactCustomerData ? redactAdminNotificationDetails(details) : details });
  }
  return { notifications, unread_count: Number(count?.c || 0) };
}
__name(listAdminNotifications, "listAdminNotifications");
async function createOperationalAlert(env, type, severity, key, message, details = {}) {
  const alertId = crypto.randomUUID(), t = now();
  await env.DB.prepare(`INSERT INTO operational_alerts(alert_id,alert_type,severity,dedupe_key,message,details_json,status,created_at,updated_at)
    VALUES(?,?,?,?,?,?,'open',?,?) ON CONFLICT(dedupe_key) DO UPDATE SET severity=excluded.severity,message=excluded.message,details_json=excluded.details_json,updated_at=excluded.updated_at`).bind(alertId, String(type).slice(0, 80), ["info", "warning", "critical"].includes(severity) ? severity : "warning", String(key).slice(0, 180), String(message).slice(0, 240), JSON.stringify(details || {}).slice(0, 2e3), t, t).run();
  const existing = await env.DB.prepare("SELECT alert_id FROM operational_alerts WHERE dedupe_key=?").bind(String(key).slice(0, 180)).first();
  await createAdminNotification(env, { key: `operational-alert:${key}`, event: "operational_alert", severity, title: severity === "critical" ? "\u062A\u0646\u0628\u064A\u0647 \u062A\u0634\u063A\u064A\u0644\u064A \u062D\u0631\u062C" : severity === "warning" ? "\u062A\u0646\u0628\u064A\u0647 \u062A\u0634\u063A\u064A\u0644\u064A" : "\u0645\u0639\u0644\u0648\u0645\u0629 \u062A\u0634\u063A\u064A\u0644\u064A\u0629", message: String(message).slice(0, 500), targetType: "alert", targetId: existing?.alert_id || alertId, details: { alert_type: type, ...details || {} } });
  return existing?.alert_id || alertId;
}
__name(createOperationalAlert, "createOperationalAlert");
async function processManualSubscriptions(env) {
  const rows = await env.DB.prepare(`SELECT s.*,l.buyer_email,COALESCE(l.customer_phone,m.customer_phone) AS customer_phone,m.customer_name,m.customer_label,p.product_name FROM manual_subscriptions s
    JOIN licenses l ON l.license_id=s.license_id LEFT JOIN manual_license_metadata m ON m.license_id=l.license_id JOIN products p ON p.product_code=s.product_code
    WHERE s.status IN ('active','renewal_due','grace','past_due') ORDER BY s.period_end LIMIT 500`).all();
  const result = { scanned: rows.results.length, reminders: 0, grace: 0, expired: 0, cancelled: 0 };
  for (const s of rows.results) {
    const email = String(s.buyer_email || "").toLowerCase();
    const phone = s.customer_phone || null;
    const customerName = s.customer_name || s.customer_label || null;
    const contactDetails = { subscription_id: s.subscription_id, license_id: s.license_id, product_code: s.product_code, customer_name: customerName, customer_email: email || null, customer_phone: phone, period_end: s.period_end, plan_code: s.plan_code };
    const until = Number(s.period_end) - now();
    if (s.status === "active" && until <= 7 * 86400 && until > 86400 && !s.reminder_7d_at) {
      await createAdminNotification(env, { key: `sub-reminder-7d:${s.subscription_id}:${s.period_end}`, event: "subscription_reminder_7d", severity: "info", title: "\u0627\u0634\u062A\u0631\u0627\u0643 \u064A\u0642\u062A\u0631\u0628 \u0645\u0646 \u0627\u0644\u062A\u062C\u062F\u064A\u062F", message: `\u064A\u062A\u0628\u0642\u0649 \u0646\u062D\u0648 7 \u0623\u064A\u0627\u0645 \u0639\u0644\u0649 \u0646\u0647\u0627\u064A\u0629 \u0627\u0634\u062A\u0631\u0627\u0643 ${s.product_name}. \u0627\u0641\u062A\u062D \u062A\u0641\u0627\u0635\u064A\u0644 \u0627\u0644\u0625\u0634\u0639\u0627\u0631 \u0644\u0628\u064A\u0627\u0646\u0627\u062A \u0627\u0644\u062A\u0648\u0627\u0635\u0644.`, targetType: "subscription", targetId: s.subscription_id, details: contactDetails });
      await env.DB.prepare("UPDATE manual_subscriptions SET reminder_7d_at=?,updated_at=? WHERE subscription_id=? AND reminder_7d_at IS NULL").bind(now(), now(), s.subscription_id).run();
      result.reminders++;
    }
    if (["active", "renewal_due"].includes(s.status) && until <= 86400 && until > 0 && !s.reminder_1d_at) {
      await createAdminNotification(env, { key: `sub-reminder-1d:${s.subscription_id}:${s.period_end}`, event: "subscription_reminder_1d", severity: "warning", title: "\u0627\u0634\u062A\u0631\u0627\u0643 \u064A\u0646\u062A\u0647\u064A \u062E\u0644\u0627\u0644 24 \u0633\u0627\u0639\u0629", message: `\u0627\u0634\u062A\u0631\u0627\u0643 ${s.product_name} \u064A\u0642\u062A\u0631\u0628 \u0645\u0646 \u0627\u0644\u0627\u0646\u062A\u0647\u0627\u0621 \u062E\u0644\u0627\u0644 24 \u0633\u0627\u0639\u0629. \u0627\u0641\u062A\u062D \u062A\u0641\u0627\u0635\u064A\u0644 \u0627\u0644\u0625\u0634\u0639\u0627\u0631 \u0644\u0628\u064A\u0627\u0646\u0627\u062A \u0627\u0644\u062A\u0648\u0627\u0635\u0644.`, targetType: "subscription", targetId: s.subscription_id, details: contactDetails });
      await env.DB.prepare("UPDATE manual_subscriptions SET reminder_1d_at=?,updated_at=? WHERE subscription_id=? AND reminder_1d_at IS NULL").bind(now(), now(), s.subscription_id).run();
      result.reminders++;
    }
    if (s.status === "active" && until <= 7 * 86400 && until > 0) await env.DB.prepare("UPDATE manual_subscriptions SET status='renewal_due',updated_at=? WHERE subscription_id=? AND status='active'").bind(now(), s.subscription_id).run();
    if (until <= 0 && s.cancel_at_period_end) {
      const r = await env.DB.prepare("UPDATE manual_subscriptions SET status='cancelled',updated_at=? WHERE subscription_id=? AND status IN ('active','renewal_due','grace')").bind(now(), s.subscription_id).run();
      if (r.meta.changes) {
        await env.DB.prepare("UPDATE licenses SET expires_at=?,updated_at=? WHERE license_id=?").bind(s.period_end, now(), s.license_id).run();
        result.cancelled++;
      }
      continue;
    }
    if (until <= 0 && until >= -Number(s.grace_days || 0) * 86400 && s.status !== "grace") {
      const r = await env.DB.prepare("UPDATE manual_subscriptions SET status='grace',updated_at=? WHERE subscription_id=? AND status IN ('active','renewal_due','past_due')").bind(now(), s.subscription_id).run();
      if (r.meta.changes) result.grace++;
    }
    if (until < -Number(s.grace_days || 0) * 86400 && s.status !== "expired") {
      const r = await env.DB.prepare("UPDATE manual_subscriptions SET status='expired',updated_at=? WHERE subscription_id=? AND status NOT IN ('cancelled','refunded','expired')").bind(now(), s.subscription_id).run();
      if (r.meta.changes) {
        await env.DB.prepare("UPDATE licenses SET expires_at=?,updated_at=? WHERE license_id=?").bind(s.period_end, now(), s.license_id).run();
        await createAdminNotification(env, { key: `sub-expired:${s.subscription_id}:${s.period_end}`, event: "subscription_expired", severity: "warning", title: "\u0627\u0646\u062A\u0647\u0627\u0621 \u0627\u0634\u062A\u0631\u0627\u0643 \u0639\u0645\u064A\u0644", message: `\u0627\u0646\u062A\u0647\u0649 \u0627\u0634\u062A\u0631\u0627\u0643 ${s.product_name}. \u0627\u0641\u062A\u062D \u062A\u0641\u0627\u0635\u064A\u0644 \u0627\u0644\u0625\u0634\u0639\u0627\u0631 \u0644\u0628\u064A\u0627\u0646\u0627\u062A \u0627\u0644\u062A\u0648\u0627\u0635\u0644.`, targetType: "subscription", targetId: s.subscription_id, details: { ...contactDetails, status: "expired" } });
        result.expired++;
      }
    }
  }
  return result;
}
__name(processManualSubscriptions, "processManualSubscriptions");
async function backupDatabaseToB2(env, allowWhenDisabled = false) {
  if (!allowWhenDisabled && String(env.BACKUP_ENABLED || "").toLowerCase() !== "true") return { skipped: "BACKUP_ENABLED is not true" };
  if (!b2Config(env)) throw new Error("backup_storage_not_configured");
  const tableRows = await env.DB.prepare("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name").all();
  const schemaRows = await env.DB.prepare("SELECT type,name,sql FROM sqlite_master WHERE type IN ('table','index','trigger') AND sql IS NOT NULL AND name NOT LIKE 'sqlite_%' ORDER BY CASE type WHEN 'table' THEN 0 WHEN 'index' THEN 1 ELSE 2 END,name").all();
  const schema = schemaRows.results.filter((x) => x.name !== "_cf_KV");
  const tables = [];
  let totalRows = 0;
  for (const item of tableRows.results) {
    const name = String(item.name || "");
    if (!/^[A-Za-z_][A-Za-z0-9_]*$/.test(name) || name === "_cf_KV") continue;
    const rows = [];
    for (let offset = 0; ; offset += 500) {
      const page = await env.DB.prepare(`SELECT * FROM "${name}" LIMIT 500 OFFSET ?`).bind(offset).all();
      rows.push(...page.results);
      if (page.results.length < 500) break;
      if (rows.length > 1e5) throw new Error("backup_table_row_limit");
    }
    totalRows += rows.length;
    tables.push({ name, rows });
  }
  const backupId = crypto.randomUUID(), created = now();
  const json = JSON.stringify({ format: "hmz-d1-logical-backup-v1", created_at: created, database: "hmz-license-db", schema, tables });
  const gz = new CompressionStream("gzip");
  const writer = gz.writable.getWriter();
  await writer.write(enc.encode(json));
  await writer.close();
  const compressed = new Uint8Array(await new Response(gz.readable).arrayBuffer());
  const encrypted = await encrypt(env, b64(compressed));
  const bytes = enc.encode(encrypted), digest = await sha256bytes(bytes);
  const date = new Date(created * 1e3).toISOString().slice(0, 10);
  const key = `system-backups/${date}/${backupId}_json_enc`;
  await b2PutObject(env, key, bytes, "application/octet-stream");
  const check = await b2GetObject(env, key);
  if (!check) throw new Error("backup_verification_missing");
  const checkBytes = new Uint8Array(await check.arrayBuffer());
  if (await sha256bytes(checkBytes) !== digest) throw new Error("backup_integrity_mismatch");
  await env.DB.prepare("INSERT INTO backup_inventory(backup_id,object_key,sha256,size_bytes,table_count,row_count,created_at,verified_at,status) VALUES(?,?,?,?,?,?,?,?, 'verified')").bind(backupId, key, digest, bytes.length, tables.length, totalRows, created, now()).run();
  const old = await env.DB.prepare("SELECT backup_id,object_key FROM backup_inventory WHERE created_at<? ORDER BY created_at").bind(created - 30 * 86400).all();
  for (const item of old.results) {
    try {
      await b2DeleteObject(env, item.object_key);
      await env.DB.prepare("DELETE FROM backup_inventory WHERE backup_id=?").bind(item.backup_id).run();
    } catch {
      await createOperationalAlert(env, "backup_retention_failed", "warning", `backup-retention:${item.backup_id}`, "A backup older than the retention window could not be deleted", { backup_id: item.backup_id });
    }
  }
  return { backup_id: backupId, table_count: tables.length, row_count: totalRows, size_bytes: bytes.length, sha256: digest, verified: true };
}
__name(backupDatabaseToB2, "backupDatabaseToB2");
async function restoreBackupToTestDb(env, backupId) {
  const testDb = env.RESTORE_TEST_DB;
  if (!testDb || testDb === env.DB) throw new Error("restore_test_database_not_configured");
  const occupied = await testDb.prepare("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' AND name != '_cf_KV'").all();
  if ((occupied.results || []).length) throw new Error("restore_test_database_not_empty");
  const inventory = await env.DB.prepare("SELECT backup_id,object_key,sha256,size_bytes,table_count,row_count,status FROM backup_inventory WHERE backup_id=?").bind(backupId).first();
  if (!inventory || inventory.status !== "verified") throw new Error("verified_backup_not_found");
  const object = await b2GetObject(env, inventory.object_key);
  if (!object) throw new Error("backup_object_missing");
  const encryptedBytes = new Uint8Array(await object.arrayBuffer());
  if (encryptedBytes.byteLength !== inventory.size_bytes || await sha256bytes(encryptedBytes) !== inventory.sha256) throw new Error("backup_object_integrity_mismatch");
  const encryptedText = dec.decode(encryptedBytes);
  const compressedB64 = await decrypt(env, encryptedText);
  const compressed = unb64(compressedB64);
  const stream = new DecompressionStream("gzip");
  const writer = stream.writable.getWriter();
  await writer.write(compressed);
  await writer.close();
  const snapshot = JSON.parse(await new Response(stream.readable).text());
  if (!snapshot || snapshot.format !== "hmz-d1-logical-backup-v1" || snapshot.database !== "hmz-license-db" || !Array.isArray(snapshot.schema) || !Array.isArray(snapshot.tables)) throw new Error("backup_format_invalid");
  const tableDefs = snapshot.schema.filter((x) => x && x.type === "table" && x.name !== "_cf_KV");
  const dataTables = snapshot.tables;
  const safeName = (name) => typeof name === "string" && /^[A-Za-z_][A-Za-z0-9_]*$/.test(name) && !name.startsWith("sqlite_");
  if (tableDefs.length !== inventory.table_count || dataTables.length !== inventory.table_count) throw new Error("backup_table_count_mismatch");
  if (dataTables.reduce((n, t) => n + (Array.isArray(t.rows) ? t.rows.length : 0), 0) !== inventory.row_count) throw new Error("backup_row_count_mismatch");
  const defByName = new Map();
  for (const def of tableDefs) {
    if (!safeName(def.name) || typeof def.sql !== "string" || !/^CREATE TABLE\b/i.test(def.sql) || defByName.has(def.name)) throw new Error("backup_schema_invalid");
    defByName.set(def.name, def);
  }
  const dataByName = new Map();
  for (const item of dataTables) {
    if (!item || !safeName(item.name) || !Array.isArray(item.rows) || dataByName.has(item.name) || !defByName.has(item.name)) throw new Error("backup_table_data_invalid");
    dataByName.set(item.name, item);
  }
  if (dataByName.size !== defByName.size) throw new Error("backup_table_set_mismatch");
  const createdTables = [];
  let cleanupOrder = [];
  let restoreError = null;
  let verifiedTables = 0;
  let verifiedRows = 0;
  let schemaExtras = 0;
  try {
    for (const def of tableDefs) { await testDb.prepare(def.sql).run(); createdTables.push(def.name); }
    const pending = tableDefs.slice();
    const ordered = [];
    const resolved = new Set();
    while (pending.length) {
      let index = -1;
      for (let i = 0; i < pending.length; i++) {
        const deps = [...pending[i].sql.matchAll(/REFERENCES\s+([A-Za-z_][A-Za-z0-9_]*)/gi)].map((m) => m[1]).filter((name) => defByName.has(name) && name !== pending[i].name);
        if (deps.every((name) => resolved.has(name))) { index = i; break; }
      }
      if (index < 0) { ordered.push(...pending); break; }
      const next = pending.splice(index, 1)[0]; ordered.push(next); resolved.add(next.name);
    }
    cleanupOrder = ordered.map((x) => x.name);
    for (const def of ordered) {
      const table = dataByName.get(def.name);
      for (let offset = 0; offset < table.rows.length; offset += 40) {
        const statements = [];
        for (const row of table.rows.slice(offset, offset + 40)) {
          if (!row || typeof row !== "object" || Array.isArray(row)) throw new Error("backup_row_invalid");
          const columns = Object.keys(row);
          if (!columns.length || columns.some((c) => !/^[A-Za-z_][A-Za-z0-9_]*$/.test(c))) throw new Error("backup_column_invalid");
          const quoted = columns.map((c) => '"' + c + '"');
          const sql = 'INSERT INTO "' + def.name + '" (' + quoted.join(",") + ") VALUES (" + columns.map(() => "?").join(",") + ")";
          statements.push(testDb.prepare(sql).bind(...columns.map((c) => row[c])));
        }
        if (statements.length) await testDb.batch(statements);
      }
    }
    for (const item of snapshot.schema.filter((x) => x && (x.type === "index" || x.type === "trigger"))) {
      if (typeof item.sql !== "string" || !/^(CREATE (?:UNIQUE )?(?:INDEX|TRIGGER))\b/i.test(item.sql)) throw new Error("backup_schema_object_invalid");
      await testDb.prepare(item.sql).run(); schemaExtras++;
    }
    const actualTables = await testDb.prepare("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' AND name != '_cf_KV' ORDER BY name").all();
    if ((actualTables.results || []).length !== tableDefs.length) throw new Error("restore_table_count_mismatch");
    const normalize = (value) => {
      if (value instanceof Uint8Array) return Array.from(value);
      if (value instanceof ArrayBuffer) return Array.from(new Uint8Array(value));
      if (Array.isArray(value)) return value.map(normalize);
      if (value && typeof value === "object") { const out = {}; for (const key of Object.keys(value).sort()) out[key] = normalize(value[key]); return out; }
      return value;
    };
    const rowDigest = async (rows) => sha256hex(rows.map((row) => JSON.stringify(normalize(row))).sort().join("\n"));
    for (const item of dataTables) {
      const actual = await testDb.prepare('SELECT * FROM "' + item.name + '"').all();
      if ((actual.results || []).length !== item.rows.length) throw new Error("restore_row_count_mismatch_" + item.name);
      if (await rowDigest(actual.results || []) !== await rowDigest(item.rows)) throw new Error("restore_data_mismatch_" + item.name);
      verifiedTables++; verifiedRows += item.rows.length;
    }
    const foreignKeys = await testDb.prepare("PRAGMA foreign_key_check").all();
    if ((foreignKeys.results || []).length) throw new Error("restore_foreign_key_check_failed");
  } catch (error) { restoreError = error; }
  const cleanupErrors = [];
  const dropNames = (cleanupOrder.length ? cleanupOrder : createdTables).slice().reverse();
  for (const name of dropNames) { try { await testDb.prepare('DROP TABLE IF EXISTS "' + name + '"').run(); } catch { cleanupErrors.push(name); } }
  const leftovers = await testDb.prepare("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' AND name != '_cf_KV'").all();
  if (restoreError) throw restoreError;
  if (cleanupErrors.length || (leftovers.results || []).length) throw new Error("restore_test_cleanup_failed");
  return { verified: true, table_count: verifiedTables, row_count: verifiedRows, schema_objects: schemaExtras, sha256_verified: true, foreign_key_violations: 0, test_database_cleaned: true };
}
async function cleanupOperationalData(env) {
  const t = now();
  const [codes, sessions, portalAudit, sent, alerts, rateKeys] = await Promise.all([
    env.DB.prepare("DELETE FROM customer_verification_codes WHERE expires_at<? OR consumed_at<?").bind(t - 86400, t - 86400).run(),
    env.DB.prepare("DELETE FROM customer_sessions WHERE expires_at<? OR revoked_at<?").bind(t, t - 86400).run(),
    env.DB.prepare("DELETE FROM customer_portal_audit WHERE created_at<?").bind(t - 365 * 86400).run(),
    env.DB.prepare("DELETE FROM notification_outbox WHERE status='sent' AND sent_at<?").bind(t - 180 * 86400).run(),
    env.DB.prepare("DELETE FROM operational_alerts WHERE status='resolved' AND updated_at<?").bind(t - 365 * 86400).run(),
    env.DB.prepare("DELETE FROM rate_limits WHERE w<?").bind(Math.floor(t / 60) - 120).run()
  ]);
  return { expired_codes: codes.meta.changes, expired_sessions: sessions.meta.changes, old_portal_audit: portalAudit.meta.changes, old_sent_notifications: sent.meta.changes, old_resolved_alerts: alerts.meta.changes, old_rate_limit_keys: rateKeys.meta.changes };
}
__name(cleanupOperationalData, "cleanupOperationalData");
async function runScheduledTasks(env, scheduledTime, cron) {
  const out = {};
  out.customer_email_delivery = { enabled: false, reason: "disabled_by_product_decision" };
  try {
    out.subscriptions = await processManualSubscriptions(env);
  } catch {
    out.subscriptions = { error: "processing_failed" };
    await createOperationalAlert(env, "subscription_worker_failed", "critical", "subscription-worker", "Subscription lifecycle worker failed");
  }
  try {
    out.cleanup = await cleanupOperationalData(env);
  } catch {
    out.cleanup = { error: "cleanup_failed" };
    await createOperationalAlert(env, "operations_cleanup_failed", "warning", "operations-cleanup", "Scheduled operations cleanup failed");
  }
  if (cron === "0 3 * * *") {
    try {
      out.backup = await backupDatabaseToB2(env);
    } catch (e) {
      out.backup = { error: "backup_failed" };
      await createOperationalAlert(env, "database_backup_failed", "critical", "database-backup-daily", "Scheduled database backup failed", { error_code: String(e?.message || "unknown").slice(0, 80) });
    }
  }
  return out;
}
__name(runScheduledTasks, "runScheduledTasks");
async function adminPaymentInfo(env, admin2, method, code, body) {
  const app = CODE_RE.test(code) ? await getApp(env, code) : null;
  if (!app) return fail("UNKNOWN_PRODUCT");
  if (method === "GET") return J({ ok: true, product_code: code, payment_info: await readPaymentInfo(env, code) });
  if (method !== "POST") return fail("NOT_FOUND");
  const errors = [], current = await readPaymentInfo(env, code), updated = { ...current }, globalFields = {};
  for (const key of Object.keys(body)) {
    if (!PAYMENT_KEYS.includes(key)) {
      errors.push("unknown field: " + key);
      continue;
    }
    const value = body[key];
    if (typeof value !== "string" || value.length > 300) {
      errors.push(key + " must be text (max 300 characters)");
      continue;
    }
    updated[key] = value.trim();
    if (key !== "price") globalFields[key] = value.trim();
  }
  if (errors.length) return badRequest(errors);
  if (!Object.keys(body).length) return badRequest(["payment details are required"]);
  if (Object.hasOwn(body, "price")) await env.DB.prepare("INSERT INTO settings (k,v) VALUES (?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v").bind(paymentSettingKey(code), JSON.stringify({ ...updated, price: updated.price })).run();
  const map = { bank_name: ["bank_transfer", "provider_name"], bank_account: ["bank_transfer", "account_identifier"], instapay: ["instapay", "account_identifier"], wallet: ["mobile_wallet", "account_identifier"] };
  for (const [key, value] of Object.entries(globalFields)) {
    if (key === "whatsapp") await env.DB.prepare("INSERT INTO shared_payment_settings (setting_key,setting_value,updated_at) VALUES (?,?,?) ON CONFLICT(setting_key) DO UPDATE SET setting_value=excluded.setting_value,updated_at=excluded.updated_at").bind("whatsapp", value, now()).run();
    else if (map[key]) {
      const [methodCode, field] = map[key];
      await env.DB.prepare(`INSERT INTO shared_payment_settings (setting_key,setting_value,updated_at) VALUES (?,?,?) ON CONFLICT(setting_key) DO UPDATE SET setting_value=excluded.setting_value,updated_at=excluded.updated_at`).bind(key, value, now()).run();
      await env.DB.prepare(`UPDATE shared_payment_methods SET ${field}=?,updated_at=? WHERE method_code=?`).bind(value, now(), methodCode).run();
      await env.DB.prepare(`UPDATE manual_payment_methods SET ${field}=?,updated_at=? WHERE method_code=?`).bind(value, now(), methodCode).run();
    }
  }
  await audit(env, admin2, "payment_info_updated", "app", code, { fields: Object.keys(body), global_fields: Object.keys(globalFields) });
  return J({ ok: true, product_code: code, payment_info: await readPaymentInfo(env, code), shared: true });
}
__name(adminPaymentInfo, "adminPaymentInfo");
async function adminAppConfig(env, admin2, method, code, body) {
  const app = await getApp(env, code);
  if (!app) return fail("UNKNOWN_PRODUCT");
  if (method === "GET") {
    const stored2 = await getStoredAppConfig(env, code);
    return J({ ok: true, product_code: code, config_version: stored2.config_version, updated_at: stored2.updated_at, config: stored2.config });
  }
  if (method !== "POST") return fail("NOT_FOUND");
  if (body.expected_config_version !== void 0 && (!Number.isInteger(body.expected_config_version) || body.expected_config_version < 1)) return badRequest(["expected_config_version must be a positive integer"]);
  const stored = await getStoredAppConfig(env, code);
  if (body.expected_config_version !== void 0 && body.expected_config_version !== stored.config_version) return fail("CONFLICT", 409, { detail: "app configuration changed; reload before saving", current_config_version: stored.config_version });
  const patch = { ...body };
  delete patch.expected_config_version;
  const configSections = ["support", "links", "features", "client", "updates", "maintenance"];
  const unknown = Object.keys(patch).filter((k) => !configSections.includes(k));
  if (unknown.length) return badRequest(unknown.map((k) => "unknown config section: " + k));
  const malformed = Object.keys(patch).filter((k) => !plainObject(patch[k]));
  if (malformed.length) return badRequest(malformed.map((k) => k + " must be an object"));
  const merged = mergeAppConfig(stored.config, patch);
  const v = validateAppConfig(merged);
  if (v.errors) return badRequest(v.errors);
  const t = now(), nextVersion = stored.config_version + 1;
  await env.DB.prepare("INSERT INTO app_configs (product_code,config_json,config_version,created_at,updated_at) VALUES (?,?,?,?,?) ON CONFLICT(product_code) DO UPDATE SET config_json=excluded.config_json,config_version=excluded.config_version,updated_at=excluded.updated_at").bind(code, JSON.stringify(v.data), nextVersion, t, t).run();
  await audit(env, admin2, "app_config_updated", "app_config", code, { config_version: nextVersion, sections: Object.keys(patch) });
  return J({ ok: true, product_code: code, config_version: nextVersion, updated_at: t, config: v.data });
}
__name(adminAppConfig, "adminAppConfig");
async function resolveAdminRole(env, email) {
  const count = await env.DB.prepare("SELECT COUNT(*) AS c FROM admin_users").first();
  if (!count.c) return { role: "owner", bootstrap: true };
  const row = await env.DB.prepare("SELECT role,enabled FROM admin_users WHERE email=? COLLATE NOCASE").bind(email).first();
  return row && row.enabled ? { role: row.role, bootstrap: false } : null;
}
__name(resolveAdminRole, "resolveAdminRole");
function adminMay(role, method, path) {
  if (role === "owner") return true;
  if (role === "support") return method === "GET" && /^\/(?:me|stats|licenses|licenses\/[0-9a-f-]+|notifications)$/.test(path) || method === "POST" && (/^\/licenses\/[0-9a-f-]+\/devices\/[0-9a-f-]+\/deactivate$/.test(path) || /^\/notifications\/[0-9a-f-]+\/(?:read|archive)$/.test(path) || path === "/notifications/read-all");
  if (role === "finance") {
    if (method === "GET") return /^\/(?:me|stats|notifications|payment-requests|payment-requests\/[0-9a-f-]+(?:\/proofs\/[0-9a-f-]+)?|payment-info\/[A-Z][A-Z0-9]{1,11}|payment-methods\/[A-Z][A-Z0-9]{1,11}(?:\/\d+)?|manual-purchase-options\/[A-Z][A-Z0-9]{1,11}(?:\/\d+)?|shared-payment-methods(?:\/[a-z][a-z0-9_-]+)?|shared-payment-settings)$/.test(path);
    return /^\/(?:notifications\/[0-9a-f-]+\/(?:read|archive)|notifications\/read-all|payment-requests\/[0-9a-f-]+\/review|payment-info\/[A-Z][A-Z0-9]{1,11}|payment-methods\/[A-Z][A-Z0-9]{1,11}(?:\/\d+)?|manual-purchase-options\/[A-Z][A-Z0-9]{1,11}(?:\/\d+)?|shared-payment-methods(?:\/[a-z][a-z0-9_-]+)?|shared-payment-settings)$/.test(path);
  }
  if (role === "release_manager") {
    if (method === "POST" && /^\/updates\/[A-Z][A-Z0-9]{1,11}\/(?:upload-url|publish|storage-test)$/.test(path)) return true;
    if (method === "GET") return /^\/(?:me|stats|apps|updates(?:\/[A-Z][A-Z0-9]{1,11})?|app-config\/[A-Z][A-Z0-9]{1,11}|notifications)$/.test(path);
    return /^\/(?:updates(?:\/[A-Z][A-Z0-9]{1,11}(?:\/rollback)?|\/[A-Z][A-Z0-9]{1,11}\/\d+\/(?:revoke|promote))?|app-config\/[A-Z][A-Z0-9]{1,11})$/.test(path);
  }
  if (role === "readonly") return method === "GET" && /^\/(?:me|stats|apps|updates(?:\/[A-Z][A-Z0-9]{1,11})?|app-config\/[A-Z][A-Z0-9]{1,11}|diagnostics|alerts|backups|notifications)$/.test(path);
  return false;
}
__name(adminMay, "adminMay");
async function adminUsers(env, actor, method, body) {
  const count = await env.DB.prepare("SELECT COUNT(*) AS c FROM admin_users").first();
  if (method === "GET") return J({ ok: true, bootstrap_mode: !count.c, users: (await env.DB.prepare("SELECT email,role,enabled,created_by,created_at,updated_at FROM admin_users ORDER BY email").all()).results });
  if (method !== "POST") return fail("NOT_FOUND");
  const email = typeof body.email === "string" ? body.email.trim().toLowerCase() : "";
  const role = body.role;
  const enabled = body.enabled === void 0 ? true : body.enabled;
  if (!EMAIL_RE.test(email) || email.length > 254 || !["owner", "support", "finance", "release_manager", "readonly"].includes(role) || typeof enabled !== "boolean") return badRequest(["email, valid role and boolean enabled are required"]);
  if (!count.c) await env.DB.prepare("INSERT INTO admin_users(email,role,enabled,created_by,created_at,updated_at) VALUES(?,?,1,?,?,?)").bind(actor, "owner", actor, now(), now()).run();
  const old = await env.DB.prepare("SELECT role,enabled FROM admin_users WHERE email=? COLLATE NOCASE").bind(email).first();
  if (old && old.role === "owner" && (role !== "owner" || !enabled)) {
    const owners = await env.DB.prepare("SELECT COUNT(*) AS c FROM admin_users WHERE role='owner' AND enabled=1").first();
    if (owners.c <= 1) return fail("CONFLICT", 409, { detail: "The last enabled owner cannot be demoted or disabled." });
  }
  await env.DB.prepare(`INSERT INTO admin_users(email,role,enabled,created_by,created_at,updated_at) VALUES(?,?,?,?,?,?)
    ON CONFLICT(email) DO UPDATE SET role=excluded.role,enabled=excluded.enabled,updated_at=excluded.updated_at`).bind(email, role, enabled ? 1 : 0, actor, now(), now()).run();
  await audit(env, actor, "admin_user_upserted", "admin_user", email, { role, enabled });
  return J({ ok: true, email, role, enabled });
}
__name(adminUsers, "adminUsers");
async function admin(req, env, url) {
  const who = await verifyAccess(req, env);
  if (!who) return fail("FORBIDDEN");
  const m = req.method, p = url.pathname.replace("/api/v1/admin", "") || "/", a = who.email;
  if (!await rateLimit(env, req, "admin_api", m === "GET" ? 600 : 120, ":" + a.toLowerCase())) return fail("RATE_LIMITED");
  if (m !== "GET" && req.headers.get("x-hmz-admin") !== "1") return fail("FORBIDDEN");
  if (m !== "GET") {
    const o = req.headers.get("origin");
    if (m !== "POST" || o && o !== url.origin || !/^application\/json\b/i.test(req.headers.get("content-type") || "")) return fail("FORBIDDEN");
  }
  let b = {};
  if (m === "POST") {
    try {
      b = await readJson(req, 65536);
    } catch (e) {
      return fail(e.code || "INVALID_REQUEST");
    }
    if (!b || typeof b !== "object" || Array.isArray(b)) return fail("INVALID_REQUEST");
  }
  const access = await resolveAdminRole(env, a);
  if (!access || !adminMay(access.role, m, p)) return fail("FORBIDDEN");
  let x;
  if (p === "/users") return access.role === "owner" ? adminUsers(env, a, m, b) : fail("FORBIDDEN");
  if (x = /^\/app-config\/([A-Z][A-Z0-9]{1,11})$/.exec(p)) return adminAppConfig(env, a, m, x[1], b);
  if (p === "/shared-payment-methods") return adminSharedPaymentMethods(env, a, m, null, b);
  if (x = /^\/shared-payment-methods\/([a-z][a-z0-9_-]{1,31})$/.exec(p)) return adminSharedPaymentMethods(env, a, m, x[1], b);
  if (p === "/shared-payment-settings") return adminSharedPaymentSettings(env, a, m, b);
  if (x = /^\/payment-info\/([A-Z][A-Z0-9]{1,11})$/.exec(p)) return adminPaymentInfo(env, a, m, x[1], b);
  if (x = /^\/payment-methods\/([A-Z][A-Z0-9]{1,11})(?:\/(\d{1,12}))?$/.exec(p)) return adminPaymentMethods(env, a, m, x[1], x[2] === void 0 ? null : +x[2], b);
  if (x = /^\/manual-purchase-options\/([A-Z][A-Z0-9]{1,11})(?:\/(\d{1,12}))?$/.exec(p)) return adminManualOptions(env, a, m, x[1], x[2] === void 0 ? null : +x[2], b);
  if (p === "/payment-requests" && m === "GET") return J({ ok: true, payment_requests: await listAdminPaymentRequests(env, url) });
  if ((x = /^\/payment-requests\/([0-9a-f-]{36})\/proofs\/([0-9a-f-]{36})$/.exec(p)) && m === "GET") return adminDownloadPaymentProof(env, x[1], x[2]);
  if ((x = /^\/payment-requests\/([0-9a-f-]{36})\/review$/.exec(p)) && m === "POST") return reviewPaymentRequest(env, a, x[1], b);
  if ((x = /^\/payment-requests\/([0-9a-f-]{36})\/reveal-serial$/.exec(p)) && m === "POST") return revealPaymentRequestSerial(env, a, x[1]);
  if ((x = /^\/payment-requests\/([0-9a-f-]{36})$/.exec(p)) && m === "GET") return adminPaymentRequestDetail(env, x[1]);
  if (p === "/me") return J({ ok: true, email: a, role: access.role, bootstrap_mode: access.bootstrap });
  if (p === "/notifications" && m === "GET") {
    const result = await listAdminNotifications(env, { redactCustomerData: ["readonly", "release_manager"].includes(access.role) });
    return J({ ok: true, ...result });
  }
  if (p === "/notifications/read-all" && m === "POST") {
    const r = await env.DB.prepare("UPDATE admin_notifications SET status='read',read_at=COALESCE(read_at,?) WHERE status='unread'").bind(now()).run();
    await audit(env, a, "admin_notifications_read_all", "notification_center", null, { count: r.meta.changes });
    return J({ ok: true, updated: r.meta.changes });
  }
  if ((x = /^\/notifications\/([0-9a-f-]{36})\/(read|archive)$/.exec(p)) && m === "POST") {
    const t = now(), status = x[2] === "archive" ? "archived" : "read";
    const sql = status === "read" ? "UPDATE admin_notifications SET status='read',read_at=COALESCE(read_at,?) WHERE notification_id=? AND status<>'archived'" : "UPDATE admin_notifications SET status='archived',read_at=COALESCE(read_at,?),archived_at=? WHERE notification_id=? AND status<>'archived'";
    const args = status === "read" ? [t, x[1]] : [t, t, x[1]];
    const r = await env.DB.prepare(sql).bind(...args).run();
    if (!r.meta.changes) return fail("NOT_FOUND");
    await audit(env, a, "admin_notification_" + status, "notification", x[1], {});
    return J({ ok: true, status });
  }
  if (p === "/subscriptions" && m === "GET") return J({ ok: true, subscriptions: (await env.DB.prepare(`SELECT s.*,l.buyer_email,COALESCE(l.customer_phone,m.customer_phone) AS customer_phone FROM manual_subscriptions s JOIN licenses l ON l.license_id=s.license_id LEFT JOIN manual_license_metadata m ON m.license_id=l.license_id ORDER BY s.created_at DESC LIMIT 300`).all()).results });
  if ((x = /^\/subscriptions\/([0-9a-f-]{36})\/cancel$/.exec(p)) && m === "POST") {
    const r = await env.DB.prepare("UPDATE manual_subscriptions SET cancel_at_period_end=1,updated_at=? WHERE subscription_id=? AND status IN ('active','renewal_due','grace')").bind(now(), x[1]).run();
    if (!r.meta.changes) return fail("NOT_FOUND");
    await audit(env, a, "subscription_cancel_at_period_end", "subscription", x[1], {});
    return J({ ok: true, cancel_at_period_end: true });
  }
  if (p === "/alerts" && m === "GET") return J({ ok: true, alerts: (await env.DB.prepare(`SELECT * FROM operational_alerts ORDER BY CASE severity WHEN 'critical' THEN 0 WHEN 'warning' THEN 1 ELSE 2 END,created_at DESC LIMIT 200`).all()).results });
  if ((x = /^\/alerts\/([0-9a-f-]{36})\/(acknowledge|resolve)$/.exec(p)) && m === "POST") {
    const status = x[2] === "resolve" ? "resolved" : "acknowledged";
    const r = await env.DB.prepare("UPDATE operational_alerts SET status=?,updated_at=? WHERE alert_id=?").bind(status, now(), x[1]).run();
    if (!r.meta.changes) return fail("NOT_FOUND");
    await audit(env, a, "operational_alert_" + status, "alert", x[1], {});
    return J({ ok: true, status });
  }
  if (p === "/backups/restore-test" && m === "POST") {
    if (access.role !== "owner") return fail("FORBIDDEN");
    let backup = null;
    try {
      backup = await backupDatabaseToB2(env, true);
      if (!backup || !backup.verified || !backup.backup_id) throw new Error("backup_creation_not_verified");
      const restore = await restoreBackupToTestDb(env, backup.backup_id);
      await audit(env, a, "database_restore_test", "backup", backup.backup_id, { verified: true, table_count: restore.table_count, row_count: restore.row_count, test_database_cleaned: restore.test_database_cleaned });
      return J({ ok: true, backup, restore });
    } catch (e) {
      const raw = String(e?.message || "restore_test_failed");
      const detail = /^[a-z0-9_]{1,96}$/.test(raw) ? raw : "restore_test_failed";
      try { await audit(env, a, "database_restore_test_failed", "backup", backup?.backup_id || "unknown", { detail_code: detail }); } catch { }
      return J({ ok: false, code: "RESTORE_TEST_FAILED", message: "Backup restore validation failed.", detail_code: detail }, 503);
    }
  }
  if (p === "/backups" && m === "GET") return J({ ok: true, backups: (await env.DB.prepare("SELECT backup_id,object_key,sha256,size_bytes,table_count,row_count,created_at,verified_at,status,error_code FROM backup_inventory ORDER BY created_at DESC LIMIT 90").all()).results });
  if (p === "/backups/run" && m === "POST") {
    try {
      const backup = await backupDatabaseToB2(env, true);
      await audit(env, a, "database_backup_manual", "backup", backup.backup_id || "skipped", { verified: !!backup.verified });
      return J({ ok: true, backup });
    } catch (e) {
      await createOperationalAlert(env, "database_backup_failed", "critical", "database-backup-manual-" + Math.floor(now() / 3600), "Manual database backup failed", { error_code: String(e?.message || "unknown").slice(0, 80) });
      return fail("SERVER_ERROR", 500);
    }
  }
  if (p === "/diagnostics" && m === "GET") return diagnostics(env, url.origin);
  if (p === "/stats" && m === "GET") {
    const q = /* @__PURE__ */ __name((s, ...v) => env.DB.prepare(s).bind(...v).first(), "q"), t = now();
    const [tot, act, rev, g, mn, dev, pend] = await Promise.all([q("SELECT COUNT(*) c FROM licenses"), q("SELECT COUNT(*) c FROM licenses WHERE status='active' AND (expires_at IS NULL OR expires_at>?)", t), q("SELECT COUNT(*) c FROM licenses WHERE status='revoked'"), q("SELECT COUNT(*) c FROM licenses WHERE license_type='gumroad'"), q("SELECT COUNT(*) c FROM licenses WHERE license_type='manual'"), q("SELECT COUNT(*) c FROM license_devices WHERE status='active'"), q("SELECT COUNT(*) c FROM licenses WHERE gumroad_sync_status='pending'")]);
    const sales = await env.DB.prepare("SELECT license_id,product_code,issued_at,gumroad_sale_id FROM licenses WHERE license_type='gumroad' ORDER BY created_at DESC LIMIT 10").all();
    const wh = await env.DB.prepare("SELECT event_id,resource_name,processing_status,received_at FROM webhook_events ORDER BY received_at DESC LIMIT 10").all();
    const au = await env.DB.prepare("SELECT admin_id,action,target_type,target_id,timestamp FROM admin_audit_log ORDER BY id DESC LIMIT 10").all();
    return J({ ok: true, total: tot.c, active: act.c, revoked: rev.c, gumroad: g.c, manual: mn.c, active_devices: dev.c, pending_gumroad_sync: pend.c, recent_sales: sales.results, recent_webhooks: wh.results, recent_admin_actions: au.results });
  }
  if (p === "/licenses" && m === "GET") return J({ ok: true, licenses: await listLicenses(env, url) });
  if (p === "/licenses/manual" && m === "POST") return issueManual(env, a, b);
  if ((x = /^\/licenses\/([0-9a-f-]{36})$/.exec(p)) && m === "GET") return licenseDetail(env, x[1]);
  if ((x = /^\/licenses\/([0-9a-f-]{36})\/update$/.exec(p)) && m === "POST") return updateLicenseDetails(env, a, x[1], b);
  if ((x = /^\/licenses\/([0-9a-f-]{36})\/reveal-key$/.exec(p)) && m === "POST") return revealLicenseKey(env, a, x[1]);
  if ((x = /^\/licenses\/([0-9a-f-]{36})\/revoke$/.exec(p)) && m === "POST") return revokeLicense(env, a, x[1], b.reason);
  if ((x = /^\/licenses\/([0-9a-f-]{36})\/gumroad-retry$/.exec(p)) && m === "POST") {
    const lic = await env.DB.prepare("SELECT * FROM licenses WHERE license_id=? AND license_type='gumroad' AND gumroad_sync_status='pending'").bind(x[1]).first();
    if (!lic) return fail("NOT_FOUND");
    const r = await gDisable(env, lic);
    await audit(env, a, "gumroad_sync_retry", "license", lic.license_id, { done: r.done, error: r.error });
    return J({ ok: r.done, gumroad_sync_status: r.done ? "completed" : "pending", error: r.error });
  }
  if ((x = /^\/licenses\/([0-9a-f-]{36})\/devices\/([0-9a-f-]{36})\/deactivate$/.exec(p)) && m === "POST") {
    const r = await env.DB.prepare("UPDATE license_devices SET status='inactive',deactivated_at=? WHERE license_id=? AND device_record_id=? AND status='active'").bind(now(), x[1], x[2]).run();
    if (!r.meta.changes) return fail("DEVICE_NOT_REGISTERED");
    await audit(env, a, "device_deactivated", "license", x[1], { device_record_id: x[2] });
    return J({ ok: true });
  }
  if (p === "/webhooks" && m === "GET") return J({ ok: true, events: (await env.DB.prepare("SELECT event_id,resource_name,sale_id,product_code,received_at,processed_at,processing_status,error_message,attempts FROM webhook_events ORDER BY received_at DESC LIMIT 100").all()).results });
  if (p === "/webhooks/register" && m === "POST") {
    const r = await registerSubscriptions(env, url.origin);
    await audit(env, a, "webhook_register", "webhook", null, null);
    return r;
  }
  if ((x = /^\/webhooks\/([0-9a-f-]{36})\/retry$/.exec(p)) && m === "POST") {
    const row = await env.DB.prepare("SELECT * FROM webhook_events WHERE event_id=? AND processing_status='failed'").bind(x[1]).first();
    if (!row) return fail("NOT_FOUND");
    let r;
    try {
      r = await processGumroadEvent(env, JSON.parse(await decrypt(env, row.payload_enc)));
    } catch {
      r = { status: "failed", error: "processing_exception" };
    }
    await finishEvent(env, row.event_id, r);
    await audit(env, a, "webhook_retry", "webhook", row.event_id, { status: r.status });
    return J({ ok: r.status === "processed", status: r.status, error: r.error });
  }
  if (p === "/updates" && m === "GET") {
    const r = await env.DB.prepare("SELECT product_code,version,channel,published_at FROM update_manifests WHERE published=1 AND is_current=1").all();
    const apps = (await env.DB.prepare("SELECT product_code,product_name,enabled FROM products ORDER BY created_at,product_code").all()).results;
    return J({ ok: true, products: apps.map((c) => ({ product_code: c.product_code, product_name: c.product_name, enabled: !!c.enabled, current: r.results.find((y) => y.product_code === c.product_code) || null })) });
  }
  if (p === "/apps" || p.startsWith("/apps/") || p === "/gumroad-products" || p.startsWith("/gumroad-products/")) {
    const r = await adminApps(env, a, m, p, b);
    if (r) return r;
  }
  if ((x = /^\/updates\/([A-Z][A-Z0-9]{1,11})\/(\d+)\/(revoke|promote)$/.exec(p)) && m === "POST") return x[3] === "revoke" ? revokeUpdateRelease(env, a, x[1], Number(x[2])) : promoteUpdateRelease(env, a, x[1], Number(x[2]));
  if (x = /^\/updates\/([A-Z][A-Z0-9]{1,11})(?:\/(rollback))?$/.exec(p)) return adminUpdates(env, a, m, x[1], b, x[2]);
  if ((x = /^\/updates\/([A-Z][A-Z0-9]{1,11})\/(upload-url|publish)$/.exec(p)) && m === "POST") return x[2] === "upload-url" ? adminReleaseUploadUrl(env,a,x[1],b) : adminReleasePublish(env,a,x[1],b,url.origin);
  if ((x = /^\/updates\/([A-Z][A-Z0-9]{1,11})\/storage-test$/.exec(p)) && m === "POST") return runReleaseB2StorageSelfTest(env,a,x[1]);
  if (p === "/b2-storage-test" && m === "POST") return runB2StorageSelfTest(env, a);
  if (p === "/features" && m === "GET") {
    const product = String(url.searchParams.get("product_code") || "").toUpperCase();
    if (!/^[A-Z][A-Z0-9]{1,11}$/.test(product)) return fail("INVALID_PRODUCT");
    const settings = await env.DB.prepare("SELECT * FROM app_feature_settings WHERE product_code=?").bind(product).first();
    if (!settings) return fail("NOT_FOUND");
    const registry = await env.DB.prepare("SELECT * FROM feature_registry WHERE product_code=? ORDER BY feature_id").bind(product).all();
    const policies = await env.DB.prepare("SELECT * FROM feature_policies WHERE product_code=? ORDER BY feature_id,plan_code").bind(product).all();
    const pending = await env.DB.prepare("SELECT registry_version_id,registry_version,app_version,registry_hash,status,submitted_at,reviewed_at,reviewed_by,review_note FROM feature_registry_versions WHERE product_code=? ORDER BY submitted_at DESC LIMIT 30").bind(product).all();
    const overrides = await env.DB.prepare("SELECT override_id,feature_id,subject_type,subject_hash,enabled,limit_count,period,expires_at,note,created_by,created_at,updated_at FROM feature_access_overrides WHERE product_code=? ORDER BY updated_at DESC LIMIT 200").bind(product).all();
    return J({ok:true,settings,registry:registry.results,policies:policies.results,registry_versions:pending.results,overrides:overrides.results});
  }
  if (p === "/features/registry/sync" && m === "POST") {
    const product=String(b.product_code||"").toUpperCase(), appVersion=String(b.app_version||"").slice(0,64), items=b.registry;
    if(!/^[A-Z][A-Z0-9]{1,11}$/.test(product)||!appVersion||!Array.isArray(items)||items.length<1||items.length>300) return fail("INVALID_REGISTRY");
    const prod=await env.DB.prepare("SELECT product_code FROM products WHERE product_code=? AND enabled=1").bind(product).first(); if(!prod) return fail("UNKNOWN_PRODUCT");
    const clean=[]; const seen=new Set();
    for(const item of items){
      if(!item||typeof item!=="object") return fail("INVALID_REGISTRY_ITEM");
      const id=String(item.feature_id||""); if(!/^[a-z][a-z0-9_]{1,63}$/.test(id)||seen.has(id)) return fail("INVALID_FEATURE_ID"); seen.add(id);
      const kind=String(item.feature_kind||"toggle"); if(!["toggle","metered","hybrid"].includes(kind)) return fail("INVALID_FEATURE_KIND");
      const category=String(item.category||"general").slice(0,48);
      const name=item.name&&typeof item.name==="object"?item.name:{en:String(item.name||id)};
      const desc=item.description&&typeof item.description==="object"?item.description:{};
      if(JSON.stringify(name).length>2000||JSON.stringify(desc).length>4000) return fail("REGISTRY_TEXT_TOO_LONG");
      const definitionHash=String(item.definition_hash||""); if(definitionHash&&!/^[a-fA-F0-9]{64}$/.test(definitionHash)) return fail("INVALID_DEFINITION_HASH");
      clean.push({feature_id:id,name_json:JSON.stringify(name),description_json:JSON.stringify(desc),category,feature_kind:kind,definition_hash:definitionHash||hex(await crypto.subtle.digest("SHA-256",enc.encode(JSON.stringify({id,name,desc,category,kind}))))});
    }
    clean.sort((a,b)=>a.feature_id.localeCompare(b.feature_id));
    const manifest={product_code:product,app_version:appVersion,registry:clean};
    const registryHash=hex(await crypto.subtle.digest("SHA-256",enc.encode(JSON.stringify(manifest))));
    const old=await env.DB.prepare("SELECT registry_version_id,registry_version,status FROM feature_registry_versions WHERE product_code=? AND registry_hash=?").bind(product,registryHash).first();
    if(old) return J({ok:true,duplicate:true,registry_version_id:old.registry_version_id,registry_version:old.registry_version,status:old.status,registry_hash:registryHash});
    const max=await env.DB.prepare("SELECT COALESCE(MAX(registry_version),0) AS v FROM feature_registry_versions WHERE product_code=?").bind(product).first();
    const version=Number(max.v||0)+1, id=crypto.randomUUID(), t=now();
    await env.DB.prepare("INSERT INTO feature_registry_versions(registry_version_id,product_code,registry_version,app_version,registry_hash,manifest_json,status,submitted_at) VALUES(?,?,?,?,?,?, 'pending',?)").bind(id,product,version,appVersion,registryHash,JSON.stringify(manifest),t).run();
    await audit(env,a,"feature_registry_submitted","feature_registry_version",id,{product_code:product,registry_version:version,feature_count:clean.length,registry_hash:registryHash});
    return J({ok:true,registry_version_id:id,registry_version:version,status:"pending",registry_hash:registryHash,feature_count:clean.length});
  }
  if (p === "/features/registry/approve" && m === "POST") {
    if(access.role!=="owner") return fail("FORBIDDEN");
    const id=String(b.registry_version_id||""), note=String(b.review_note||"").slice(0,500);
    const v=await env.DB.prepare("SELECT * FROM feature_registry_versions WHERE registry_version_id=?").bind(id).first();
    if(!v||v.status!=="pending") return fail("REGISTRY_VERSION_NOT_PENDING",409);
    let manifest; try{manifest=JSON.parse(v.manifest_json);}catch{return fail("REGISTRY_MANIFEST_INVALID",500);}
    if(!Array.isArray(manifest.registry)||manifest.registry.length<1||manifest.registry.length>300) return fail("REGISTRY_MANIFEST_INVALID",500);
    const currentSettings=await env.DB.prepare("SELECT * FROM app_feature_settings WHERE product_code=?").bind(v.product_code).first();
    if(currentSettings&&currentSettings.approved_registry_version>0){const nextIds=new Set(manifest.registry.map(f=>f.feature_id));const currentFree=await env.DB.prepare("SELECT p.feature_id FROM feature_policies p JOIN feature_registry r ON r.product_code=p.product_code AND r.feature_id=p.feature_id WHERE p.product_code=? AND lower(p.plan_code)='free' AND p.enabled=1 AND r.status='active' AND r.global_enabled=1 AND r.registry_version<=?").bind(v.product_code,currentSettings.approved_registry_version).all();const requiredFree=JSON.parse(currentSettings.required_free_feature_ids_json||"[]");const missingRequired=requiredFree.filter(id=>!nextIds.has(id));if(missingRequired.length)return fail("REGISTRY_WOULD_REMOVE_REQUIRED_FREE_FEATURES",409,{missing_feature_ids:missingRequired});const protectedFree=new Set([...currentFree.results.map(f=>f.feature_id),...requiredFree]);const surviving=[...protectedFree].filter(id=>nextIds.has(id)).length;if(surviving<currentSettings.minimum_free_feature_count)return fail("REGISTRY_WOULD_BREAK_FREE_MINIMUM",409,{minimum:currentSettings.minimum_free_feature_count,surviving});}
    const t=now();
    for(const f of manifest.registry){
      await env.DB.prepare("INSERT INTO feature_registry(product_code,feature_id,name_json,description_json,category,feature_kind,status,global_enabled,definition_hash,first_seen_app_version,last_seen_app_version,registry_version,created_at,updated_at) VALUES(?,?,?,?,?,?, 'active',1,?,?,?,?,?,?) ON CONFLICT(product_code,feature_id) DO UPDATE SET name_json=excluded.name_json,description_json=excluded.description_json,category=excluded.category,feature_kind=excluded.feature_kind,status='active',definition_hash=excluded.definition_hash,last_seen_app_version=excluded.last_seen_app_version,registry_version=excluded.registry_version,updated_at=excluded.updated_at").bind(v.product_code,f.feature_id,f.name_json,f.description_json,f.category,f.feature_kind,f.definition_hash,manifest.app_version,manifest.app_version,v.registry_version,t,t).run();
    }
    await env.DB.prepare("UPDATE feature_registry SET status='deprecated',global_enabled=0,updated_at=? WHERE product_code=? AND registry_version<?").bind(t,v.product_code,v.registry_version).run();
    await env.DB.prepare("UPDATE feature_registry_versions SET status='approved',reviewed_at=?,reviewed_by=?,review_note=? WHERE registry_version_id=? AND status='pending'").bind(t,a,note,id).run();
    await env.DB.prepare("UPDATE app_feature_settings SET approved_registry_version=?,policy_version=policy_version+1,updated_by=?,updated_at=? WHERE product_code=?").bind(v.registry_version,a,t,v.product_code).run();
    await audit(env,a,"feature_registry_approved","feature_registry_version",id,{product_code:v.product_code,registry_version:v.registry_version,feature_count:manifest.registry.length});
    return J({ok:true,product_code:v.product_code,approved_registry_version:v.registry_version,feature_count:manifest.registry.length});
  }
  if(p==="/features/registry/reject"&&m==="POST"){
    if(access.role!=="owner")return fail("FORBIDDEN");
    const id=String(b.registry_version_id||""),note=String(b.review_note||"").slice(0,500);
    const v=await env.DB.prepare("SELECT registry_version_id,product_code,registry_version,status FROM feature_registry_versions WHERE registry_version_id=?").bind(id).first();
    if(!v||v.status!=="pending")return fail("REGISTRY_VERSION_NOT_PENDING",409);
    await env.DB.prepare("UPDATE feature_registry_versions SET status='rejected',reviewed_at=?,reviewed_by=?,review_note=? WHERE registry_version_id=? AND status='pending'").bind(now(),a,note,id).run();
    await audit(env,a,"feature_registry_rejected","feature_registry_version",id,{product_code:v.product_code,registry_version:v.registry_version});
    return J({ok:true,rejected:true,registry_version:v.registry_version});
  }
  if(p==="/features/registry/toggle"&&m==="POST"){
    const product=String(b.product_code||"").toUpperCase(),id=String(b.feature_id||""),enabled=b.global_enabled?1:0;
    if(!/^[A-Z][A-Z0-9]{1,11}$/.test(product)||!/^[a-z][a-z0-9_]{1,63}$/.test(id)||typeof b.global_enabled!=="boolean")return fail("INVALID_FEATURE_TOGGLE");
    const feature=await env.DB.prepare("SELECT feature_id,global_enabled FROM feature_registry WHERE product_code=? AND feature_id=? AND status='active'").bind(product,id).first();if(!feature)return fail("UNKNOWN_FEATURE");
    const settings=await env.DB.prepare("SELECT * FROM app_feature_settings WHERE product_code=?").bind(product).first();if(!settings)return fail("UNKNOWN_PRODUCT");
    if(!enabled&&feature.global_enabled===1){
      const remaining=await env.DB.prepare("SELECT COUNT(DISTINCT feature_id) c FROM (SELECT p.feature_id AS feature_id FROM feature_policies p JOIN feature_registry r ON r.product_code=p.product_code AND r.feature_id=p.feature_id WHERE p.product_code=? AND lower(p.plan_code)='free' AND p.enabled=1 AND p.feature_id<>? AND r.status='active' AND r.global_enabled=1 AND r.registry_version<=? UNION SELECT j.value AS feature_id FROM json_each(?) j JOIN feature_registry r ON r.product_code=? AND r.feature_id=j.value AND r.status='active' AND r.global_enabled=1 AND r.registry_version<=? WHERE j.value<>?)").bind(product,id,settings.approved_registry_version,settings.required_free_feature_ids_json,product,settings.approved_registry_version,id).first();
      if(Number(remaining.c||0)<settings.minimum_free_feature_count)return fail("MINIMUM_FREE_FEATURES_PROTECTED",409,{minimum:settings.minimum_free_feature_count,remaining:Number(remaining.c||0)});
    }
    const t=now();await env.DB.prepare("UPDATE feature_registry SET global_enabled=?,updated_at=? WHERE product_code=? AND feature_id=?").bind(enabled,t,product,id).run();
    await env.DB.prepare("UPDATE app_feature_settings SET policy_version=policy_version+1,updated_by=?,updated_at=? WHERE product_code=?").bind(a,t,product).run();
    await audit(env,a,"feature_global_toggle","feature",product+":"+id,{global_enabled:!!enabled});
    return J({ok:true,product_code:product,feature_id:id,global_enabled:!!enabled});
  }
  if (p === "/features/settings" && m === "POST") {
    const product=String(b.product_code||"").toUpperCase(), min=Number(b.minimum_free_feature_count), required=Array.isArray(b.required_free_feature_ids)?b.required_free_feature_ids:[];
    if(!/^[A-Z][A-Z0-9]{1,11}$/.test(product)||!Number.isInteger(min)||min<1||min>100||required.length>min||required.some(x=>typeof x!=="string")) return fail("INVALID_FEATURE_SETTINGS");
    const settings=await env.DB.prepare("SELECT * FROM app_feature_settings WHERE product_code=?").bind(product).first(); if(!settings) return fail("UNKNOWN_PRODUCT");
    const ids=[...new Set(required)]; if(ids.length!==required.length) return fail("DUPLICATE_REQUIRED_FEATURE");
    for(const id of ids){const f=await env.DB.prepare("SELECT feature_id FROM feature_registry WHERE product_code=? AND feature_id=? AND status='active' AND global_enabled=1 AND registry_version<=?").bind(product,id,settings.approved_registry_version).first();if(!f)return fail("REQUIRED_FEATURE_NOT_APPROVED",409,{feature_id:id});}
    const enabled=b.global_enabled===undefined?settings.global_enabled:(b.global_enabled?1:0);
    await env.DB.prepare("UPDATE app_feature_settings SET minimum_free_feature_count=?,required_free_feature_ids_json=?,global_enabled=?,policy_version=policy_version+1,updated_by=?,updated_at=? WHERE product_code=?").bind(min,JSON.stringify(ids),enabled,a,now(),product).run();
    await audit(env,a,"feature_settings_updated","product",product,{minimum_free_feature_count:min,required_free_feature_count:ids.length,global_enabled:!!enabled});
    return J({ok:true,product_code:product,minimum_free_feature_count:min,required_free_feature_ids:ids,global_enabled:!!enabled});
  }
  if (p === "/features/policy" && m === "POST") {
    const product=String(b.product_code||"").toUpperCase(), id=String(b.feature_id||""), plan=String(b.plan_code||"").toUpperCase(), enabled=b.enabled?1:0;
    const limit=b.limit_count===null||b.limit_count===undefined?null:Number(b.limit_count), period=String(b.period||"none"), scope=String(b.scope||"device"), offline=b.offline_allowed?1:0;
    if(!/^[A-Z][A-Z0-9]{1,11}$/.test(product)||!/^[a-z][a-z0-9_]{1,63}$/.test(id)||!["FREE","PRO"].includes(plan)||!["none","day","week","month","total"].includes(period)||!["device","license"].includes(scope)||(limit!==null&&(!Number.isInteger(limit)||limit<1||limit>1000000000))||(limit===null&&period!=="none")||(limit!==null&&period==="none")||(offline===1&&limit!==null)||(plan==="FREE"&&scope!=="device")) return fail("INVALID_FEATURE_POLICY");
    const f=await env.DB.prepare("SELECT feature_id FROM feature_registry WHERE product_code=? AND feature_id=? AND status='active' AND global_enabled=1").bind(product,id).first(); if(!f)return fail("UNKNOWN_FEATURE");
    const s=await env.DB.prepare("SELECT * FROM app_feature_settings WHERE product_code=?").bind(product).first(); if(!s)return fail("UNKNOWN_PRODUCT");
    if(plan==="FREE"&&enabled===0){const required=JSON.parse(s.required_free_feature_ids_json||"[]");if(required.includes(id))return fail("REQUIRED_FREE_FEATURE_LOCKED",409);}
    await env.DB.prepare("INSERT INTO feature_policies(product_code,feature_id,plan_code,enabled,limit_count,period,scope,offline_allowed,updated_by,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(product_code,feature_id,plan_code) DO UPDATE SET enabled=excluded.enabled,limit_count=excluded.limit_count,period=excluded.period,scope=excluded.scope,offline_allowed=excluded.offline_allowed,updated_by=excluded.updated_by,updated_at=excluded.updated_at").bind(product,id,plan.toLowerCase(),enabled,limit,period,scope,offline,a,now(),now()).run();
    await env.DB.prepare("UPDATE app_feature_settings SET policy_version=policy_version+1,updated_by=?,updated_at=? WHERE product_code=?").bind(a,now(),product).run();
    await audit(env,a,"feature_policy_updated","feature",product+":"+id,{plan_code:plan,enabled:!!enabled,limit_count:limit,period,scope,offline_allowed:!!offline});
    return J({ok:true,product_code:product,feature_id:id,plan_code:plan,enabled:!!enabled,limit_count:limit,period,scope,offline_allowed:!!offline});
  }
  if (p === "/features/override" && m === "POST") {
    if(access.role!=="owner") return fail("FORBIDDEN");
    const product=String(b.product_code||"").toUpperCase(), id=String(b.feature_id||""), subjectType=String(b.subject_type||""), subject=String(b.subject||""), enabled=b.enabled?1:0;
    const limit=b.limit_count===null||b.limit_count===undefined?null:Number(b.limit_count), period=String(b.period||"none"), expires=b.expires_at===null||b.expires_at===undefined?null:Number(b.expires_at), note=String(b.note||"").slice(0,500);
    if(!/^[A-Z][A-Z0-9]{1,11}$/.test(product)||!/^[a-z][a-z0-9_]{1,63}$/.test(id)||!["license","device"].includes(subjectType)||subject.length<3||subject.length>256||!["none","day","week","month","total"].includes(period)||(limit!==null&&(!Number.isInteger(limit)||limit<1||limit>1000000000))||(limit===null&&period!=="none")||(limit!==null&&period==="none")||(expires!==null&&(!Number.isInteger(expires)||expires<=now()))) return fail("INVALID_FEATURE_OVERRIDE");
    const f=await env.DB.prepare("SELECT feature_id FROM feature_registry WHERE product_code=? AND feature_id=? AND status='active'").bind(product,id).first(); if(!f)return fail("UNKNOWN_FEATURE");
    const subjectHash=hex(await crypto.subtle.digest("SHA-256",enc.encode((subjectType==="license"?subject.trim().toUpperCase():subject.trim())))), overrideId=crypto.randomUUID(), t=now();
    await env.DB.prepare("INSERT INTO feature_access_overrides(override_id,product_code,feature_id,subject_type,subject_hash,enabled,limit_count,period,expires_at,note,created_by,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(product_code,feature_id,subject_type,subject_hash) DO UPDATE SET enabled=excluded.enabled,limit_count=excluded.limit_count,period=excluded.period,expires_at=excluded.expires_at,note=excluded.note,updated_at=excluded.updated_at").bind(overrideId,product,id,subjectType,subjectHash,enabled,limit,period,expires,note,a,t,t).run();
    await audit(env,a,"feature_override_created","feature_override",overrideId,{product_code:product,feature_id:id,subject_type:subjectType,enabled:!!enabled,expires_at:expires});
    return J({ok:true,override_id:overrideId,product_code:product,feature_id:id,subject_type:subjectType,enabled:!!enabled,expires_at:expires});
  }
  if ((x=/^\/features\/override\/([0-9a-f-]{36})$/.exec(p)) && m==="POST") { if(access.role!=="owner")return fail("FORBIDDEN"); const d=await env.DB.prepare("DELETE FROM feature_access_overrides WHERE override_id=?").bind(x[1]).run(); if(!d.meta.changes)return fail("NOT_FOUND"); await audit(env,a,"feature_override_deleted","feature_override",x[1],{}); return J({ok:true,deleted:true}); }
  if (p === "/features/usage" && m === "GET") {
    const product=String(url.searchParams.get("product_code")||"").toUpperCase(); if(!/^[A-Z][A-Z0-9]{1,11}$/.test(product))return fail("INVALID_PRODUCT");
    const usage=await env.DB.prepare("SELECT feature_id,principal_type,window_key,SUM(used_count) AS used_count,COUNT(*) AS bucket_count,MAX(updated_at) AS updated_at FROM feature_usage_buckets WHERE product_code=? GROUP BY feature_id,principal_type,window_key ORDER BY updated_at DESC LIMIT 500").bind(product).all();
    const events=await env.DB.prepare("SELECT feature_id,outcome,COUNT(*) AS event_count,MAX(created_at) AS last_event_at FROM feature_usage_events WHERE product_code=? GROUP BY feature_id,outcome ORDER BY feature_id,outcome").bind(product).all();
    return J({ok:true,usage:usage.results,events:events.results});
  }
    return fail("NOT_FOUND");
}
__name(admin, "admin");
var PORTAL_DISABLED_HTML = `<!doctype html><html lang="ar" dir="rtl"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta name="referrer" content="no-referrer"><title>\u0628\u0648\u0627\u0628\u0629 \u0639\u0645\u0644\u0627\u0621 HMZ</title><style>body{font:16px system-ui,sans-serif;background:#f6f4f9;color:#222;margin:0;min-height:100vh;display:grid;place-items:center}.card{background:#fff;border:1px solid #ddd;border-radius:12px;padding:28px;max-width:620px;margin:20px;line-height:1.9}h1{font-size:24px;color:#5b2a86}p{margin:10px 0}</style></head><body><main class="card"><h1>\u0628\u0648\u0627\u0628\u0629 \u0627\u0644\u0639\u0645\u0644\u0627\u0621 \u0645\u0624\u062C\u0644\u0629 \u0645\u0624\u0642\u062A\u064B\u0627</h1><p>\u0646\u0639\u0645\u0644 \u0639\u0644\u0649 \u062A\u062C\u0647\u064A\u0632 \u0637\u0631\u064A\u0642\u0629 \u062A\u062D\u0642\u0642 \u0628\u062F\u064A\u0644\u0629 \u0644\u0627 \u062A\u0639\u062A\u0645\u062F \u0639\u0644\u0649 \u0627\u0644\u0628\u0631\u064A\u062F \u0627\u0644\u0625\u0644\u0643\u062A\u0631\u0648\u0646\u064A.</p><p>\u0644\u0644\u0627\u0633\u062A\u0641\u0633\u0627\u0631 \u0639\u0646 \u0627\u0644\u062A\u0631\u062E\u064A\u0635 \u0623\u0648 \u0637\u0644\u0628 \u0627\u0644\u062A\u062C\u062F\u064A\u062F \u0623\u0648 \u0645\u062A\u0627\u0628\u0639\u0629 \u0627\u0644\u062F\u0641\u0639\u060C \u062A\u0648\u0627\u0635\u0644 \u0645\u0639 \u062F\u0639\u0645 HMZ \u0639\u0628\u0631 \u0648\u0633\u064A\u0644\u0629 \u0627\u0644\u062A\u0648\u0627\u0635\u0644 \u0627\u0644\u0645\u0648\u0636\u062D\u0629 \u062F\u0627\u062E\u0644 \u0627\u0644\u062A\u0637\u0628\u064A\u0642\u060C \u0648\u0627\u062D\u062A\u0641\u0638 \u0628\u0628\u0631\u064A\u062F \u0627\u0644\u0634\u0631\u0627\u0621 \u0623\u0648 \u0627\u0644\u0631\u0642\u0645 \u0627\u0644\u062A\u0633\u0644\u0633\u0644\u064A \u0644\u0644\u062A\u0631\u062E\u064A\u0635.</p><p>\u0644\u0646 \u064A\u062A\u0645 \u0625\u062A\u0627\u062D\u0629 \u0628\u064A\u0627\u0646\u0627\u062A \u0623\u064A \u062A\u0631\u062E\u064A\u0635 \u062F\u0648\u0646 \u0627\u0644\u062A\u062D\u0642\u0642 \u0645\u0646 \u0645\u0644\u0643\u064A\u062A\u0647.</p></main></body></html>`;
var UI = `<!doctype html><html lang="ar" dir="rtl"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>HMZ License Admin</title><style>
:root{--p:#5b2a86;--b:#ddd;--bg:#f6f4f9}*{box-sizing:border-box}body{margin:0;font:15px system-ui,sans-serif;background:var(--bg);color:#222}header{background:var(--p);color:#fff;padding:12px 16px;display:flex;justify-content:space-between;gap:8px;flex-wrap:wrap}nav{display:flex;gap:6px;padding:8px;flex-wrap:wrap;background:#fff;border-bottom:1px solid var(--b)}nav button,button{background:var(--p);color:#fff;border:0;border-radius:6px;padding:8px 12px;cursor:pointer}nav button.on{outline:2px solid #000}button.g{background:#777}button.r{background:#b3261e}main{padding:12px;max-width:1100px;margin:auto}.card{background:#fff;border:1px solid var(--b);border-radius:8px;padding:12px;margin-bottom:12px;overflow-x:auto}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));gap:8px;margin-bottom:12px}.k{background:#fff;border:1px solid var(--b);border-radius:8px;padding:10px;text-align:center}.k b{display:block;font-size:22px}table{border-collapse:collapse;width:100%;font-size:13px}td,th{border-bottom:1px solid var(--b);padding:6px;text-align:start;white-space:nowrap}input,select,textarea{padding:8px;border:1px solid #bbb;border-radius:6px;width:100%;margin:3px 0}.row{display:flex;gap:8px;flex-wrap:wrap}.row>*{flex:1;min-width:140px}code{background:#eee;padding:2px 4px;border-radius:4px;direction:ltr;unicode-bidi:embed}.sr{font-size:18px;word-break:break-all}.err{color:#b3261e}.ok{color:#1b6e3c}.warn{background:#fff3cd;border-bottom:1px solid #e0c36a;padding:8px 16px;color:#5c4400}
</style></head><body><header><b>HMZ License Admin</b><span id="me"></span></header><div id="banner"></div><nav id="nav"></nav><main id="main"><p>\u062C\u0627\u0631\u064D \u0627\u0644\u062A\u062D\u0645\u064A\u0644\u2026</p><noscript>\u064A\u062A\u0637\u0644\u0628 \u0647\u0630\u0627 \u0627\u0644\u062C\u0632\u0621 \u062A\u0641\u0639\u064A\u0644 JavaScript.</noscript></main><script>
(function () {
  'use strict';
  var openAfter = null; // application to open after the next render of the applications view
  var apps = []; // loaded from the server (D1); never hard-coded
  var TABS = [['dash', '\u0644\u0648\u062D\u0629 \u0627\u0644\u062A\u062D\u0643\u0645'], ['apps', '\u0627\u0644\u062A\u0637\u0628\u064A\u0642\u0627\u062A \u0648\u0627\u0644\u0645\u0646\u062A\u062C\u0627\u062A'], ['cfg', '\u0625\u0639\u062F\u0627\u062F\u0627\u062A \u0627\u0644\u062A\u0637\u0628\u064A\u0642\u0627\u062A'], ['methods', '\u0625\u062F\u0627\u0631\u0629 \u0627\u0644\u062F\u0641\u0639 \u0648\u0627\u0644\u062E\u0637\u0637'], ['requests', '\u0637\u0644\u0628\u0627\u062A \u0627\u0644\u062F\u0641\u0639'], ['lic', '\u0627\u0644\u062A\u0631\u0627\u062E\u064A\u0635'], ['man', '\u0625\u0635\u062F\u0627\u0631 \u062A\u0631\u062E\u064A\u0635 \u064A\u062F\u0648\u064A'], ['upd', '\u0627\u0644\u062A\u062D\u062F\u064A\u062B\u0627\u062A'], ['subs', '\u0627\u0644\u0627\u0634\u062A\u0631\u0627\u0643\u0627\u062A'], ['notify', '\u0627\u0644\u0625\u0634\u0639\u0627\u0631\u0627\u062A'], ['ops', '\u0627\u0644\u062A\u0634\u063A\u064A\u0644 \u0648\u0627\u0644\u0646\u0633\u062E \u0627\u0644\u0627\u062D\u062A\u064A\u0627\u0637\u064A'], ['users', '\u0635\u0644\u0627\u062D\u064A\u0627\u062A \u0627\u0644\u0645\u0634\u0631\u0641\u064A\u0646'], ['features', '\u0627\u0644\u0645\u0632\u0627\u064A\u0627 \u0648\u0627\u0644\u0627\u0633\u062A\u062D\u0642\u0627\u0642\u0627\u062A'], ['wh', 'Webhooks \u0648\u0627\u0644\u062A\u0634\u062E\u064A\u0635']];
  var main = document.querySelector('#main');
  var nav = document.querySelector('#nav');
  var current = 'dash', currentAdminRole = '';
  async function loadApps() {
    var r = await api('/apps');
    apps = r.ok ? r.apps : [];
    return r;
  }
  function appOptions(onlyEnabled) {
    return apps.filter(function (a) { return !onlyEnabled || a.enabled; }).map(function (a) { return H('option', { value: a.product_code }, a.product_code + ' - ' + a.product_name + (a.enabled ? '' : ' (\u0645\u0639\u0637\u0651\u0644)')); });
  }

  // ---------- small DOM helpers (text is always inserted as text nodes) ----------
  function add(el, child) {
    if (Array.isArray(child)) { child.forEach(function (c) { add(el, c); }); return; }
    if (child === null || child === undefined || child === false) return;
    el.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  function H(tag, attrs) {
    var el = document.createElement(tag);
    var a = attrs || {};
    Object.keys(a).forEach(function (k) {
      if (k === 'on') { Object.keys(a.on).forEach(function (n) { el.addEventListener(n, a.on[n]); }); }
      else { el.setAttribute(k, a[k]); }
    });
    for (var i = 2; i < arguments.length; i++) add(el, arguments[i]);
    return el;
  }
  function D(t) { return t ? new Date(t * 1000).toISOString().slice(0, 16).replace('T', ' ') : '\u2014'; }
  function table(head, rows) {
    var t = H('table', {});
    t.append(H('tr', {}, head.map(function (h) { return H('th', {}, h); })));
    rows.forEach(function (r) { t.append(r instanceof Node ? r : H('tr', {}, r.map(function (c) { return H('td', {}, c); }))); });
    return t;
  }
  function card(title, body) { return H('div', { class: 'card' }, title ? H('h3', {}, title) : null, body); }
  function banner(msg) {
    var b = document.querySelector('#banner');
    b.replaceChildren(msg ? H('div', { class: 'warn' }, msg) : '');
  }

  // ---------- API client: every path/method below matches a route in the Worker admin API ----------
  async function api(path, method, body) {
    method = method || 'GET';
    var opt = { method: method, credentials: 'same-origin', headers: { 'x-hmz-admin': '1', 'accept': 'application/json' } };
    if (method !== 'GET') { opt.headers['content-type'] = 'application/json'; opt.body = JSON.stringify(body || {}); }
    var res;
    try { res = await fetch('/api/v1/admin' + path, opt); }
    catch (e) { return { ok: false, code: 'NETWORK', message: '\u062A\u0639\u0630\u0631 \u0627\u0644\u0627\u062A\u0635\u0627\u0644 \u0628\u0627\u0644\u0633\u064A\u0631\u0641\u0631' }; }
    var type = res.headers.get('content-type') || '';
    if (type.indexOf('application/json') < 0) { return { ok: false, code: 'SESSION', message: '\u0627\u0646\u062A\u0647\u062A \u0627\u0644\u062C\u0644\u0633\u0629 \u0623\u0648 \u0631\u064F\u0641\u0636 \u0627\u0644\u0648\u0635\u0648\u0644\u060C \u0623\u0639\u062F \u062A\u062D\u0645\u064A\u0644 \u0627\u0644\u0635\u0641\u062D\u0629 \u0648\u0633\u062C\u0651\u0644 \u0627\u0644\u062F\u062E\u0648\u0644 \u0645\u0646 \u062C\u062F\u064A\u062F' }; }
    var j;
    try { j = await res.json(); } catch (e) { return { ok: false, code: 'BAD_JSON', message: '\u0631\u062F \u063A\u064A\u0631 \u0635\u0627\u0644\u062D \u0645\u0646 \u0627\u0644\u0633\u064A\u0631\u0641\u0631' }; }
    if (!res.ok) { j.ok = false; }
    j.status = res.status;
    return j;
  }
  function why(r) { return r.message || r.code || '\u062E\u0637\u0623 \u063A\u064A\u0631 \u0645\u0639\u0631\u0648\u0641'; }
  function fail(msg, name) {
    main.replaceChildren(H('div', { class: 'card' }, H('p', { class: 'err' }, msg), H('button', { on: { click: function () { show(name || current); } } }, '\u0625\u0639\u0627\u062F\u0629 \u0627\u0644\u0645\u062D\u0627\u0648\u0644\u0629')));
  }

  // ---------- navigation ----------
  function renderNav() {
    var buttons = TABS.map(function (t) {
      return H('button', { class: t[0] === current ? 'on' : '', on: { click: function () { show(t[0]); } } }, t[1]);
    });
    nav.replaceChildren.apply(nav, buttons);
  }
  async function show(name) {
    current = name;
    renderNav();
    main.replaceChildren(H('p', {}, '\u062C\u0627\u0631\u064D \u0627\u0644\u062A\u062D\u0645\u064A\u0644\u2026'));
    try { await loadApps(); await views[name](); }
    catch (e) { fail('\u062D\u062F\u062B \u062E\u0637\u0623 \u063A\u064A\u0631 \u0645\u062A\u0648\u0642\u0639 \u0641\u064A \u0647\u0630\u0627 \u0627\u0644\u0642\u0633\u0645: ' + (e && e.message ? e.message : 'unknown'), name); }
  }

  // ---------- view: dashboard ----------
  var views = {};
  views.features = async function () {
    var product=apps.length?apps[0].product_code:"";
    var shell=H('div',{}), top=H('div',{class:'card'},H('h3',{},'إدارة المزايا والاستحقاقات'));
    var pick=H('select',{});apps.forEach(function(x){pick.append(H('option',{value:x.product_code},x.product_code+' — '+x.product_name));});
    var reload=H('button',{},'تحميل');top.append(H('div',{class:'row'},pick,reload));shell.append(top);
    async function load(){
      product=pick.value;var r=await api('/features?product_code='+encodeURIComponent(product));
      if(!r.ok){return fail('تعذر تحميل بيانات المزايا: '+why(r),'features');}
      var s=r.settings,registry=r.registry||[],policies=r.policies||[],pending=r.registry_versions||[];
      var req=JSON.parse(s.required_free_feature_ids_json||'[]');
      var min=H('input',{type:'number',min:'1',max:'100',value:String(s.minimum_free_feature_count)});
      var reqInput=H('input',{type:'text',value:req.join(',') ,placeholder:'feature_id, feature_id'});
      var global=H('input',{type:'checkbox'});global.checked=!!s.global_enabled;
      var save=H('button',{},'حفظ إعدادات المجانية');
      save.addEventListener('click',async function(){
        var ids=reqInput.value.split(',').map(function(x){return x.trim();}).filter(Boolean);
        var z=await api('/features/settings','POST',{product_code:product,minimum_free_feature_count:Number(min.value),required_free_feature_ids:ids,global_enabled:global.checked});
        if(!z.ok){return alert('فشل الحفظ: '+why(z));}alert('تم حفظ الإعدادات');load();
      });
      var settingsCard=card('إعدادات التطبيق',H('div',{class:'row'},
        H('label',{},'الحد الأدنى للمزايا المجانية',min),
        H('label',{},'المزايا المجانية الإلزامية (IDs)',reqInput),
        H('label',{},'تفعيل نظام المزايا للتطبيق',global),save,
        H('p',{},'المعتمد حاليًا: Registry v'+s.approved_registry_version+' | Policy v'+s.policy_version)));
      var rows=registry.map(function(f){
        var free=policies.find(function(p){return p.feature_id===f.feature_id&&p.plan_code==='free';})||{};
        var pro=policies.find(function(p){return p.feature_id===f.feature_id&&p.plan_code==='pro';})||{};
        function chk(v){var x=H('input',{type:'checkbox'});x.checked=!!v;return x;}
        function sel(values,v){var x=H('select',{});values.forEach(function(a){x.append(H('option',{value:a[0]},a[1]));});x.value=v||values[0][0];return x;}
        var fe=chk(free.enabled),pe=chk(pro.enabled),glob=chk(f.global_enabled),lim=H('input',{type:'number',min:'1',placeholder:'غير محدود',value:free.limit_count||''}),per=sel([['none','بدون فترة'],['day','يومي'],['week','أسبوعي'],['month','شهري'],['total','إجمالي']],free.period),scope=sel([['device','لكل جهاز']],free.scope),off=chk(free.offline_allowed),plim=H('input',{type:'number',min:'1',placeholder:'غير محدود',value:pro.limit_count||''}),pper=sel([['none','بدون فترة'],['day','يومي'],['week','أسبوعي'],['month','شهري'],['total','إجمالي']],pro.period),pscope=sel([['device','لكل جهاز'],['license','لكل ترخيص']],pro.scope),poff=chk(pro.offline_allowed);
        var saveF=H('button',{},'حفظ Free'),saveP=H('button',{},'حفظ Pro'),saveG=H('button',{},'حفظ الحالة العامة');saveG.addEventListener('click',async function(){var z=await api('/features/registry/toggle','POST',{product_code:product,feature_id:f.feature_id,global_enabled:glob.checked});if(!z.ok)alert('الحالة العامة: '+why(z));else load();});
        saveF.addEventListener('click',async function(){var z=await api('/features/policy','POST',{product_code:product,feature_id:f.feature_id,plan_code:'FREE',enabled:fe.checked,limit_count:lim.value?Number(lim.value):null,period:per.value,scope:scope.value,offline_allowed:off.checked});if(!z.ok)alert('Free: '+why(z));else{alert('تم حفظ Free');load();}});
        saveP.addEventListener('click',async function(){var z=await api('/features/policy','POST',{product_code:product,feature_id:f.feature_id,plan_code:'PRO',enabled:pe.checked,limit_count:plim.value?Number(plim.value):null,period:pper.value,scope:pscope.value,offline_allowed:poff.checked});if(!z.ok)alert('Pro: '+why(z));else{alert('تم حفظ Pro');load();}});
        return H('tr',{},H('td',{},f.feature_id),H('td',{},JSON.parse(f.name_json||'{}').ar||JSON.parse(f.name_json||'{}').en||f.feature_id),H('td',{},f.status),H('td',{},glob),H('td',{},saveG),H('td',{},fe),H('td',{},lim),H('td',{},per),H('td',{},scope),H('td',{},off),H('td',{},pe),H('td',{},plim),H('td',{},pper),H('td',{},pscope),H('td',{},poff),H('td',{},saveF,saveP));
      });
      var tableCard=card('سجل المزايا والسياسات',table(['Feature ID','الاسم','الحالة','عام','حفظ الحالة','Free','حد Free','فترة Free','نطاق Free','Offline Free','Pro','حد Pro','فترة Pro','نطاق Pro','Offline Pro','حفظ'],rows));
      var pendRows=pending.map(function(v){var b=H('button',{},'اعتماد'),reject=H('button',{},'رفض');b.disabled=v.status!=='pending';reject.disabled=v.status!=='pending';b.addEventListener('click',async function(){if(!confirm('اعتماد Registry v'+v.registry_version+'؟'))return;var z=await api('/features/registry/approve','POST',{registry_version_id:v.registry_version_id,review_note:'Approved from admin UI'});if(!z.ok)alert('فشل الاعتماد: '+why(z));else{alert('تم اعتماد سجل المزايا');load();}});reject.addEventListener('click',async function(){if(!confirm('رفض Registry v'+v.registry_version+'؟'))return;var z=await api('/features/registry/reject','POST',{registry_version_id:v.registry_version_id,review_note:'Rejected from admin UI'});if(!z.ok)alert('فشل الرفض: '+why(z));else{alert('تم رفض السجل');load();}});return H('tr',{},H('td',{},v.registry_version),H('td',{},v.app_version),H('td',{},v.registry_hash),H('td',{},v.status),H('td',{},b,reject));});
      var pendingCard=card('سجلات Registry المرسلة',table(['الإصدار','نسخة التطبيق','Hash','الحالة','إجراء'],pendRows));
      var usage=await api('/features/usage?product_code='+encodeURIComponent(product));
      var usageCard=card('استهلاك المزايا',usage.ok?table(['Feature','نوع الحساب','الفترة','الاستخدام','عدد السجلات'],(usage.usage||[]).map(function(x){return [x.feature_id,x.principal_type,x.window_key,x.used_count,x.bucket_count];})):H('p',{},'تعذر تحميل الاستخدام'));
      var featurePick=H('select',{});registry.forEach(function(f){featurePick.append(H('option',{value:f.feature_id},f.feature_id));});
      var subjectType=H('select',{});subjectType.append(H('option',{value:'license'},'سيريال الترخيص'),H('option',{value:'device'},'معرّف الجهاز'));
      var subjectInput=H('input',{type:'text',placeholder:'أدخل السيريال أو Device ID'}),overrideEnabled=H('input',{type:'checkbox'});overrideEnabled.checked=true;
      var overrideLimit=H('input',{type:'number',min:'1',placeholder:'بدون حد'}),overridePeriod=H('select',{});
      [['none','بدون فترة'],['day','يومي'],['week','أسبوعي'],['month','شهري'],['total','إجمالي']].forEach(function(a){overridePeriod.append(H('option',{value:a[0]},a[1]));});
      var overrideExpiry=H('input',{type:'number',placeholder:'انتهاء Unix timestamp (اختياري)'}),overrideNote=H('input',{type:'text',placeholder:'ملاحظة إدارية'});
      var addOverride=H('button',{},'حفظ الاستثناء');
      addOverride.addEventListener('click',async function(){var lim=overrideLimit.value?Number(overrideLimit.value):null,period=overridePeriod.value;if((lim===null&&period!=='none')||(lim!==null&&period==='none'))return alert('حدد فترة مع حد الاستخدام، أو اختر بدون حد.');var z=await api('/features/override','POST',{product_code:product,feature_id:featurePick.value,subject_type:subjectType.value,subject:subjectInput.value,enabled:overrideEnabled.checked,limit_count:lim,period:period,expires_at:overrideExpiry.value?Number(overrideExpiry.value):null,note:overrideNote.value});if(!z.ok)return alert('فشل حفظ الاستثناء: '+why(z));alert('تم حفظ الاستثناء');load();});
      var overrideRows=(r.overrides||[]).map(function(o){var del=H('button',{},'حذف');del.addEventListener('click',async function(){if(!confirm('حذف هذا الاستثناء؟'))return;var z=await api('/features/override/'+o.override_id,'POST',{});if(!z.ok)alert('فشل الحذف: '+why(z));else load();});return H('tr',{},H('td',{},o.feature_id),H('td',{},o.subject_type),H('td',{},o.subject_hash.slice(0,12)+'…'),H('td',{},o.enabled?'مسموح':'محظور'),H('td',{},o.limit_count||'غير محدود'),H('td',{},o.period),H('td',{},o.expires_at||'بدون'),H('td',{},del));});
      var overrideCard=card('الاستثناءات الفردية',H('div',{},H('div',{class:'row'},featurePick,subjectType,subjectInput,H('label',{},'تفعيل',overrideEnabled),overrideLimit,overridePeriod,overrideExpiry,overrideNote,addOverride),table(['Feature','نوع المعرّف','بصمة المعرّف','الحالة','الحد','الفترة','ينتهي','إجراء'],overrideRows))); 
      shell.replaceChildren(settingsCard,pendingCard,tableCard,usageCard,overrideCard);main.replaceChildren(shell);
    }
    reload.addEventListener('click',load);pick.addEventListener('change',load);await load();
  };

  views.dash = async function () {
    var s = await api('/stats');
    if (!s.ok) { return fail('\u062A\u0639\u0630\u0631 \u062A\u062D\u0645\u064A\u0644 \u0644\u0648\u062D\u0629 \u0627\u0644\u062A\u062D\u0643\u0645: ' + why(s), 'dash'); }
    var kpis = [['\u0627\u0644\u0625\u062C\u0645\u0627\u0644\u064A', s.total], ['\u0646\u0634\u0637\u0629', s.active], ['\u0645\u0644\u063A\u0627\u0629', s.revoked], ['Gumroad', s.gumroad], ['\u064A\u062F\u0648\u064A\u0629', s.manual], ['\u0623\u062C\u0647\u0632\u0629 \u0646\u0634\u0637\u0629', s.active_devices], ['\u0645\u0632\u0627\u0645\u0646\u0629 \u0645\u0639\u0644\u0651\u0642\u0629', s.pending_gumroad_sync]];
    main.replaceChildren(
      H('div', { class: 'grid' }, kpis.map(function (k) { return H('div', { class: 'k' }, H('b', {}, k[1]), k[0]); })),
      card('\u0622\u062E\u0631 \u0627\u0644\u0645\u0628\u064A\u0639\u0627\u062A', table(['\u0627\u0644\u0645\u0646\u062A\u062C', '\u0627\u0644\u062A\u0627\u0631\u064A\u062E', 'Sale'], s.recent_sales.map(function (x) { return [x.product_code, D(x.issued_at), x.gumroad_sale_id || '\u2014']; }))),
      card('\u0622\u062E\u0631 \u0623\u062D\u062F\u0627\u062B Webhook', table(['\u0627\u0644\u062D\u062F\u062B', '\u0627\u0644\u062D\u0627\u0644\u0629', '\u0627\u0644\u0648\u0642\u062A'], s.recent_webhooks.map(function (x) { return [x.resource_name, x.processing_status, D(x.received_at)]; }))),
      card('\u0622\u062E\u0631 \u0625\u062C\u0631\u0627\u0621\u0627\u062A \u0627\u0644\u0625\u062F\u0627\u0631\u0629', table(['\u0627\u0644\u0645\u0634\u0631\u0641', '\u0627\u0644\u0625\u062C\u0631\u0627\u0621', '\u0627\u0644\u0648\u0642\u062A'], s.recent_admin_actions.map(function (x) { return [x.admin_id, x.action, D(x.timestamp)]; })))
    );
  };

  // ---------- view: applications + Gumroad products ----------
  function yesno(v) { return v ? '\u0646\u0639\u0645' : '\u0644\u0627'; }
  views.apps = async function () {
    var msg = H('p', {});
    var detail = H('div', {});
    // --- create application ---
    var nc = H('input', { placeholder: 'product_code (\u0645\u062B\u0627\u0644 NEWAPP) - \u062B\u0627\u0628\u062A \u0628\u0639\u062F \u0627\u0644\u0625\u0646\u0634\u0627\u0621' });
    var nn = H('input', { placeholder: '\u0627\u0633\u0645 \u0627\u0644\u062A\u0637\u0628\u064A\u0642' });
    var nd = H('textarea', { placeholder: '\u0648\u0635\u0641 \u0627\u0644\u062A\u0637\u0628\u064A\u0642' });
    var nh = H('input', { placeholder: 'https://\u2026 \u0627\u0644\u0635\u0641\u062D\u0629 \u0627\u0644\u0631\u0626\u064A\u0633\u064A\u0629 (\u0627\u062E\u062A\u064A\u0627\u0631\u064A)' });
    var create = H('button', { on: { click: async function () {
      var body = { product_code: nc.value.trim().toUpperCase(), product_name: nn.value, description: nd.value, homepage_url: nh.value };
      var r = await api('/apps', 'POST', body);
      if (!r.ok) { msg.textContent = '\u062A\u0639\u0630\u0631 \u0625\u0646\u0634\u0627\u0621 \u0627\u0644\u062A\u0637\u0628\u064A\u0642: ' + (r.errors && r.errors.length ? r.errors.join(' | ') : (r.detail || why(r))); return; }
      openAfter = r.app.product_code;
      await show('apps');
    } } }, '\u0625\u0646\u0634\u0627\u0621 \u062A\u0637\u0628\u064A\u0642');
    var rows = apps.map(function (a) {
      return [H('button', { class: 'g', on: { click: function () { openApp(a.product_code); } } }, '\u0625\u062F\u0627\u0631\u0629'), a.product_code, a.product_name, a.enabled ? '\u0645\u0641\u0639\u0651\u0644' : '\u0645\u0639\u0637\u0651\u0644',
        a.gumroad_products, a.licenses, a.active_devices, a.current_version || '\u2014'];
    });
    async function openApp(code) {
      var r = await api('/apps/' + code);
      if (!r.ok) { detail.replaceChildren(H('p', { class: 'err' }, '\u062A\u0639\u0630\u0631 \u062A\u062D\u0645\u064A\u0644 \u0627\u0644\u062A\u0637\u0628\u064A\u0642: ' + why(r))); return; }
      var a = r.app;
      var dmsg = H('p', {});
      var en = H('input', { value: a.product_name });
      var ed = H('textarea', {}, a.description || '');
      var eh = H('input', { value: a.homepage_url || '', placeholder: 'https://\u2026' });
      async function save(extra) {
        var body = extra || { product_name: en.value, description: ed.value, homepage_url: eh.value };
        var x = await api('/apps/' + code, 'POST', body);
        if (!x.ok) { dmsg.textContent = '\u0641\u0634\u0644 \u0627\u0644\u062D\u0641\u0638: ' + (x.errors && x.errors.length ? x.errors.join(' | ') : why(x)); return; }
        openAfter = code;
        await show('apps');
      }
      var toggle = H('button', { class: a.enabled ? 'r' : '', on: { click: async function () {
        var text = a.enabled ? '\u062A\u0639\u0637\u064A\u0644 \u0627\u0644\u062A\u0637\u0628\u064A\u0642 \u064A\u0648\u0642\u0641 \u0627\u0644\u062A\u0641\u0639\u064A\u0644 \u0648\u0627\u0644\u062A\u062D\u0642\u0642 \u0648\u062A\u062D\u062F\u064A\u062B\u0627\u062A\u0647 \u0645\u0624\u0642\u062A\u0627\u064B \u0645\u0639 \u0628\u0642\u0627\u0621 \u0643\u0644 \u0627\u0644\u0628\u064A\u0627\u0646\u0627\u062A. \u0645\u062A\u0627\u0628\u0639\u0629\u061F' : '\u0625\u0639\u0627\u062F\u0629 \u062A\u0641\u0639\u064A\u0644 \u0627\u0644\u062A\u0637\u0628\u064A\u0642\u061F';
        if (!confirm(text)) return;
        save({ enabled: !a.enabled });
      } } }, a.enabled ? '\u062A\u0639\u0637\u064A\u0644 \u0627\u0644\u062A\u0637\u0628\u064A\u0642' : '\u0625\u0639\u0627\u062F\u0629 \u062A\u0641\u0639\u064A\u0644 \u0627\u0644\u062A\u0637\u0628\u064A\u0642');
      // --- Gumroad products of this application ---
      var gid = H('input', { placeholder: 'Gumroad product_id' });
      var kind = H('select', {}, H('option', { value: 'lifetime' }, 'Lifetime \u2014 \u0634\u0631\u0627\u0621 \u0644\u0645\u0631\u0629 \u0648\u0627\u062D\u062F\u0629 \u0641\u0642\u0637'));
      var lab = H('input', { placeholder: '\u0648\u0635\u0641 \u062F\u0627\u062E\u0644\u064A (\u0627\u062E\u062A\u064A\u0627\u0631\u064A)' });
      var gpUrl = H('input', { placeholder: '\u0631\u0627\u0628\u0637 Gumroad \u0627\u0644\u0645\u0628\u0627\u0634\u0631 \u0644\u0645\u0646\u062A\u062C Lifetime (HTTPS)' });
      var gpPrice = H('input', { placeholder: '\u0633\u0639\u0631 Lifetime (\u0627\u062E\u062A\u064A\u0627\u0631\u064A)' });
      var gpCurrency = H('input', { placeholder: '\u0639\u0645\u0644\u0629 Lifetime \u0645\u062B\u0644 USD \u0623\u0648 EGP' });
      var gpOptions = H('textarea', { placeholder: '\u0644\u0627 \u062A\u064F\u0633\u062A\u062E\u062F\u0645 \u062E\u064A\u0627\u0631\u0627\u062A \u0627\u0634\u062A\u0631\u0627\u0643 Gumroad\u061B \u0623\u0646\u0634\u0626 \u062E\u0637\u0637 \u0627\u0644\u0627\u0634\u062A\u0631\u0627\u0643 \u0645\u0646 \u0627\u0644\u062F\u0641\u0639 \u0627\u0644\u064A\u062F\u0648\u064A.' }); gpOptions.value = '[]';
      var addGp = H('button', { on: { click: async function () {
        var opts = [];
        var body = { product_code: code, gumroad_product_id: gid.value.trim(), billing_kind: kind.value, label: lab.value, purchase_url: gpUrl.value.trim() || null, purchase_options: opts, purchase_price_amount: gpPrice.value.trim() || null, purchase_currency: gpCurrency.value.trim() || null };
        var x = await api('/gumroad-products', 'POST', body);
        if (!x.ok) { dmsg.textContent = '\u062A\u0639\u0630\u0631 \u0625\u0636\u0627\u0641\u0629 \u0627\u0644\u0645\u0646\u062A\u062C: ' + (x.errors && x.errors.length ? x.errors.join(' | ') : (x.detail || why(x))); return; }
        openApp(code);
      } } }, '\u0625\u0636\u0627\u0641\u0629 \u0645\u0646\u062A\u062C Gumroad');
      var gpRows = r.gumroad_products.map(function (g) {
        var url = H('input', { placeholder: '\u0631\u0627\u0628\u0637 Lifetime checkout URL', value: g.purchase_url || '' });
        var price = H('input', { placeholder: '\u0627\u0644\u0633\u0639\u0631', value: g.purchase_price_amount || '' });
        var currency = H('input', { placeholder: '\u0627\u0644\u0639\u0645\u0644\u0629', value: g.purchase_currency || '' });
        var opts = H('textarea', { placeholder: '\u062E\u064A\u0627\u0631\u0627\u062A \u0627\u0644\u0627\u0634\u062A\u0631\u0627\u0643 \u0628\u0635\u064A\u063A\u0629 JSON' });
        opts.value = JSON.stringify(g.purchase_options || [], null, 2);
        var saveCatalog = H('button', { class: 'g', on: { click: async function () {
          var parsed = [];
          try { parsed = opts.value.trim() ? JSON.parse(opts.value) : []; } catch (e) { dmsg.textContent = '\u0635\u064A\u063A\u0629 JSON \u0644\u062E\u064A\u0627\u0631\u0627\u062A \u0627\u0644\u0627\u0634\u062A\u0631\u0627\u0643 \u063A\u064A\u0631 \u0635\u062D\u064A\u062D\u0629.'; return; }
          var x = await api('/gumroad-products/' + g.id, 'POST', { purchase_url: url.value.trim() || null, purchase_price_amount: price.value.trim() || null, purchase_currency: currency.value.trim() || null, purchase_options: parsed });
          if (!x.ok) { dmsg.textContent = '\u0641\u0634\u0644 \u062D\u0641\u0638 \u0643\u062A\u0627\u0644\u0648\u062C \u0627\u0644\u0634\u0631\u0627\u0621: ' + (x.errors && x.errors.length ? x.errors.join(' | ') : why(x)); return; }
          openApp(code);
        } } }, '\u062D\u0641\u0638 \u0628\u064A\u0627\u0646\u0627\u062A \u0627\u0644\u0634\u0631\u0627\u0621');
        var toggleGp = H('button', { class: g.enabled ? 'r' : 'g', on: { click: async function () {
          if (g.enabled && !confirm('\u062A\u0639\u0637\u064A\u0644 \u0627\u0644\u0645\u0646\u062A\u062C \u064A\u0645\u0646\u0639 \u0627\u0644\u062A\u0641\u0639\u064A\u0644\u0627\u062A \u0627\u0644\u062C\u062F\u064A\u062F\u0629 \u0641\u0642\u0637\u061B \u0627\u0644\u062A\u0631\u0627\u062E\u064A\u0635 \u0627\u0644\u0642\u0627\u0626\u0645\u0629 \u062A\u0633\u062A\u0645\u0631. \u0645\u062A\u0627\u0628\u0639\u0629\u061F')) return;
          var x = await api('/gumroad-products/' + g.id, 'POST', { enabled: !g.enabled });
          if (!x.ok) { dmsg.textContent = '\u0641\u0634\u0644: ' + why(x); return; }
          openApp(code);
        } } }, g.enabled ? '\u062A\u0639\u0637\u064A\u0644' : '\u062A\u0641\u0639\u064A\u0644');
        return H('div', { class: 'card' }, H('b', {}, g.gumroad_product_id + ' \u2014 ' + g.billing_kind + ' \u2014 ' + (g.enabled ? '\u0645\u0641\u0639\u0651\u0644' : '\u0645\u0639\u0637\u0651\u0644') + ' \u2014 \u062A\u0631\u0627\u062E\u064A\u0635: ' + g.licenses), H('div', { class: 'row' }, url, price, currency), opts, H('p', {}, '\u0641\u064A Membership \u0623\u062F\u062E\u0644 JSON \u064A\u062D\u062A\u0648\u064A \u0631\u0627\u0628\u0637 Checkout \u0645\u0633\u062A\u0642\u0644 \u0644\u0643\u0644 \u0641\u062A\u0631\u0629 \u0645\u0641\u0639\u0651\u0644\u0629. \u0627\u0644\u0641\u062A\u0631\u0627\u062A \u0627\u0644\u0645\u062F\u0639\u0648\u0645\u0629: monthly, quarterly, biannually, yearly. \u0644\u0627 \u064A\u062A\u0645 \u0625\u0646\u0634\u0627\u0621 \u0627\u0644\u0631\u0648\u0627\u0628\u0637 \u062A\u0644\u0642\u0627\u0626\u064A\u0627\u064B. \u0645\u062F\u062F \u0645\u062B\u0644 \u0633\u0646\u062A\u064A\u0646 \u0645\u062A\u0627\u062D\u0629 \u0641\u064A \u062E\u0637\u0637 \u0627\u0644\u062F\u0641\u0639 \u0627\u0644\u064A\u062F\u0648\u064A \u0643\u0645\u062F\u0629 \u062A\u0631\u062E\u064A\u0635\u060C \u0648\u0644\u064A\u0633\u062A \u062F\u0648\u0631\u064A\u0629 Gumroad \u0645\u0648\u062B\u0642\u0629 \u0647\u0646\u0627.'), H('div', { class: 'row' }, saveCatalog, toggleGp));
      });
      var manRows = r.manifests.map(function (m) { return [m.version, m.published ? '\u0645\u0646\u0634\u0648\u0631' : '\u0645\u0633\u0648\u062F\u0629', m.is_current ? '\u0627\u0644\u062D\u0627\u0644\u064A' : '', D(m.published_at)]; });
      detail.replaceChildren(H('div', { class: 'card' },
        H('h3', {}, a.product_code + ' - ' + (a.enabled ? '\u0645\u0641\u0639\u0651\u0644' : '\u0645\u0639\u0637\u0651\u0644')),
        H('p', {}, '\u0627\u0644\u062A\u0631\u0627\u062E\u064A\u0635: ' + a.licenses + ' (\u0646\u0634\u0637\u0629 ' + a.active_licenses + ') | \u0627\u0644\u0623\u062C\u0647\u0632\u0629 \u0627\u0644\u0646\u0634\u0637\u0629: ' + a.active_devices + ' | \u0627\u0644\u0625\u0635\u062F\u0627\u0631 \u0627\u0644\u062D\u0627\u0644\u064A: ' + (a.current_version || '\u2014')),
        H('div', { class: 'row' }, en, eh), ed,
        H('div', { class: 'row' }, H('button', { on: { click: function () { save(); } } }, '\u062D\u0641\u0638 \u0627\u0644\u0628\u064A\u0627\u0646\u0627\u062A'), toggle),
        H('h4', {}, '\u0645\u0646\u062A\u062C\u0627\u062A Gumroad'),
        gpRows.length ? gpRows : H('p', {}, '\u0644\u0627 \u062A\u0648\u062C\u062F \u0645\u0646\u062A\u062C\u0627\u062A Gumroad \u0644\u0647\u0630\u0627 \u0627\u0644\u062A\u0637\u0628\u064A\u0642 \u0628\u0639\u062F. \u0644\u0646 \u064A\u062A\u0645\u0643\u0646 \u0627\u0644\u0639\u0645\u0644\u0627\u0621 \u0645\u0646 \u062A\u0641\u0639\u064A\u0644 \u0645\u0641\u0627\u062A\u064A\u062D Gumroad \u0642\u0628\u0644 \u0625\u0636\u0627\u0641\u0629 \u0645\u0646\u062A\u062C.'),
        H('h4', {}, '\u0625\u0636\u0627\u0641\u0629 \u0645\u0646\u062A\u062C Gumroad / \u0625\u0639\u062F\u0627\u062F \u0631\u0627\u0628\u0637 \u0627\u0644\u0634\u0631\u0627\u0621'),
        H('div', { class: 'row' }, gid, kind, lab),
        H('div', { class: 'row' }, gpUrl, gpPrice, gpCurrency), H('p', {}, 'Gumroad \u0645\u062E\u0635\u0635 \u0644\u0644\u0634\u0631\u0627\u0621 \u0644\u0645\u0631\u0629 \u0648\u0627\u062D\u062F\u0629 Lifetime. \u0623\u0646\u0634\u0626 \u0627\u0644\u062E\u0637\u0637 \u0627\u0644\u0634\u0647\u0631\u064A\u0629 \u0648\u0627\u0644\u0633\u0646\u0648\u064A\u0629 \u0648\u0627\u0644\u0645\u062F\u062F \u0627\u0644\u0623\u062E\u0631\u0649 \u0641\u064A \u062A\u0628\u0648\u064A\u0628 \u0625\u062F\u0627\u0631\u0629 \u0627\u0644\u062F\u0641\u0639 \u0648\u0627\u0644\u062E\u0637\u0637 \u0636\u0645\u0646 \u062E\u0637\u0637 \u0627\u0644\u062F\u0641\u0639 \u0627\u0644\u064A\u062F\u0648\u064A.'), addGp,
        H('h4', {}, '\u0627\u0644\u0625\u0635\u062F\u0627\u0631\u0627\u062A'),
        manRows.length ? table(['\u0627\u0644\u0625\u0635\u062F\u0627\u0631', '\u0627\u0644\u062D\u0627\u0644\u0629', '', '\u062A\u0627\u0631\u064A\u062E \u0627\u0644\u0646\u0634\u0631'], manRows) : H('p', {}, '\u0644\u0627 \u062A\u0648\u062C\u062F \u0625\u0635\u062F\u0627\u0631\u0627\u062A. \u0623\u0636\u0641\u0647\u0627 \u0645\u0646 \u0642\u0633\u0645 \u0627\u0644\u062A\u062D\u062F\u064A\u062B\u0627\u062A.'),
        dmsg));
    }
    main.replaceChildren(
      H('div', { class: 'card' }, H('h3', {}, '\u062A\u0637\u0628\u064A\u0642 \u062C\u062F\u064A\u062F'), H('div', { class: 'row' }, nc, nn), nh, nd, create, msg),
      H('div', { class: 'card' }, H('h3', {}, '\u0627\u0644\u062A\u0637\u0628\u064A\u0642\u0627\u062A'), table(['', '\u0627\u0644\u0643\u0648\u062F', '\u0627\u0644\u0627\u0633\u0645', '\u0627\u0644\u062D\u0627\u0644\u0629', '\u0645\u0646\u062A\u062C\u0627\u062A Gumroad', '\u062A\u0631\u0627\u062E\u064A\u0635', '\u0623\u062C\u0647\u0632\u0629', '\u0627\u0644\u0625\u0635\u062F\u0627\u0631'], rows)),
      detail);
    if (openAfter) { var c = openAfter; openAfter = null; await openApp(c); }
  };

  // ---------- view: licenses ----------
  // ---------- view: per-application manual payment details ----------
  views.pay = async function () {
    var sel = H('select', {}, appOptions(false));
    var status = H('p', {});
    var payFields = [['price', '\u0627\u0644\u0633\u0639\u0631'], ['bank_name', '\u0627\u0633\u0645 \u0627\u0644\u0628\u0646\u0643'], ['bank_account', '\u0631\u0642\u0645 \u0627\u0644\u062D\u0633\u0627\u0628 \u0627\u0644\u0628\u0646\u0643\u064A'], ['instapay', '\u0631\u0642\u0645 InstaPay'], ['wallet', '\u0631\u0642\u0645 \u0627\u0644\u0645\u062D\u0641\u0638\u0629'], ['whatsapp', '\u0631\u0642\u0645 WhatsApp']].map(function (x) { return { key: x[0], label: x[1], el: H('input', { placeholder: x[1] }) }; });
    async function loadPayment() {
      if (!sel.value) { status.textContent = '\u0623\u0646\u0634\u0626 \u062A\u0637\u0628\u064A\u0642\u064B\u0627 \u0623\u0648\u0644\u064B\u0627 \u0645\u0646 \u062A\u0628\u0648\u064A\u0628 \u0627\u0644\u062A\u0637\u0628\u064A\u0642\u0627\u062A.'; return; }
      var r = await api('/payment-info/' + sel.value);
      if (!r.ok) { status.textContent = '\u062A\u0639\u0630\u0631 \u062A\u062D\u0645\u064A\u0644 \u0627\u0644\u0628\u064A\u0627\u0646\u0627\u062A: ' + why(r); return; }
      payFields.forEach(function (x) { x.el.value = r.payment_info[x.key] || ''; });
      status.textContent = '\u0628\u064A\u0627\u0646\u0627\u062A \u0627\u0644\u062F\u0641\u0639 \u0644\u0644\u062A\u0637\u0628\u064A\u0642 ' + sel.value;
    }
    var save = H('button', { on: { click: async function () {
      var body = {};
      payFields.forEach(function (x) { body[x.key] = x.el.value; });
      var r = await api('/payment-info/' + sel.value, 'POST', body);
      status.textContent = r.ok ? '\u062A\u0645 \u062D\u0641\u0638 \u0628\u064A\u0627\u0646\u0627\u062A \u0627\u0644\u062F\u0641\u0639 \u0644\u0644\u062A\u0637\u0628\u064A\u0642 ' + sel.value + '.' : '\u062A\u0639\u0630\u0631 \u0627\u0644\u062D\u0641\u0638: ' + why(r);
    } } }, '\u062D\u0641\u0638 \u0628\u064A\u0627\u0646\u0627\u062A \u0627\u0644\u062F\u0641\u0639');
    sel.addEventListener('change', loadPayment);
    main.replaceChildren(H('div', { class: 'card' },
      H('h3', {}, '\u0628\u064A\u0627\u0646\u0627\u062A \u0627\u0644\u062F\u0641\u0639 \u0627\u0644\u064A\u062F\u0648\u064A'),
      H('p', {}, '\u0627\u062E\u062A\u0631 \u0627\u0644\u062A\u0637\u0628\u064A\u0642 \u0644\u0625\u0636\u0627\u0641\u0629 \u0623\u0648 \u062A\u0639\u062F\u064A\u0644 \u0628\u064A\u0627\u0646\u0627\u062A \u0627\u0644\u062F\u0641\u0639 \u0627\u0644\u062A\u064A \u0633\u064A\u062C\u0644\u0628\u0647\u0627 \u0627\u0644\u062A\u0637\u0628\u064A\u0642 \u0639\u0628\u0631 API \u0627\u0644\u0639\u0627\u0645.'),
      sel, H('div', { class: 'row' }, payFields.map(function (x) { return x.el; })), save, status));
    await loadPayment();
  };
  // ---------- view: configurable manual payment methods and license plans ----------
  views.methods = async function () {
    var appSel=H('select',{},appOptions(false)), status=H('p',{}), sharedBox=H('div',{}), plansBox=H('div',{}), gumroadBox=H('div',{}), legacyPrice=H('input',{placeholder:'\u0627\u0644\u0633\u0639\u0631 \u0627\u0644\u0638\u0627\u0647\u0631 \u0641\u064A \u0627\u0644\u0625\u0635\u062F\u0627\u0631\u0627\u062A \u0627\u0644\u0642\u062F\u064A\u0645\u0629'});
    var whatsapp=H('input',{placeholder:'\u0631\u0642\u0645 WhatsApp \u0627\u0644\u0645\u0648\u062D\u062F'});
    var methodCode=H('input',{placeholder:'\u0643\u0648\u062F \u0627\u0644\u0648\u0633\u064A\u0644\u0629 \u0627\u0644\u062C\u062F\u064A\u062F\u0629 \u2014 \u0645\u062B\u0627\u0644 wallet_new'}), methodName=H('input',{placeholder:'\u0627\u0633\u0645 \u0648\u0633\u064A\u0644\u0629 \u0627\u0644\u062F\u0641\u0639'}), methodProvider=H('input',{placeholder:'\u0627\u0633\u0645 \u0627\u0644\u0628\u0646\u0643 \u0623\u0648 \u0645\u0632\u0648\u062F \u0627\u0644\u062E\u062F\u0645\u0629'}), methodAccount=H('input',{placeholder:'\u0631\u0642\u0645 \u0627\u0644\u062D\u0633\u0627\u0628 \u0623\u0648 \u0627\u0644\u0645\u062D\u0641\u0638\u0629 \u0623\u0648 \u0639\u0646\u0648\u0627\u0646 \u0627\u0644\u062F\u0641\u0639'}), methodRecipient=H('input',{placeholder:'\u0627\u0633\u0645 \u0627\u0644\u0645\u0633\u062A\u0641\u064A\u062F (\u0627\u062E\u062A\u064A\u0627\u0631\u064A)'}), methodInstructions=H('textarea',{placeholder:'\u062A\u0639\u0644\u064A\u0645\u0627\u062A \u0627\u0644\u062A\u062D\u0648\u064A\u0644 (\u0627\u062E\u062A\u064A\u0627\u0631\u064A)'});
    var planType=H('select',{},
      H('option',{value:'lifetime'},'Lifetime \u2014 \u0634\u0631\u0627\u0621 \u0645\u0631\u0629 \u0648\u0627\u062D\u062F\u0629'),
      H('option',{value:'month:1'},'\u0634\u0647\u0631\u064A \u2014 \u0634\u0647\u0631 \u0648\u0627\u062D\u062F'),
      H('option',{value:'month:3'},'\u0643\u0644 3 \u0634\u0647\u0648\u0631'),
      H('option',{value:'month:6'},'\u0643\u0644 6 \u0634\u0647\u0648\u0631'),
      H('option',{value:'year:1'},'\u0633\u0646\u0648\u064A \u2014 \u0633\u0646\u0629 \u0648\u0627\u062D\u062F\u0629'),
      H('option',{value:'year:2'},'\u0643\u0644 \u0633\u0646\u062A\u064A\u0646'),
      H('option',{value:'custom'},'\u0645\u062F\u0629 \u0645\u062E\u0635\u0635\u0629'));
    var customUnit=H('select',{},H('option',{value:'day'},'\u064A\u0648\u0645'),H('option',{value:'week'},'\u0623\u0633\u0628\u0648\u0639'),H('option',{value:'month'},'\u0634\u0647\u0631'),H('option',{value:'year'},'\u0633\u0646\u0629'));
    var customCount=H('input',{placeholder:'\u0639\u062F\u062F \u0648\u062D\u062F\u0627\u062A \u0627\u0644\u0645\u062F\u0629 \u0627\u0644\u0645\u062E\u0635\u0635\u0629'}); customCount.type='number';
    var planPrice=H('input',{placeholder:'\u0633\u0639\u0631 \u0627\u0644\u062E\u0637\u0629'}), planCurrency=H('select',{},['EGP','USD','SAR','EUR','AED'].map(x=>H('option',{value:x},x))), planGrace=H('input',{type:'number',min:'0',max:'30',value:'3',placeholder:'\u0641\u062A\u0631\u0629 \u0627\u0644\u0633\u0645\u0627\u062D \u0628\u0639\u062F \u0627\u0644\u0627\u0646\u062A\u0647\u0627\u0621 \u0628\u0627\u0644\u0623\u064A\u0627\u0645 (0-30)'});
    var editingPlan=null, planEditorHint=H('p',{});
    async function loadShared(){
      var r=await api('/shared-payment-methods'); if(!r.ok){status.textContent='\u062A\u0639\u0630\u0631 \u062A\u062D\u0645\u064A\u0644 \u0648\u0633\u0627\u0626\u0644 \u0627\u0644\u062F\u0641\u0639 \u0627\u0644\u0645\u0634\u062A\u0631\u0643\u0629: '+why(r);return;}
      whatsapp.value=r.whatsapp||'';
      var cards=(r.payment_methods||[]).map(function(m){
        var name=H('input',{value:m.display_name||'',placeholder:'\u0627\u0633\u0645 \u0627\u0644\u0648\u0633\u064A\u0644\u0629'}), provider=H('input',{value:m.provider_name||'',placeholder:'\u0627\u0633\u0645 \u0627\u0644\u0628\u0646\u0643 / \u0627\u0644\u0645\u0632\u0648\u062F'}), recipient=H('input',{value:m.recipient_name||'',placeholder:'\u0627\u0633\u0645 \u0627\u0644\u0645\u0633\u062A\u0641\u064A\u062F'}), account=H('input',{value:m.account_identifier||'',placeholder:'\u0631\u0642\u0645 \u0627\u0644\u062D\u0633\u0627\u0628 / \u0627\u0644\u0639\u0646\u0648\u0627\u0646'}), instructions=H('textarea',{placeholder:'\u062A\u0639\u0644\u064A\u0645\u0627\u062A \u0627\u0644\u062A\u062D\u0648\u064A\u0644'}); instructions.value=m.instructions||'';
        var save=H('button',{on:{click:async function(){var z=await api('/shared-payment-methods/'+m.method_code,'POST',{display_name:name.value,provider_name:provider.value,recipient_name:recipient.value,account_identifier:account.value,instructions:instructions.value,currency:m.currency,sort_order:m.sort_order});status.textContent=z.ok?'\u062A\u0645 \u062A\u062D\u062F\u064A\u062B '+m.display_name+' \u0644\u062C\u0645\u064A\u0639 \u0627\u0644\u062A\u0637\u0628\u064A\u0642\u0627\u062A.':'\u062A\u0639\u0630\u0631 \u0627\u0644\u062D\u0641\u0638: '+why(z);await loadShared();}}},'\u062D\u0641\u0638 \u0627\u0644\u062A\u0639\u062F\u064A\u0644 \u0644\u0643\u0644 \u0627\u0644\u062A\u0637\u0628\u064A\u0642\u0627\u062A');
        var toggle=H('button',{class:m.enabled?'r':'g',on:{click:async function(){var z=await api('/shared-payment-methods/'+m.method_code,'POST',{enabled:!m.enabled});status.textContent=z.ok?'\u062A\u0645 '+(m.enabled?'\u0625\u064A\u0642\u0627\u0641':'\u062A\u0641\u0639\u064A\u0644')+' \u0627\u0644\u0648\u0633\u064A\u0644\u0629 \u0641\u064A \u062C\u0645\u064A\u0639 \u0627\u0644\u062A\u0637\u0628\u064A\u0642\u0627\u062A.':'\u062A\u0639\u0630\u0631 \u0627\u0644\u062A\u062D\u062F\u064A\u062B: '+why(z);await loadShared();}}},m.enabled?'\u0625\u064A\u0642\u0627\u0641 \u0641\u064A \u0643\u0644 \u0627\u0644\u062A\u0637\u0628\u064A\u0642\u0627\u062A':'\u062A\u0641\u0639\u064A\u0644 \u0641\u064A \u0643\u0644 \u0627\u0644\u062A\u0637\u0628\u064A\u0642\u0627\u062A');
        return H('div',{class:'card'},H('b',{},m.display_name+' \u2014 '+m.method_code+' \u2014 '+(m.enabled?'\u0645\u0641\u0639\u0651\u0644\u0629 \u0644\u0643\u0644 \u0627\u0644\u062A\u0637\u0628\u064A\u0642\u0627\u062A':'\u0645\u062A\u0648\u0642\u0641\u0629')),H('div',{class:'row'},name,provider,recipient),account,instructions,H('div',{class:'row'},save,toggle));
      });
      sharedBox.replaceChildren(H('h3',{},'\u0648\u0633\u0627\u0626\u0644 \u0627\u0644\u062F\u0641\u0639 \u0627\u0644\u0645\u0634\u062A\u0631\u0643\u0629 \u2014 \u062A\u0639\u062F\u064A\u0644 \u0648\u0627\u062D\u062F \u0644\u0643\u0644 \u0627\u0644\u062A\u0637\u0628\u064A\u0642\u0627\u062A'),H('p',{},'\u0623\u064A \u062A\u0639\u062F\u064A\u0644 \u0647\u0646\u0627 \u064A\u0646\u0639\u0643\u0633 \u0639\u0644\u0649 \u0627\u0644\u062A\u0637\u0628\u064A\u0642\u0627\u062A \u0627\u0644\u0633\u062A\u0629 \u0648\u0643\u0644 \u0627\u0644\u062A\u0637\u0628\u064A\u0642\u0627\u062A \u0627\u0644\u062A\u064A \u0633\u062A\u0636\u064A\u0641\u0647\u0627 \u0644\u0627\u062D\u0642\u064B\u0627. \u0644\u0627 \u062A\u062D\u062A\u0627\u062C \u0644\u0625\u0639\u0627\u062F\u0629 \u0625\u062F\u062E\u0627\u0644 \u0631\u0642\u0645 \u0627\u0644\u0628\u0646\u0643 \u0623\u0648 InstaPay \u0623\u0648 \u0627\u0644\u0645\u062D\u0641\u0638\u0629 \u0644\u0643\u0644 \u062A\u0637\u0628\u064A\u0642.'),H('div',{class:'row'},whatsapp,H('button',{on:{click:async function(){var z=await api('/shared-payment-settings','POST',{whatsapp:whatsapp.value});status.textContent=z.ok?'\u062A\u0645 \u062D\u0641\u0638 \u0631\u0642\u0645 WhatsApp \u0627\u0644\u0645\u0648\u062D\u062F.':'\u062A\u0639\u0630\u0631 \u0627\u0644\u062D\u0641\u0638: '+why(z);}}},'\u062D\u0641\u0638 WhatsApp \u0627\u0644\u0645\u0648\u062D\u062F')),...(cards.length?cards:[H('p',{},'\u0644\u0627 \u062A\u0648\u062C\u062F \u0648\u0633\u0627\u0626\u0644 \u062F\u0641\u0639 \u0645\u0634\u062A\u0631\u0643\u0629 \u0628\u0639\u062F.')]),H('h4',{},'\u0625\u0636\u0627\u0641\u0629 \u0648\u0633\u064A\u0644\u0629 \u062F\u0641\u0639 \u062C\u062F\u064A\u062F\u0629 \u062A\u0638\u0647\u0631 \u062A\u0644\u0642\u0627\u0626\u064A\u064B\u0627 \u0644\u0643\u0644 \u0627\u0644\u062A\u0637\u0628\u064A\u0642\u0627\u062A'),H('div',{class:'row'},methodCode,methodName),H('div',{class:'row'},methodProvider,methodRecipient),methodAccount,methodInstructions,H('button',{on:{click:async function(){var z=await api('/shared-payment-methods','POST',{method_code:methodCode.value.trim(),display_name:methodName.value.trim(),provider_name:methodProvider.value,recipient_name:methodRecipient.value,account_identifier:methodAccount.value.trim(),instructions:methodInstructions.value,currency:'EGP',enabled:true});status.textContent=z.ok?'\u062A\u0645\u062A \u0625\u0636\u0627\u0641\u0629 \u0627\u0644\u0648\u0633\u064A\u0644\u0629 \u0648\u0631\u0628\u0637\u0647\u0627 \u0628\u0643\u0644 \u0627\u0644\u062A\u0637\u0628\u064A\u0642\u0627\u062A \u0648\u062E\u0637\u0637\u0647\u0627.':'\u062A\u0639\u0630\u0631 \u0625\u0636\u0627\u0641\u0629 \u0627\u0644\u0648\u0633\u064A\u0644\u0629: '+(z.errors?z.errors.join(' | '):why(z));if(z.ok){methodCode.value='';methodName.value='';methodProvider.value='';methodRecipient.value='';methodAccount.value='';methodInstructions.value='';}await loadShared();}}},'\u0625\u0636\u0627\u0641\u0629 \u0627\u0644\u0648\u0633\u064A\u0644\u0629 \u0644\u0643\u0644 \u0627\u0644\u062A\u0637\u0628\u064A\u0642\u0627\u062A'));
    }
    function planDuration(o){return o.billing_kind==='lifetime'?'\u0645\u062F\u0649 \u0627\u0644\u062D\u064A\u0627\u0629':o.duration_count+' '+({day:'\u064A\u0648\u0645',week:'\u0623\u0633\u0628\u0648\u0639',month:'\u0634\u0647\u0631',year:'\u0633\u0646\u0629'}[o.duration_unit]||o.duration_unit);}
    async function loadApp(){
      if(!appSel.value){plansBox.replaceChildren(H('p',{},'\u0623\u0636\u0641 \u062A\u0637\u0628\u064A\u0642\u064B\u0627 \u0623\u0648\u0644\u064B\u0627 \u0645\u0646 \u0642\u0633\u0645 \u0627\u0644\u062A\u0637\u0628\u064A\u0642\u0627\u062A.'));return;}
      var code=appSel.value, [p,g,l]=await Promise.all([api('/manual-purchase-options/'+code),api('/apps/'+code),api('/payment-info/'+code)]);
      if(!p.ok||!g.ok||!l.ok){status.textContent='\u062A\u0639\u0630\u0631 \u062A\u062D\u0645\u064A\u0644 \u062E\u0637\u0637 \u0627\u0644\u062A\u0637\u0628\u064A\u0642: '+why(!p.ok?p:!g.ok?g:l);return;}
      legacyPrice.value=l.payment_info?.price||'';
      var planCards=(p.purchase_options||[]).map(function(o){
        var price=H('input',{value:o.price_amount,placeholder:'\u0627\u0644\u0633\u0639\u0631'}), grace=H('input',{value:String(o.grace_days??3),type:'number',min:'0',max:'30',placeholder:'\u0623\u064A\u0627\u0645 \u0627\u0644\u0633\u0645\u0627\u062D'}), currency=H('select',{},['EGP','USD','SAR','EUR','AED'].map(x=>H('option',{value:x},x)));currency.value=o.currency||'EGP';
        var save=H('button',{on:{click:async function(){var z=await api('/manual-purchase-options/'+code+'/'+o.id,'POST',{price_amount:price.value.trim(),currency:currency.value,display_name:o.display_name,grace_days:parseInt(grace.value,10)});status.textContent=z.ok?'\u062A\u0645 \u062D\u0641\u0638 \u0633\u0639\u0631 '+o.display_name+'.':'\u062A\u0639\u0630\u0631 \u0627\u0644\u062D\u0641\u0638: '+(z.errors?z.errors.join(' | '):why(z));await loadApp();}}},'\u062D\u0641\u0638 \u0627\u0644\u0633\u0639\u0631');
        var toggle=H('button',{class:o.enabled?'r':'g',on:{click:async function(){var z=await api('/manual-purchase-options/'+code+'/'+o.id,'POST',{enabled:!o.enabled});status.textContent=z.ok?'\u062A\u0645 \u062A\u062D\u062F\u064A\u062B \u062D\u0627\u0644\u0629 \u0627\u0644\u062E\u0637\u0629.':'\u062A\u0639\u0630\u0631 \u0627\u0644\u062A\u062D\u062F\u064A\u062B: '+why(z);await loadApp();}}},o.enabled?'\u0625\u064A\u0642\u0627\u0641 \u0627\u0644\u062E\u0637\u0629':'\u062A\u0641\u0639\u064A\u0644 \u0627\u0644\u062E\u0637\u0629');
        var rename=H('input',{value:o.display_name,placeholder:'\u0627\u0633\u0645 \u0627\u0644\u062E\u0637\u0629'});
        var edit=H('button',{class:'g',on:{click:function(){editingPlan=o.id;planPrice.value=o.price_amount;planCurrency.value=o.currency||'EGP';planGrace.value=String(o.grace_days??3);var v=o.billing_kind==='lifetime'?'lifetime':o.duration_unit+':'+o.duration_count;var supported=['lifetime','month:1','month:3','month:6','year:1','year:2'];if(supported.includes(v))planType.value=v;else{planType.value='custom';customUnit.value=o.duration_unit;customCount.value=String(o.duration_count);}planEditorHint.textContent='\u062A\u0639\u062F\u064A\u0644 \u0627\u0644\u062E\u0637\u0629 \u0627\u0644\u062D\u0627\u0644\u064A\u0629: '+o.display_name+' \u2014 \u0627\u062D\u0641\u0638 \u0644\u062A\u062D\u062F\u064A\u062B \u0627\u0644\u0645\u062F\u0629 \u0648\u0627\u0644\u0633\u0639\u0631 \u062F\u0648\u0646 \u0625\u0646\u0634\u0627\u0621 \u062E\u0637\u0629 \u062C\u062F\u064A\u062F\u0629.';}}},'\u062A\u0639\u062F\u064A\u0644 \u0627\u0644\u0645\u062F\u0629 \u0648\u0627\u0644\u0633\u0639\u0631');
        return H('div',{class:'card'},H('b',{},o.display_name+' \u2014 '+planDuration(o)+' \u2014 \u0633\u0645\u0627\u062D '+(o.grace_days??3)+' \u064A\u0648\u0645 \u2014 '+(o.enabled?'\u0645\u062A\u0627\u062D\u0629':'\u0645\u062A\u0648\u0642\u0641\u0629')),H('div',{class:'row'},rename,price,currency,grace),H('div',{class:'row'},H('button',{class:'g',on:{click:async function(){var z=await api('/manual-purchase-options/'+code+'/'+o.id,'POST',{display_name:rename.value,price_amount:price.value.trim(),currency:currency.value});status.textContent=z.ok?'\u062A\u0645 \u062D\u0641\u0638 \u0627\u0644\u0627\u0633\u0645 \u0648\u0627\u0644\u0633\u0639\u0631.':'\u062A\u0639\u0630\u0631 \u0627\u0644\u062D\u0641\u0638: '+why(z);await loadApp();}}},'\u062D\u0641\u0638 \u0627\u0644\u0627\u0633\u0645 \u0648\u0627\u0644\u0633\u0639\u0631'),edit,toggle));
      });
      var products=(g.gumroad_products||[]).map(function(x){var url=H('input',{value:x.purchase_url||'',placeholder:'\u0631\u0627\u0628\u0637 Gumroad Checkout'}),price=H('input',{value:x.purchase_price_amount||'',placeholder:'\u0627\u0644\u0633\u0639\u0631'}),currency=H('input',{value:x.purchase_currency||'USD',placeholder:'\u0627\u0644\u0639\u0645\u0644\u0629'});return H('div',{class:'card'},H('b',{},x.label||x.gumroad_product_id+' \u2014 Lifetime'),url,H('div',{class:'row'},price,currency,H('button',{on:{click:async function(){var z=await api('/gumroad-products/'+x.id,'POST',{purchase_url:url.value.trim()||null,purchase_price_amount:price.value.trim()||null,purchase_currency:currency.value.trim().toUpperCase()||null});status.textContent=z.ok?'\u062A\u0645 \u062D\u0641\u0638 \u0631\u0627\u0628\u0637 \u0648\u0633\u0639\u0631 Gumroad.':'\u062A\u0639\u0630\u0631 \u0627\u0644\u062D\u0641\u0638: '+why(z);await loadApp();}}},'\u062D\u0641\u0638 Gumroad'),H('button',{class:x.enabled?'r':'g',on:{click:async function(){var z=await api('/gumroad-products/'+x.id,'POST',{enabled:!x.enabled});status.textContent=z.ok?'\u062A\u0645 \u062A\u062D\u062F\u064A\u062B \u062D\u0627\u0644\u0629 Gumroad.':'\u062A\u0639\u0630\u0631 \u0627\u0644\u062A\u062D\u062F\u064A\u062B: '+why(z);await loadApp();}}},x.enabled?'\u0625\u064A\u0642\u0627\u0641':'\u062A\u0641\u0639\u064A\u0644')));});
      plansBox.replaceChildren(H('h3',{},'\u062E\u0637\u0637 \u0627\u0644\u062F\u0641\u0639 \u0627\u0644\u064A\u062F\u0648\u064A \u0644\u0644\u062A\u0637\u0628\u064A\u0642 '+code),H('p',{},'\u0627\u0644\u0633\u0639\u0631 \u0648\u0627\u0644\u0645\u062F\u0629 \u064A\u062E\u062A\u0644\u0641\u0627\u0646 \u062D\u0633\u0628 \u0627\u0644\u062A\u0637\u0628\u064A\u0642. \u0643\u0644 \u0627\u0644\u062E\u0637\u0637 \u062A\u0633\u062A\u062E\u062F\u0645 \u0648\u0633\u0627\u0626\u0644 \u0627\u0644\u062F\u0641\u0639 \u0627\u0644\u0645\u0634\u062A\u0631\u0643\u0629 \u0627\u0644\u0645\u0641\u0639\u0651\u0644\u0629 \u062A\u0644\u0642\u0627\u0626\u064A\u064B\u0627\u061B \u0644\u0646 \u062A\u062D\u062A\u0627\u062C \u0644\u0627\u062E\u062A\u064A\u0627\u0631 \u0623\u0631\u0642\u0627\u0645 \u0645\u0639\u0631\u0641\u0627\u062A \u0627\u0644\u0648\u0633\u0627\u0626\u0644.'),H('div',{class:'row'},legacyPrice,H('button',{class:'g',on:{click:async function(){var z=await api('/payment-info/'+code,'POST',{price:legacyPrice.value});status.textContent=z.ok?'\u062A\u0645 \u062A\u062D\u062F\u064A\u062B \u0633\u0639\u0631 \u0627\u0644\u062A\u0648\u0627\u0641\u0642 \u0645\u0639 \u0627\u0644\u0625\u0635\u062F\u0627\u0631\u0627\u062A \u0627\u0644\u0642\u062F\u064A\u0645\u0629 \u0644\u0647\u0630\u0627 \u0627\u0644\u062A\u0637\u0628\u064A\u0642.':'\u062A\u0639\u0630\u0631 \u0627\u0644\u062D\u0641\u0638: '+why(z);}}},'\u062D\u0641\u0638 \u0627\u0644\u0633\u0639\u0631 \u0627\u0644\u0642\u062F\u064A\u0645')),H('h4',{},'\u0627\u0644\u062E\u0637\u0637 \u0627\u0644\u062D\u0627\u0644\u064A\u0629'),...(planCards.length?planCards:[H('p',{},'\u0644\u0627 \u062A\u0648\u062C\u062F \u062E\u0637\u0637 \u0628\u0639\u062F.')]),H('h4',{},'\u0625\u0636\u0627\u0641\u0629 \u062E\u0637\u0629 \u0623\u0648 \u062A\u0639\u062F\u064A\u0644 \u062E\u0637\u0629 \u0645\u0648\u062C\u0648\u062F\u0629'),H('div',{class:'row'},planType,planPrice,planCurrency,planGrace),H('div',{class:'row'},customUnit,customCount),planEditorHint,H('div',{class:'row'},H('button',{on:{click:async function(){
        var billing='subscription',unit='month',count=1,label='\u0634\u0647\u0631\u064A';
        if(planType.value==='lifetime'){billing='lifetime';unit='lifetime';count=0;label='Lifetime';}
        else if(planType.value==='custom'){unit=customUnit.value;count=Number(customCount.value);label='\u0643\u0644 '+count+' '+({day:'\u064A\u0648\u0645',week:'\u0623\u0633\u0628\u0648\u0639',month:'\u0634\u0647\u0631',year:'\u0633\u0646\u0629'}[unit]||unit);}
        else {var bits=planType.value.split(':');unit=bits[0];count=Number(bits[1]);label=({month:'\u0634\u0647\u0631\u064A',year:'\u0633\u0646\u0648\u064A'}[unit]||'\u0627\u0634\u062A\u0631\u0627\u0643')+(count>1?' \u2014 '+count+' '+(unit==='month'?'\u0634\u0647\u0648\u0631':'\u0633\u0646\u0648\u0627\u062A'):'');}
        if(billing==='subscription'&&(!Number.isInteger(count)||count<1||count>2400)){status.textContent='\u0623\u062F\u062E\u0644 \u0645\u062F\u0629 \u0635\u062D\u064A\u062D\u0629 \u0644\u0644\u062E\u0637\u0629.';return;}
        var match=editingPlan?(p.purchase_options||[]).find(x=>x.id===editingPlan):(p.purchase_options||[]).find(x=>x.billing_kind===billing&&x.duration_unit===unit&&x.duration_count===count);
        var optionCode='manual_'+(billing==='lifetime'?'lifetime':unit+'_'+count);var body={display_name:label,billing_kind:billing,duration_unit:unit,duration_count:count,price_amount:planPrice.value.trim(),currency:planCurrency.value,grace_days:parseInt(planGrace.value,10),proof_required:true,enabled:true,sort_order:match?match.sort_order:(p.purchase_options||[]).length+1};
        if(!match){var suffix=1,existing=(p.purchase_options||[]).map(x=>x.option_code);while(existing.includes(optionCode)){suffix++;optionCode='manual_'+(billing==='lifetime'?'lifetime':unit+'_'+count)+'_'+suffix;}body.option_code=optionCode;}
        var z=await api('/manual-purchase-options/'+code+(match?'/'+match.id:''),'POST',body);status.textContent=z.ok?(match?'\u062A\u0645 \u062A\u062D\u062F\u064A\u062B \u0627\u0644\u062E\u0637\u0629 \u0648\u0633\u0639\u0631\u0647\u0627.':'\u062A\u0645\u062A \u0625\u0636\u0627\u0641\u0629 \u0627\u0644\u062E\u0637\u0629 \u0648\u0631\u0628\u0637\u0647\u0627 \u0628\u0648\u0633\u0627\u0626\u0644 \u0627\u0644\u062F\u0641\u0639 \u0627\u0644\u0645\u0634\u062A\u0631\u0643\u0629.'):'\u062A\u0639\u0630\u0631 \u062D\u0641\u0638 \u0627\u0644\u062E\u0637\u0629: '+(z.errors?z.errors.join(' | '):why(z));
        if(z.ok){editingPlan=null;planType.value='lifetime';planPrice.value='';planGrace.value='3';customCount.value='';planEditorHint.textContent='\u0627\u062E\u062A\u0631 \u0646\u0648\u0639 \u0627\u0644\u062E\u0637\u0629 \u0648\u0627\u0643\u062A\u0628 \u0627\u0644\u0633\u0639\u0631 \u0641\u0642\u0637\u061B \u0648\u0633\u0627\u0626\u0644 \u0627\u0644\u062F\u0641\u0639 \u062A\u064F\u0631\u0628\u0637 \u062A\u0644\u0642\u0627\u0626\u064A\u064B\u0627.';}await loadApp();
      } }},'\u062D\u0641\u0638 \u0627\u0644\u062E\u0637\u0629'),H('button',{class:'g',on:{click:function(){editingPlan=null;planType.value='lifetime';planPrice.value='';planGrace.value='3';customCount.value='';planEditorHint.textContent='\u062A\u0645 \u0625\u0644\u063A\u0627\u0621 \u0627\u0644\u062A\u0639\u062F\u064A\u0644.';}}},'\u0625\u0644\u063A\u0627\u0621 \u0627\u0644\u062A\u0639\u062F\u064A\u0644')),H('h4',{},'\u0645\u0646\u062A\u062C\u0627\u062A Gumroad \u2014 Lifetime \u0641\u0642\u0637'),H('p',{},'\u0631\u0648\u0627\u0628\u0637 \u0627\u0644\u0634\u0631\u0627\u0621 \u0648\u0623\u0633\u0639\u0627\u0631 Gumroad \u0645\u0646\u0641\u0635\u0644\u0629 \u0644\u0643\u0644 \u062A\u0637\u0628\u064A\u0642\u061B \u0644\u0627 \u062A\u062A\u0637\u0644\u0628 \u0645\u0646\u0643 \u0625\u0639\u062F\u0627\u062F \u062E\u0637\u0637 \u0627\u0644\u0627\u0634\u062A\u0631\u0627\u0643 \u0647\u0646\u0627.'),...(products.length?products:[H('p',{},'\u0644\u0645 \u062A\u062A\u0645 \u0625\u0636\u0627\u0641\u0629 \u0645\u0646\u062A\u062C Gumroad \u0644\u0647\u0630\u0627 \u0627\u0644\u062A\u0637\u0628\u064A\u0642 \u0628\u0639\u062F. \u0623\u0636\u0641\u0647 \u0645\u0646 \u0642\u0633\u0645 \u0627\u0644\u062A\u0637\u0628\u064A\u0642\u0627\u062A \u0648\u0627\u0644\u0645\u0646\u062A\u062C\u0627\u062A.')]));
      // Editing an existing plan fills the simple duration/price editor without exposing method IDs or database fields.
      planCards.forEach(function(){ });
      status.textContent='\u062A\u0645 \u062A\u062D\u0645\u064A\u0644 \u0625\u0639\u062F\u0627\u062F\u0627\u062A '+code+'. \u0648\u0633\u0627\u0626\u0644 \u0627\u0644\u062F\u0641\u0639 \u0645\u0634\u062A\u0631\u0643\u0629 \u0648\u0645\u0648\u0631\u0648\u062B\u0629 \u062A\u0644\u0642\u0627\u0626\u064A\u064B\u0627.';
    }
    appSel.addEventListener('change',loadApp);
    main.replaceChildren(H('div',{class:'card'},H('h3',{},'\u0625\u062F\u0627\u0631\u0629 \u0627\u0644\u062F\u0641\u0639 \u0648\u0627\u0644\u062E\u0637\u0637'),H('p',{},'\u0648\u0633\u0627\u0626\u0644 \u0627\u0644\u062F\u0641\u0639 \u0648\u0623\u0631\u0642\u0627\u0645 \u0627\u0644\u062D\u0633\u0627\u0628\u0627\u062A \u062A\u064F\u062F\u0627\u0631 \u0645\u0631\u0629 \u0648\u0627\u062D\u062F\u0629 \u0644\u062C\u0645\u064A\u0639 \u0627\u0644\u062A\u0637\u0628\u064A\u0642\u0627\u062A. \u0628\u0639\u062F \u0630\u0644\u0643 \u062A\u062E\u062A\u0627\u0631 \u0627\u0644\u062A\u0637\u0628\u064A\u0642 \u0648\u062A\u062D\u062F\u062F \u0627\u0644\u062E\u0637\u0629 \u0648\u0633\u0639\u0631\u0647\u0627 \u0641\u0642\u0637.'),appSel),H('div',{class:'card'},sharedBox),H('div',{class:'card'},plansBox),status);
    await loadShared(); await loadApp();
  };
  // ---------- view: payment request review queue ----------
  views.requests = async function () {
    var product = H('select', {}, H('option', { value: '' }, '\u0643\u0644 \u0627\u0644\u062A\u0637\u0628\u064A\u0642\u0627\u062A'), appOptions(false));
    var statusFilter = H('select', {}, ['', 'pending_payment', 'proof_submitted', 'under_review', 'approved', 'rejected', 'cancelled', 'expired'].map(function (x) { return H('option', { value: x }, x || '\u0643\u0644 \u0627\u0644\u062D\u0627\u0644\u0627\u062A'); }));
    var msg = H('p', {}), list = H('div', {}), detail = H('div', {});
    async function reload() {
      var qs = new URLSearchParams({ product: product.value, status: statusFilter.value });
      var r = await api('/payment-requests?' + qs.toString());
      if (!r.ok) { msg.textContent = '\u062A\u0639\u0630\u0631 \u062A\u062D\u0645\u064A\u0644 \u0627\u0644\u0637\u0644\u0628\u0627\u062A: ' + why(r); return; }
      var rows = r.payment_requests.map(function (x) { return [H('button', { class: 'g', on: { click: function () { openRequest(x.request_id); } } }, '\u062A\u0641\u0627\u0635\u064A\u0644'), x.request_reference, x.product_code, x.customer_name, x.customer_email || '\u2014', x.amount_snapshot + ' ' + x.currency_snapshot, x.status, D(x.created_at)]; });
      list.replaceChildren(rows.length ? table(['', '\u0645\u0631\u062C\u0639 \u0627\u0644\u0637\u0644\u0628', '\u0627\u0644\u062A\u0637\u0628\u064A\u0642', '\u0627\u0644\u0639\u0645\u064A\u0644', '\u0627\u0644\u0628\u0631\u064A\u062F', '\u0627\u0644\u0645\u0628\u0644\u063A', '\u0627\u0644\u062D\u0627\u0644\u0629', '\u0627\u0644\u062A\u0627\u0631\u064A\u062E'], rows) : H('p', {}, '\u0644\u0627 \u062A\u0648\u062C\u062F \u0637\u0644\u0628\u0627\u062A \u062F\u0641\u0639 \u0645\u0637\u0627\u0628\u0642\u0629.'));
    }
    async function openRequest(id) {
      var r = await api('/payment-requests/' + id);
      if (!r.ok) { detail.replaceChildren(H('p', { class: 'err' }, '\u062A\u0639\u0630\u0631 \u062A\u062D\u0645\u064A\u0644 \u0627\u0644\u0637\u0644\u0628: ' + why(r))); return; }
      var x = r.payment_request;
      var adminNote = H('textarea', { placeholder: '\u0645\u0644\u0627\u062D\u0638\u0629 \u0625\u062F\u0627\u0631\u064A\u0629 \u062F\u0627\u062E\u0644\u064A\u0629' }); adminNote.value = x.admin_note || '';
      var publicNote = H('textarea', { placeholder: '\u0645\u0644\u0627\u062D\u0638\u0629 \u062A\u0638\u0647\u0631 \u0644\u0644\u0639\u0645\u064A\u0644 \u0639\u0646\u062F \u0627\u0644\u0631\u0641\u0636' }); publicNote.value = x.public_note || '';
      var proofLinks = x.proofs.map(function (p) { return H('p', {}, H('a', { href: '/api/v1/admin/payment-requests/' + id + '/proofs/' + p.proof_id, target: '_blank', rel: 'noopener' }, '\u0639\u0631\u0636 \u0625\u062B\u0628\u0627\u062A \u0627\u0644\u062F\u0641\u0639: ' + p.original_name + ' (' + p.file_size + ' bytes)')); });
      var info = H('div', { class: 'card' }, H('h3', {}, '\u0637\u0644\u0628 ' + x.request_reference), H('p', {}, '\u0627\u0644\u062A\u0637\u0628\u064A\u0642: ' + x.product_code + ' | \u0627\u0644\u062D\u0627\u0644\u0629: ' + x.status + ' | \u0627\u0644\u0645\u0628\u0644\u063A: ' + x.amount + ' ' + x.currency), H('p', {}, '\u0627\u0644\u0639\u0645\u064A\u0644: ' + x.customer.customer_name + ' | ' + (x.customer.customer_email || '\u0628\u062F\u0648\u0646 \u0628\u0631\u064A\u062F') + ' | ' + (x.customer.customer_phone || '\u0628\u062F\u0648\u0646 \u0647\u0627\u062A\u0641')), H('p', {}, '\u0627\u0644\u062E\u0637\u0629: ' + x.purchase_option.display_name + ' | ' + x.purchase_option.billing_kind + ' | \u0627\u0644\u0645\u062F\u0629: ' + x.purchase_option.duration_count + ' ' + x.purchase_option.duration_unit), H('p', {}, '\u0648\u0633\u064A\u0644\u0629 \u0627\u0644\u062F\u0641\u0639: ' + x.payment_method.display_name + ' | ' + x.payment_method.provider_name + ' | ' + x.payment_method.account_identifier), H('p', {}, '\u062A\u0639\u0644\u064A\u0645\u0627\u062A \u0627\u0644\u0648\u0633\u064A\u0644\u0629: ' + (x.payment_method.instructions || '\u2014')), H('p', {}, '\u0627\u0644\u0625\u062B\u0628\u0627\u062A\u0627\u062A: ' + x.proofs.length), proofLinks, adminNote, publicNote);
      var buttons = [];
      buttons.push(H('button', { on: { click: async function () { var q = await api('/payment-requests/' + id + '/review', 'POST', { status: 'under_review', admin_note: adminNote.value, public_note: publicNote.value }); msg.textContent = q.ok ? '\u062A\u0645 \u0646\u0642\u0644 \u0627\u0644\u0637\u0644\u0628 \u0625\u0644\u0649 \u0642\u064A\u062F \u0627\u0644\u0645\u0631\u0627\u062C\u0639\u0629.' : '\u062A\u0639\u0630\u0631 \u0627\u0644\u062A\u062D\u062F\u064A\u062B: ' + why(q); await reload(); await openRequest(id); } } }, '\u0642\u064A\u062F \u0627\u0644\u0645\u0631\u0627\u062C\u0639\u0629'));
      buttons.push(H('button', { class: 'r', on: { click: async function () { if (!confirm('\u0627\u0639\u062A\u0645\u0627\u062F \u0627\u0644\u062F\u0641\u0639 \u0633\u064A\u0635\u062F\u0631 \u062A\u0631\u062E\u064A\u0635\u0627\u064B \u0641\u0639\u0644\u064A\u0627\u064B \u0644\u0647\u0630\u0627 \u0627\u0644\u0639\u0645\u064A\u0644. \u0647\u0644 \u0631\u0627\u062C\u0639\u062A \u0627\u0644\u0645\u0628\u0644\u063A \u0648\u0627\u0644\u0625\u062B\u0628\u0627\u062A\u061F')) return; var q = await api('/payment-requests/' + id + '/review', 'POST', { status: 'approved', admin_note: adminNote.value, public_note: publicNote.value }); if (!q.ok) { msg.textContent = '\u062A\u0639\u0630\u0631 \u0627\u0644\u0627\u0639\u062A\u0645\u0627\u062F: ' + (q.errors ? q.errors.join(' | ') : why(q)); return; } detail.replaceChildren(info, H('div', { class: 'card' }, H('h3', {}, '\u062A\u0645 \u0625\u0635\u062F\u0627\u0631 \u0627\u0644\u062A\u0631\u062E\u064A\u0635 \u0628\u0639\u062F \u0627\u0644\u0645\u0648\u0627\u0641\u0642\u0629'), H('p', {}, '\u0627\u062D\u0641\u0638 \u0627\u0644\u0645\u0641\u062A\u0627\u062D \u0648\u0623\u0631\u0633\u0644\u0647 \u0644\u0644\u0639\u0645\u064A\u0644 \u0628\u0637\u0631\u064A\u0642\u0629 \u0622\u0645\u0646\u0629:'), H('code', { class: 'sr' }, q.serial), H('p', {}, 'License ID: ' + q.license_id + ' | Expiration: ' + (q.expires_at || 'Lifetime')))); msg.textContent = '\u062A\u0645 \u0627\u0639\u062A\u0645\u0627\u062F \u0627\u0644\u0637\u0644\u0628 \u0648\u0625\u0635\u062F\u0627\u0631 \u0627\u0644\u062A\u0631\u062E\u064A\u0635.'; await reload(); } } }, '\u0645\u0648\u0627\u0641\u0642\u0629 \u0648\u0625\u0635\u062F\u0627\u0631 \u062A\u0631\u062E\u064A\u0635'));
      buttons.push(H('button', { class: 'r', on: { click: async function () { if (!confirm('\u0631\u0641\u0636 \u0637\u0644\u0628 \u0627\u0644\u062F\u0641\u0639\u061F')) return; var q = await api('/payment-requests/' + id + '/review', 'POST', { status: 'rejected', admin_note: adminNote.value, public_note: publicNote.value }); msg.textContent = q.ok ? '\u062A\u0645 \u0631\u0641\u0636 \u0627\u0644\u0637\u0644\u0628.' : '\u062A\u0639\u0630\u0631 \u0627\u0644\u0631\u0641\u0636: ' + why(q); await reload(); await openRequest(id); } } }, '\u0631\u0641\u0636 \u0627\u0644\u0637\u0644\u0628'));
      buttons.push(H('button', { class: 'g', on: { click: async function () { var q = await api('/payment-requests/' + id + '/reveal-serial', 'POST', {}); if (!q.ok) { msg.textContent = '\u062A\u0639\u0630\u0631 \u0627\u0633\u062A\u0631\u062C\u0627\u0639 \u0627\u0644\u0645\u0641\u062A\u0627\u062D: ' + why(q); return; } detail.replaceChildren(info, H('div', { class: 'card' }, H('h3', {}, '\u0627\u0644\u0645\u0641\u062A\u0627\u062D \u0627\u0644\u0635\u0627\u062F\u0631'), H('code', { class: 'sr' }, q.serial))); } } }, '\u0625\u0638\u0647\u0627\u0631 \u0627\u0644\u0645\u0641\u062A\u0627\u062D \u0627\u0644\u0635\u0627\u062F\u0631'));
      detail.replaceChildren(info, H('div', { class: 'row' }, buttons));
    }
    main.replaceChildren(H('div', { class: 'card' }, H('h3', {}, '\u0637\u0644\u0628\u0627\u062A \u0627\u0644\u062F\u0641\u0639 \u0627\u0644\u064A\u062F\u0648\u064A'), H('p', {}, '\u0625\u0646\u0634\u0627\u0621 \u0627\u0644\u0637\u0644\u0628 \u0623\u0648 \u0625\u0631\u0633\u0627\u0644 \u0627\u0644\u0625\u062B\u0628\u0627\u062A \u0644\u0627 \u064A\u0641\u0639\u0651\u0644 \u0627\u0644\u062A\u0631\u062E\u064A\u0635. \u0627\u0644\u062A\u0631\u062E\u064A\u0635 \u064A\u0635\u062F\u0631 \u0641\u0642\u0637 \u0628\u0639\u062F \u0645\u0648\u0627\u0641\u0642\u0629 \u0627\u0644\u0645\u0634\u0631\u0641 \u0647\u0646\u0627.'), H('div', { class: 'row' }, product, statusFilter, H('button', { on: { click: reload } }, '\u062A\u062D\u062F\u064A\u062B \u0627\u0644\u0642\u0627\u0626\u0645\u0629')), msg, list), detail);
    await reload();
  };

  views.lic = async function () {
    var q = H('input', { placeholder: '\u0628\u062D\u062B: ID / Sale / \u0628\u0631\u064A\u062F Gumroad / Serial / \u0645\u0648\u0628\u0627\u064A\u0644 / \u0627\u0633\u0645' });
    var pr = H('select', {}, H('option', { value: '' }, '\u0643\u0644 \u0627\u0644\u0645\u0646\u062A\u062C\u0627\u062A'), appOptions(false));
    var so = H('select', {}, H('option', { value: '' }, '\u0643\u0644 \u0627\u0644\u0645\u0635\u0627\u062F\u0631'), H('option', { value: 'gumroad' }, 'gumroad'), H('option', { value: 'manual' }, 'manual'));
    var st = H('select', {}, ['', 'active', 'revoked', 'refunded', 'disputed', 'expired', 'pending'].map(function (x) { return H('option', { value: x }, x || '\u0643\u0644 \u0627\u0644\u062D\u0627\u0644\u0627\u062A'); }));
    var out = H('div', { class: 'card' });
    var det = H('div', { id: 'det' });
    async function go() {
      var u = new URLSearchParams({ q: q.value, product: pr.value, source: so.value, status: st.value });
      var r = await api('/licenses?' + u.toString());
      if (!r.ok) { out.replaceChildren(H('p', { class: 'err' }, '\u062A\u0639\u0630\u0631 \u062A\u062D\u0645\u064A\u0644 \u0627\u0644\u062A\u0631\u0627\u062E\u064A\u0635: ' + why(r))); return; }
      var rows = r.licenses.map(function (x) {
        return [H('button', { class: 'g', on: { click: function () { detail(x.license_id); } } }, '\u0639\u0631\u0636'), x.product_code, x.license_type,
          x.status + (x.gumroad_sync_status === 'pending' ? ' (sync \u0645\u0639\u0644\u0651\u0642)' : ''), x.customer_phone || '\u2014', x.devices + '/2', D(x.issued_at), x.key_mask];
      });
      out.replaceChildren(rows.length ? table(['', '\u0627\u0644\u0645\u0646\u062A\u062C', '\u0627\u0644\u0645\u0635\u062F\u0631', '\u0627\u0644\u062D\u0627\u0644\u0629', '\u0627\u0644\u0647\u0627\u062A\u0641', '\u0623\u062C\u0647\u0632\u0629', '\u062A\u0627\u0631\u064A\u062E', '\u0645\u0641\u062A\u0627\u062D'], rows) : H('p', {}, '\u0644\u0627 \u062A\u0648\u062C\u062F \u062A\u0631\u0627\u062E\u064A\u0635 \u0645\u0637\u0627\u0628\u0642\u0629.'));
    }
    async function detail(id) {
      var r = await api('/licenses/' + id);
      if (!r.ok) { det.replaceChildren(H('p', { class: 'err' }, '\u062A\u0639\u0630\u0631 \u062A\u062D\u0645\u064A\u0644 \u0627\u0644\u062A\u0631\u062E\u064A\u0635: ' + why(r))); return; }
      var l = r.license;
      var isG = l.license_type === 'gumroad';
      var msg = H('p', {});
      var keyBox = H('div', {});
      var devRows = r.devices.map(function (d) {
        return [d.device_name || d.device_fingerprint, d.app_version, D(d.last_seen_at), d.status,
          d.status === 'active' ? H('button', { class: 'g', on: { click: async function () {
            var x = await api('/licenses/' + id + '/devices/' + d.device_record_id + '/deactivate', 'POST');
            if (x.ok) { detail(id); } else { msg.textContent = '\u0641\u0634\u0644 \u062A\u0639\u0637\u064A\u0644 \u0627\u0644\u062C\u0647\u0627\u0632: ' + why(x); }
          } } }, '\u062A\u0639\u0637\u064A\u0644 \u0627\u0644\u062C\u0647\u0627\u0632') : ''];
      });
      var buttons = [H('button', { class: 'g', on: { click: async function () {
        var x = await api('/licenses/' + id + '/reveal-key', 'POST', {});
        if (!x.ok) { msg.textContent = '\u062A\u0639\u0630\u0631 \u0627\u0633\u062A\u0631\u062C\u0627\u0639 \u0627\u0644\u0645\u0641\u062A\u0627\u062D: ' + why(x) + (x.detail ? ' \u2014 ' + x.detail : ''); keyBox.replaceChildren(); return; }
        var copyKey = H('button', { on: { click: function (e) { try { navigator.clipboard.writeText(x.serial); e.target.textContent = '\u062A\u0645 \u0627\u0644\u0646\u0633\u062E'; } catch (err) { e.target.textContent = '\u0627\u0646\u0633\u062E \u064A\u062F\u0648\u064A\u0627\u064B'; } } } }, '\u0646\u0633\u062E \u0627\u0644\u0645\u0641\u062A\u0627\u062D');
        keyBox.replaceChildren(H('div', { class: 'card' }, H('b', {}, '\u0627\u0644\u0645\u0641\u062A\u0627\u062D \u0627\u0644\u0645\u062D\u0641\u0648\u0638 \u2014 ' + x.license_type), H('p', {}, H('code', { class: 'sr' }, x.serial)), copyKey));
        msg.textContent = '\u062A\u0645 \u0627\u0633\u062A\u0631\u062C\u0627\u0639 \u0627\u0644\u0645\u0641\u062A\u0627\u062D \u0645\u0646 \u0627\u0644\u0633\u062C\u0644 \u0627\u0644\u0645\u0634\u0641\u0631.';
      } } }, '\u0625\u0638\u0647\u0627\u0631 \u0627\u0644\u0645\u0641\u062A\u0627\u062D \u0627\u0644\u0645\u062D\u0641\u0648\u0638')];
      if (l.status !== 'revoked') {
        buttons.push(H('button', { class: 'r', on: { click: async function () {
          var text = isG ? '\u0633\u064A\u062A\u0645 \u0625\u0644\u063A\u0627\u0621 \u0627\u0644\u062A\u0631\u062E\u064A\u0635 \u0647\u0646\u0627 \u0648\u062A\u0639\u0637\u064A\u0644 \u0627\u0644\u0645\u0641\u062A\u0627\u062D \u0641\u064A Gumroad (\u0644\u0627 \u064A\u0644\u063A\u064A \u0627\u0644\u0627\u0634\u062A\u0631\u0627\u0643). \u0645\u062A\u0627\u0628\u0639\u0629\u061F' : '\u0625\u0644\u063A\u0627\u0621 \u0627\u0644\u062A\u0631\u062E\u064A\u0635\u061F';
          if (!confirm(text)) return;
          var x = await api('/licenses/' + id + '/revoke', 'POST', { reason: 'admin' });
          if (x.ok) { detail(id); go(); } else { msg.textContent = '\u0641\u0634\u0644 \u0627\u0644\u0625\u0644\u063A\u0627\u0621: ' + why(x); }
        } } }, isG ? '\u0625\u0644\u063A\u0627\u0621 + \u062A\u0639\u0637\u064A\u0644 \u0627\u0644\u0645\u0641\u062A\u0627\u062D \u0641\u064A Gumroad (\u0644\u0627 \u064A\u0644\u063A\u064A \u0627\u0644\u0627\u0634\u062A\u0631\u0627\u0643)' : '\u0625\u0644\u063A\u0627\u0621 \u0627\u0644\u062A\u0631\u062E\u064A\u0635'));
      }
      if (l.gumroad_sync_status === 'pending') {
        buttons.push(H('button', { on: { click: async function () {
          var x = await api('/licenses/' + id + '/gumroad-retry', 'POST');
          if (x.ok) { detail(id); go(); } else { msg.textContent = '\u0645\u0627 \u0632\u0627\u0644\u062A \u0627\u0644\u0645\u0632\u0627\u0645\u0646\u0629 \u0645\u0639\u0644\u0651\u0642\u0629: ' + (x.error || why(x)); }
        } } }, '\u0625\u0639\u0627\u062F\u0629 \u0645\u062D\u0627\u0648\u0644\u0629 \u0645\u0632\u0627\u0645\u0646\u0629 Gumroad'));
      }
      var customerName = H('input', { placeholder: '\u0627\u0633\u0645 \u0627\u0644\u0639\u0645\u064A\u0644', value: l.customer_name || l.customer_label || '' });
      var customerPhone = H('input', { placeholder: '\u0647\u0627\u062A\u0641 \u0627\u0644\u0639\u0645\u064A\u0644', value: l.customer_phone || '' });
      var customerEmail = H('input', { placeholder: '\u0628\u0631\u064A\u062F \u0627\u0644\u0634\u0631\u0627\u0621 (Gumroad)', value: l.buyer_email || l.customer_email || '', type:'email', disabled: isG });
      var customerLabel = H('input', { placeholder: '\u0648\u0635\u0641 / \u0627\u0633\u0645 \u0625\u0636\u0627\u0641\u064A', value: l.customer_label || '' });
      var planField = H('input', { placeholder: '\u0627\u0644\u062E\u0637\u0629', value: l.plan || '' });
      var expiryField = H('input', { type: 'date', disabled: isG });
      if (l.expires_at) expiryField.value = new Date(l.expires_at * 1000).toISOString().slice(0, 10);
      var notesField = H('textarea', { placeholder: '\u0645\u0644\u0627\u062D\u0638\u0627\u062A \u0625\u062F\u0627\u0631\u064A\u0629' }); notesField.value = l.notes || '';
      var saveDetails = H('button', { on: { click: async function () {
        var body = { customer_name: customerName.value, customer_phone: customerPhone.value, customer_label: customerLabel.value, notes: notesField.value }; if (!isG) body.customer_email = customerEmail.value;
        body.plan = planField.value; if (!isG) body.expires_at = expiryField.value ? expiryField.value + 'T23:59:59' : null;
        var x = await api('/licenses/' + id + '/update', 'POST', body);
        msg.textContent = x.ok ? '\u062A\u0645 \u062D\u0641\u0638 \u0628\u064A\u0627\u0646\u0627\u062A \u0627\u0644\u062A\u0631\u062E\u064A\u0635 \u062F\u0648\u0646 \u062A\u063A\u064A\u064A\u0631 \u0627\u0644\u0645\u0641\u062A\u0627\u062D \u0623\u0648 \u0625\u0646\u0634\u0627\u0621 \u062A\u0631\u062E\u064A\u0635 \u062C\u062F\u064A\u062F.' : '\u0641\u0634\u0644 \u0627\u0644\u062D\u0641\u0638: ' + (x.errors ? x.errors.join(' | ') : why(x));
        if (x.ok) detail(id);
      } } }, '\u062D\u0641\u0638 \u0628\u064A\u0627\u0646\u0627\u062A \u0627\u0644\u062A\u0631\u062E\u064A\u0635');
      det.replaceChildren(H('div', { class: 'card' },
        H('h3', {}, l.product_code + ' \u2014 ' + l.license_type + ' \u2014 ' + l.status),
        H('p', {}, 'ID: ', H('code', {}, l.license_id), ' | \u0627\u0644\u0645\u0635\u062F\u0631: ' + (isG ? 'Gumroad' : '\u062F\u0641\u0639 \u064A\u062F\u0648\u064A') + ' | \u062A\u0627\u0631\u064A\u062E \u0627\u0644\u0625\u0635\u062F\u0627\u0631: ' + D(l.issued_at) + ' | \u0627\u0644\u0627\u0646\u062A\u0647\u0627\u0621: ' + D(l.expires_at) + ' | \u0645\u0632\u0627\u0645\u0646\u0629 Gumroad: ' + l.gumroad_sync_status),
        H('h4', {}, '\u0628\u064A\u0627\u0646\u0627\u062A \u0627\u0644\u0639\u0645\u064A\u0644 \u0648\u0627\u0644\u062E\u0637\u0629'),
        H('div', { class: 'row' }, customerName, customerPhone), H('div', { class: 'row' }, customerEmail, customerLabel),
        H('div', { class: 'row' }, planField, expiryField), notesField, saveDetails,
        H('p', {}, '\u0627\u0644\u0628\u0631\u064A\u062F \u0627\u0644\u0625\u0644\u0643\u062A\u0631\u0648\u0646\u064A \u0644\u0644\u0634\u0631\u0627\u0621 \u0645\u062D\u0641\u0648\u0638 \u0644\u0644\u0639\u0631\u0636 \u0641\u0642\u0637. \u0628\u064A\u0627\u0646\u0627\u062A Gumroad \u0627\u0644\u0623\u0633\u0627\u0633\u064A\u0629 \u0648\u062A\u0632\u0627\u0645\u0646\u0647\u0627 \u0644\u0627 \u062A\u062A\u063A\u064A\u0631 \u0645\u0646 \u0647\u0646\u0627.'),
        table(['\u0627\u0644\u062C\u0647\u0627\u0632', '\u0627\u0644\u0625\u0635\u062F\u0627\u0631', '\u0622\u062E\u0631 \u0638\u0647\u0648\u0631', '\u0627\u0644\u062D\u0627\u0644\u0629', ''], devRows),
        H('div', { class: 'row' }, buttons), msg, keyBox,
        H('h4', {}, '\u0627\u0644\u0633\u062C\u0644'),
        table(['\u0627\u0644\u0645\u0634\u0631\u0641', '\u0627\u0644\u0625\u062C\u0631\u0627\u0621', '\u0627\u0644\u0648\u0642\u062A'], r.audit.map(function (a) { return [a.admin_id, a.action, D(a.timestamp)]; }))));
    }
    main.replaceChildren(H('div', { class: 'card' }, H('div', { class: 'row' }, q, pr, so, st, H('button', { on: { click: go } }, '\u0628\u062D\u062B'))), out, det);
    await go();
  };

  // ---------- view: issue a manual license ----------
  views.man = async function () {
    var pr = H('select', {}, appOptions(true));
    var plan = H('input', { placeholder: '\u0627\u0644\u062E\u0637\u0629 (plan)', value: 'standard' });
    var exp = H('input', { type: 'date' });
    var label = H('input', { placeholder: '\u0627\u0633\u0645/\u0648\u0635\u0641 \u0627\u0644\u0639\u0645\u064A\u0644' });
    var phone = H('input', { placeholder: '\u0631\u0642\u0645 \u0627\u0644\u0647\u0627\u062A\u0641 / WhatsApp (\u0627\u062E\u062A\u064A\u0627\u0631\u064A)' });
    var notes = H('textarea', { placeholder: '\u0645\u0644\u0627\u062D\u0638\u0627\u062A' });
    var out = H('div', {});
    var issue = H('button', { on: { click: async function () {
      var r = await api('/licenses/manual', 'POST', { product_code: pr.value, plan: plan.value, expires_at: exp.value || null, customer_label: label.value, customer_phone: phone.value, notes: notes.value });
      if (!r.ok) { out.replaceChildren(H('p', { class: 'err' }, '\u0641\u0634\u0644 \u0627\u0644\u0625\u0635\u062F\u0627\u0631: ' + why(r) + (r.detail ? ' (' + r.detail + ')' : ''))); return; }
      var copy = H('button', { on: { click: function (e) {
        try { navigator.clipboard.writeText(r.serial); e.target.textContent = '\u062A\u0645 \u0627\u0644\u0646\u0633\u062E'; } catch (x) { e.target.textContent = '\u0627\u0646\u0633\u062E \u064A\u062F\u0648\u064A\u0627\u064B'; }
      } } }, '\u0646\u0633\u062E');
      out.replaceChildren(H('div', { class: 'card' }, H('p', {}, '\u062A\u0645 \u0625\u0646\u0634\u0627\u0621 \u0627\u0644\u062A\u0631\u062E\u064A\u0635 \u0648\u062D\u0641\u0638 \u0627\u0644\u0645\u0641\u062A\u0627\u062D \u0628\u0635\u0648\u0631\u0629 \u0645\u0634\u0641\u0631\u0629. \u064A\u0645\u0643\u0646\u0643 \u0627\u0633\u062A\u0631\u062C\u0627\u0639\u0647 \u0644\u0627\u062D\u0642\u064B\u0627 \u0645\u0646 \u062A\u0628\u0648\u064A\u0628 \xAB\u0627\u0644\u062A\u0631\u0627\u062E\u064A\u0635\xBB \u0628\u0627\u0633\u062A\u062E\u062F\u0627\u0645 \u0632\u0631 \xAB\u0625\u0638\u0647\u0627\u0631 \u0627\u0644\u0645\u0641\u062A\u0627\u062D \u0627\u0644\u0645\u062D\u0641\u0648\u0638\xBB.'), H('p', {}, 'License ID: ', H('code', {}, r.license_id)), H('code', { class: 'sr' }, r.serial), H('p', {}, copy)));
    } } }, '\u0625\u0635\u062F\u0627\u0631');
    main.replaceChildren(H('div', { class: 'card' }, H('div', { class: 'row' }, pr, plan, exp), H('div', { class: 'row' }, label, phone), notes, issue), out);
  };

  // ---------- view: per-application remote configuration ----------
  views.cfg = async function () {
    var sel = H('select', {}, appOptions(false)), out = H('div', {}), msg = H('p', {}), version = 1;
    var supportUrl = H('input', { placeholder: 'https://support.example.com' });
    var supportEmail = H('input', { placeholder: 'support@example.com' });
    var docs = H('input', { placeholder: '\u0631\u0627\u0628\u0637 \u062F\u0644\u064A\u0644 \u0627\u0644\u0627\u0633\u062A\u062E\u062F\u0627\u0645 (HTTPS)' });
    var privacy = H('input', { placeholder: '\u0631\u0627\u0628\u0637 \u0633\u064A\u0627\u0633\u0629 \u0627\u0644\u062E\u0635\u0648\u0635\u064A\u0629 (HTTPS)' });
    var terms = H('input', { placeholder: '\u0631\u0627\u0628\u0637 \u0627\u0644\u0634\u0631\u0648\u0637 (HTTPS)' });
    var minSdk = H('input', { placeholder: 'Minimum SDK version', value: '1.0.0' });
    var minApp = H('input', { placeholder: 'Minimum app version', value: '0.0.0' });
    var channel = H('select', {}, H('option', { value: 'stable' }, 'Stable'), H('option', { value: 'beta' }, 'Beta'));
    var interval = H('input', { type: 'number', min: '1', max: '720', value: '24' });
    var features = H('textarea', { placeholder: '{"feature_name": true}', rows: '5' });
    var maintenance = H('select', {}, H('option', { value: 'false' }, '\u063A\u064A\u0631 \u0645\u0641\u0639\u0651\u0644'), H('option', { value: 'true' }, '\u0645\u0641\u0639\u0651\u0644'));
    var maintenanceAr = H('textarea', { placeholder: '\u0631\u0633\u0627\u0644\u0629 \u0627\u0644\u0635\u064A\u0627\u0646\u0629 \u0628\u0627\u0644\u0639\u0631\u0628\u064A\u0629', rows: '2' });
    var maintenanceEn = H('textarea', { placeholder: 'Maintenance message in English', rows: '2' });
    async function load() {
      msg.textContent = '';
      var r = await api('/app-config/' + sel.value);
      if (!r.ok) { out.replaceChildren(H('p', { class: 'err' }, '\u062A\u0639\u0630\u0631 \u062A\u062D\u0645\u064A\u0644 \u0625\u0639\u062F\u0627\u062F\u0627\u062A \u0627\u0644\u062A\u0637\u0628\u064A\u0642: ' + why(r))); return; }
      version = r.config_version; var c = r.config || {};
      supportUrl.value = c.support && c.support.url || '';
      supportEmail.value = c.support && c.support.email || '';
      docs.value = c.links && c.links.documentation || '';
      privacy.value = c.links && c.links.privacy || '';
      terms.value = c.links && c.links.terms || '';
      minSdk.value = c.client && c.client.minimum_sdk_version || '1.0.0';
      minApp.value = c.client && c.client.minimum_app_version || '0.0.0';
      channel.value = c.updates && c.updates.channel || 'stable';
      interval.value = String(c.updates && c.updates.check_interval_hours || 24);
      features.value = JSON.stringify(c.features || {}, null, 2);
      maintenance.value = String(!!(c.maintenance && c.maintenance.enabled));
      maintenanceAr.value = c.maintenance && c.maintenance.message && c.maintenance.message.ar || '';
      maintenanceEn.value = c.maintenance && c.maintenance.message && c.maintenance.message.en || '';
      out.replaceChildren(H('div', { class: 'card' }, H('h3', {}, '\u0631\u0648\u0627\u0628\u0637 \u0627\u0644\u062F\u0639\u0645 \u0648\u0627\u0644\u0645\u0633\u0627\u0639\u062F\u0629'), H('div', { class: 'row' }, supportUrl, supportEmail), H('div', { class: 'row' }, docs, privacy, terms)),
        H('div', { class: 'card' }, H('h3', {}, '\u062A\u0648\u0627\u0641\u0642 \u0627\u0644\u062A\u0637\u0628\u064A\u0642 \u0648\u0627\u0644\u0640 SDK'), H('div', { class: 'row' }, minSdk, minApp), H('p', {}, '\u0647\u0630\u0647 \u0627\u0644\u0642\u064A\u0645 \u0645\u0639\u0644\u0648\u0645\u0627\u062A \u062A\u0648\u0627\u0641\u0642 \u064A\u0642\u0631\u0623\u0647\u0627 \u0627\u0644\u0639\u0645\u064A\u0644\u061B \u0644\u0646 \u062A\u0645\u0646\u0639 \u0625\u0635\u062F\u0627\u0631\u0627\u062A \u0642\u062F\u064A\u0645\u0629 \u0645\u0646 \u0627\u0644\u0627\u062A\u0635\u0627\u0644 \u0625\u0644\u0627 \u0628\u0639\u062F \u0623\u0646 \u064A\u0637\u0628\u0642 \u0627\u0644\u062A\u0637\u0628\u064A\u0642 \u0633\u064A\u0627\u0633\u0629 \u0627\u0644\u062A\u0648\u0627\u0641\u0642.' )),
        H('div', { class: 'card' }, H('h3', {}, '\u0627\u0644\u062A\u062D\u062F\u064A\u062B\u0627\u062A'), H('div', { class: 'row' }, channel, interval), H('p', {}, '\u0642\u0646\u0627\u0629 Stable/Beta \u0648\u0641\u0627\u0635\u0644 \u0627\u0644\u0641\u062D\u0635 \u062A\u064F\u0642\u062F\u0651\u0645 \u0643\u0625\u0639\u062F\u0627\u062F\u0627\u062A \u0644\u0644\u0639\u0645\u064A\u0644. \u062A\u0631\u0634\u064A\u062D \u0645\u0644\u0641\u0627\u062A \u0627\u0644\u062A\u062D\u062F\u064A\u062B \u062D\u0633\u0628 \u0627\u0644\u0642\u0646\u0627\u0629 \u0633\u064A\u064F\u0641\u0639\u0651\u0644 \u0636\u0645\u0646 \u0645\u0631\u062D\u0644\u0629 \u0646\u0638\u0627\u0645 \u0627\u0644\u062A\u062D\u062F\u064A\u062B\u0627\u062A \u0627\u0644\u0645\u062A\u0642\u062F\u0645.')),
        H('div', { class: 'card' }, H('h3', {}, '\u062E\u0635\u0627\u0626\u0635 \u0627\u0644\u062A\u0637\u0628\u064A\u0642 (Feature Flags)'), H('p', {}, '\u0627\u0643\u062A\u0628 JSON \u064A\u062D\u062A\u0648\u064A \u0639\u0644\u0649 \u0645\u0641\u0627\u062A\u064A\u062D \u0648\u0642\u064A\u0645 true/false. \u063A\u064A\u0627\u0628 \u0627\u0644\u0645\u0641\u062A\u0627\u062D \u064A\u0639\u0646\u064A \u0623\u0646 \u0627\u0644\u0645\u064A\u0632\u0629 \u063A\u064A\u0631 \u0645\u0641\u0639\u0651\u0644\u0629.'), features),
        H('div', { class: 'card' }, H('h3', {}, '\u0648\u0636\u0639 \u0627\u0644\u0635\u064A\u0627\u0646\u0629'), maintenance, H('div', { class: 'row' }, maintenanceAr, maintenanceEn)));
    }
    var save = H('button', { on: { click: async function () {
      var flags; try { flags = JSON.parse(features.value || '{}'); } catch (e) { msg.textContent = '\u0635\u064A\u063A\u0629 Feature Flags \u0644\u064A\u0633\u062A JSON \u0635\u062D\u064A\u062D\u0629.'; return; }
      var body = { expected_config_version: version, support: { url: supportUrl.value.trim() || null, email: supportEmail.value.trim() || null }, links: { documentation: docs.value.trim() || null, privacy: privacy.value.trim() || null, terms: terms.value.trim() || null }, client: { minimum_sdk_version: minSdk.value.trim(), minimum_app_version: minApp.value.trim() }, updates: { channel: channel.value, check_interval_hours: Number(interval.value) }, features: flags, maintenance: { enabled: maintenance.value === 'true', message: { ar: maintenanceAr.value, en: maintenanceEn.value } } };
      var r = await api('/app-config/' + sel.value, 'POST', body);
      if (!r.ok) { msg.textContent = '\u0641\u0634\u0644 \u062D\u0641\u0638 \u0627\u0644\u0625\u0639\u062F\u0627\u062F\u0627\u062A: ' + (r.errors && r.errors.length ? r.errors.join(' | ') : why(r)); return; }
      version = r.config_version; msg.textContent = '\u062A\u0645 \u062D\u0641\u0638 \u0627\u0644\u0625\u0639\u062F\u0627\u062F\u0627\u062A. \u0631\u0642\u0645 \u0627\u0644\u0646\u0633\u062E\u0629: ' + version; await load();
    } } }, '\u062D\u0641\u0638 \u0625\u0639\u062F\u0627\u062F\u0627\u062A \u0627\u0644\u062A\u0637\u0628\u064A\u0642');
    sel.addEventListener('change', load);
    main.replaceChildren(H('div', { class: 'card' }, H('h3', {}, '\u0625\u0639\u062F\u0627\u062F\u0627\u062A \u0627\u0644\u062A\u0637\u0628\u064A\u0642 \u0627\u0644\u0645\u0631\u0643\u0632\u064A\u0629'), H('p', {}, '\u062A\u064F\u0642\u0631\u0623 \u0647\u0630\u0647 \u0627\u0644\u0642\u064A\u0645 \u0645\u0646 App Config API. \u064A\u0645\u0643\u0646\u0643 \u062A\u063A\u064A\u064A\u0631\u0647\u0627 \u062F\u0648\u0646 \u0625\u0635\u062F\u0627\u0631 \u0646\u0633\u062E\u0629 \u062C\u062F\u064A\u062F\u0629 \u0645\u0646 \u0627\u0644\u062A\u0637\u0628\u064A\u0642 \u0628\u0634\u0631\u0637 \u0623\u0646 \u064A\u0643\u0648\u0646 \u0627\u0644\u0639\u0645\u064A\u0644 \u0642\u062F \u0628\u064F\u0631\u0645\u062C \u0644\u0642\u0631\u0627\u0621\u0629 \u0627\u0644\u062D\u0642\u0644.'), sel), out, H('div', { class: 'card' }, save, msg));
    await load();
  };

  // ---------- view: updates ----------
  views.upd = async function () {
    var sel = H('select', {}, appOptions(false));
    var channel = H('select', {}, H('option',{value:'stable'},'Stable'),H('option',{value:'beta'},'Beta'));
    var rollout = H('input',{type:'number',min:'0',max:'100',value:'100',placeholder:'\u0646\u0633\u0628\u0629 \u0627\u0644\u0625\u0637\u0644\u0627\u0642 0-100'});
    var minSdk = H('input',{placeholder:'Minimum SDK version',value:'1.0.0'});
    var out = H('div', {}), msg = H('p', {}), uploadedRelease = null;

    var storageTest = H('button',{class:'g',on:{click:async function(){
      storageTest.disabled=true;msg.textContent='جارٍ اختبار Bucket الإصدارات دون لمس Bucket المدفوعات...';
      try { var result=await api('/updates/'+sel.value+'/storage-test','POST',{}); msg.textContent=result.ok?'نجح اختبار الرفع والتنزيل ومطابقة SHA-256 والحذف على Bucket الإصدارات.':'فشل الاختبار: '+why(result)+(result.error_code?' ('+result.error_code+')':''); }
      catch(e){msg.textContent='تعذر اختبار التخزين: '+String(e && e.message || e);}
      finally{storageTest.disabled=false;}
    }}},'اختبار Bucket الإصدارات');

    async function load(editId) {
      uploadedRelease = null;
      var code = sel.value, r = await api('/updates/' + code);
      if (!r.ok) { out.replaceChildren(H('p', { class: 'err' }, '\u062A\u0639\u0630\u0631 \u062A\u062D\u0645\u064A\u0644 \u0627\u0644\u062A\u062D\u062F\u064A\u062B\u0627\u062A: ' + why(r))); return; }
      var manifests = r.manifests || [], cur = manifests.filter(function(x){return x.is_current && (x.channel||'stable')===channel.value;})[0];
      var selected = editId ? manifests.find(function(x){return String(x.id)===String(editId);}) : (manifests[0] || null);
      var data = selected ? selected.manifest : null;
      var editing = selected ? selected.id : null;
      var f = {};
      function field(k, ph) { f[k] = H('input', { placeholder: ph }); if(data && data[k] !== undefined) f[k].value = String(data[k]); return f[k]; }
      var nar = H('textarea', { placeholder: '\u0645\u0644\u062E\u0635 \u0627\u0644\u062A\u062D\u062F\u064A\u062B \u0628\u0627\u0644\u0639\u0631\u0628\u064A\u0629 \u2014 \u0645\u0627 \u0627\u0644\u062C\u062F\u064A\u062F\u061F' }); nar.value = data && data.notes ? data.notes.ar : '';
      var nen = H('textarea', { placeholder: 'Update summary in English' }); nen.value = data && data.notes ? data.notes.en : '';
      var man = H('select', {}, H('option', { value: '0' }, '\u063A\u064A\u0631 \u0625\u062C\u0628\u0627\u0631\u064A'), H('option', { value: '1' }, '\u0625\u062C\u0628\u0627\u0631\u064A')); man.value = data && data.mandatory ? '1' : '0';
      function payload(pub) { return { product_code:code, version:f.v.value, release_date:f.d.value, minimum_supported_version:f.m.value, minimum_sdk_version:minSdk.value, channel:channel.value, rollout_percentage:parseInt(rollout.value,10), mandatory:man.value==='1', download_url:f.u.value, sha256:f.s.value.trim().toLowerCase(), size_bytes:parseInt(f.z.value,10), notes:{ar:nar.value,en:nen.value}, revoked_license_ids:data && Array.isArray(data.revoked_license_ids)?data.revoked_license_ids:[], payment_info:data ? data.payment_info : null, draft_id:editing, publish:pub }; }

      var releaseFile = H('input',{type:'file',accept:'.exe,.msi,.msix,.zip'});
      var uploadStatus = H('span',{});
      async function uploadRelease() {
        var file = releaseFile.files && releaseFile.files[0];
        if (!file) { uploadStatus.textContent='اختر ملف التثبيت أولاً.'; return; }
        if (!/\.(exe|msi|msix|zip)$/i.test(file.name) || file.size < 1 || file.size > 2147483648) { uploadStatus.textContent='امتداد الملف أو حجمه غير مقبول.'; return; }
        uploadStatus.textContent='جارٍ حساب SHA-256 وتجهيز رابط الرفع...';
        try {
          var digest = await crypto.subtle.digest('SHA-256',await file.arrayBuffer());
          var sha = Array.from(new Uint8Array(digest)).map(function(x){return x.toString(16).padStart(2,'0');}).join('');
          var ticket = await api('/updates/'+code+'/upload-url','POST',{version:f.v.value.trim(),file_name:file.name,size_bytes:file.size,sha256:sha});
          if (!ticket.ok) { uploadStatus.textContent='تعذر تجهيز الرفع: '+why(ticket)+(ticket.detail_code?' ('+ticket.detail_code+')':''); return; }
          var sent = await fetch(ticket.upload_url,{method:'PUT',headers:{'Content-Type':ticket.content_type,'x-amz-meta-sha256':sha},body:file});
          if (!sent.ok) { uploadStatus.textContent='فشل رفع الملف إلى B2 (HTTP '+sent.status+').'; return; }
          uploadedRelease={object_key:ticket.object_key,sha256:sha,size_bytes:file.size,version:f.v.value.trim()};
          f.s.value=sha; f.z.value=String(file.size);
          uploadStatus.textContent='تم رفع الملف إلى Bucket الإصدارات بنجاح. يمكنك الآن نشره.';
        } catch(e) { uploadStatus.textContent='تعذر الرفع: '+String(e && e.message || e); }
      
      }
      async function send(pub) { var data=payload(pub), path='/updates/'+code; if(pub){if(!uploadedRelease || uploadedRelease.version!==f.v.value.trim()){msg.textContent='ارفع ملف الإصدار إلى Bucket الإصدارات أولاً قبل النشر.';return;} data.object_key=uploadedRelease.object_key;data.sha256=uploadedRelease.sha256;data.size_bytes=uploadedRelease.size_bytes;path+='/publish';} var x=await api(path,'POST',data); if(x.ok){msg.textContent=(pub?'تم نشر':'تم حفظ')+' الإصدار '+x.version+'.'; await load();} else msg.textContent='خطأ: '+(x.errors&&x.errors.length?x.errors.join(' | '):why(x)); }
      async function rollback(){var x=await api('/updates/'+code+'/rollback','POST',{channel:channel.value});if(x.ok){msg.textContent='\u062A\u0645 \u0627\u0644\u0631\u062C\u0648\u0639 \u0625\u0644\u0649 \u0627\u0644\u0625\u0635\u062F\u0627\u0631 '+x.version;await load();}else msg.textContent='\u0644\u0627 \u064A\u0645\u0643\u0646 \u0627\u0644\u062A\u0631\u0627\u062C\u0639: '+why(x);}
      var history = manifests.map(function(x){var summary=x.manifest&&x.manifest.notes?(x.manifest.notes.ar+' / '+x.manifest.notes.en):'';var actions=[H('button',{class:'g',on:{click:function(){load(x.id);}}},'\u0639\u0631\u0636 / \u062A\u0639\u062F\u064A\u0644')];if(x.published&&!x.revoked_at){actions.push(H('button',{class:'r',on:{click:async function(){if(confirm('\u0625\u0644\u063A\u0627\u0621 \u0647\u0630\u0627 \u0627\u0644\u0625\u0635\u062F\u0627\u0631\u061F')){var z=await api('/updates/'+code+'/'+x.id+'/revoke','POST');msg.textContent=z.ok?'\u062A\u0645 \u0625\u0644\u063A\u0627\u0621 \u0627\u0644\u0625\u0635\u062F\u0627\u0631':why(z);await load();}}}},'\u0625\u0644\u063A\u0627\u0621'));if(x.channel==='beta')actions.push(H('button',{on:{click:async function(){if(confirm('\u062A\u0631\u0642\u064A\u0629 \u0625\u0635\u062F\u0627\u0631 Beta \u0625\u0644\u0649 Stable\u061F')){var z=await api('/updates/'+code+'/'+x.id+'/promote','POST');msg.textContent=z.ok?'\u062A\u0645\u062A \u0627\u0644\u062A\u0631\u0642\u064A\u0629 \u0625\u0644\u0649 Stable':why(z);await load();}}}},'\u062A\u0631\u0642\u064A\u0629 \u0625\u0644\u0649 Stable'));}return [actions,x.version,x.channel||'stable',x.rollout_percentage+'%',x.is_current?'\u0627\u0644\u062D\u0627\u0644\u064A':'',x.revoked_at?'\u0645\u0644\u063A\u0649':(x.published?'\u0645\u0646\u0634\u0648\u0631':'\u0645\u0633\u0648\u062F\u0629'),D(x.published_at),summary.slice(0,140)];});
      out.replaceChildren(H('div',{class:'card'},H('h3',{},'\u0628\u064A\u0627\u0646\u0627\u062A \u0627\u0644\u062A\u062D\u062F\u064A\u062B'),H('p',{},'\u0627\u0644\u0625\u0635\u062F\u0627\u0631 \u0627\u0644\u062D\u0627\u0644\u064A \u0627\u0644\u0645\u0646\u0634\u0648\u0631: '+(cur?cur.version+' \u2014 '+D(cur.published_at):'\u0644\u0627 \u064A\u0648\u062C\u062F \u0625\u0635\u062F\u0627\u0631 \u0645\u0646\u0634\u0648\u0631')),H('p',{},editing?'\u062A\u0639\u062F\u064A\u0644 \u0633\u062C\u0644 '+editing+' \u2014 \u062D\u0641\u0638 \u0627\u0644\u062A\u0639\u062F\u064A\u0644 \u0639\u0644\u0649 \u0633\u062C\u0644 \u0645\u0646\u0634\u0648\u0631 \u064A\u0646\u0634\u0626 \u0633\u062C\u0644\u064B\u0627 \u062C\u062F\u064A\u062F\u064B\u0627 \u062D\u0641\u0627\u0638\u064B\u0627 \u0639\u0644\u0649 \u0627\u0644\u062A\u0627\u0631\u064A\u062E.':'\u0627\u0644\u0646\u0645\u0648\u0630\u062C \u0645\u062D\u0645\u0651\u0644 \u0628\u0628\u064A\u0627\u0646\u0627\u062A \u0622\u062E\u0631 \u062A\u062D\u062F\u064A\u062B\u061B \u064A\u0645\u0643\u0646\u0643 \u062A\u0639\u062F\u064A\u0644\u0647\u0627 \u0648\u062D\u0641\u0638\u0647\u0627 \u0643\u0645\u0633\u0648\u062F\u0629 \u0623\u0648 \u0646\u0634\u0631\u0647\u0627.'),H('div',{class:'row'},field('v','Version 1.0.0'),field('m','Minimum supported version'),field('d','2026-11-20T00:00:00Z')),H('div',{class:'row'},H('label',{},'\u0627\u0644\u0642\u0646\u0627\u0629',channel),H('label',{},'Minimum SDK',minSdk),H('label',{},'\u0646\u0633\u0628\u0629 \u0627\u0644\u0625\u0637\u0644\u0627\u0642 %',rollout)),field('u','Legacy HTTPS URL (old releases only)'),H('div',{class:'row'},releaseFile,H('button',{class:'g',on:{click:uploadRelease}},'رفع ملف الإصدار إلى B2'),uploadStatus),H('div',{class:'row'},field('s','SHA-256 (64 hex)'),field('z','File size in bytes'),man),nar,nen,H('div',{class:'row'},H('button',{class:'g',on:{click:function(){send(false);}}},'\u062D\u0641\u0638 \u0643\u0645\u0633\u0648\u062F\u0629'),H('button',{on:{click:function(){if(confirm('\u0646\u0634\u0631 \u0647\u0630\u0627 \u0627\u0644\u0625\u0635\u062F\u0627\u0631 \u0633\u064A\u062C\u0639\u0644\u0647 \u0627\u0644\u062A\u062D\u062F\u064A\u062B \u0627\u0644\u062D\u0627\u0644\u064A \u0644\u0644\u0639\u0645\u0644\u0627\u0621. \u0645\u062A\u0627\u0628\u0639\u0629\u061F'))send(true);}}},'\u0646\u0634\u0631 \u0627\u0644\u062A\u062D\u062F\u064A\u062B'),H('button',{class:'g',on:{click:function(){load();}}},'\u0625\u0635\u062F\u0627\u0631 \u062C\u062F\u064A\u062F \u0645\u0646 \u0628\u064A\u0627\u0646\u0627\u062A \u0627\u0644\u062D\u0627\u0644\u064A'),H('button',{class:'r',on:{click:rollback}},'\u0627\u0644\u062A\u0631\u0627\u062C\u0639 \u0644\u0644\u0625\u0635\u062F\u0627\u0631 \u0627\u0644\u0633\u0627\u0628\u0642'))),H('div',{class:'card'},H('h3',{},'\u0633\u062C\u0644 \u0627\u0644\u062A\u062D\u062F\u064A\u062B\u0627\u062A \u0627\u0644\u0633\u0627\u0628\u0642\u0629 \u0648\u0645\u0644\u062E\u0635\u0627\u062A\u0647\u0627'),history.length?table(['\u0625\u062C\u0631\u0627\u0621\u0627\u062A','\u0627\u0644\u0625\u0635\u062F\u0627\u0631','\u0627\u0644\u0642\u0646\u0627\u0629','\u0627\u0644\u0646\u0633\u0628\u0629','\u0627\u0644\u062D\u0627\u0644\u064A','\u0627\u0644\u062D\u0627\u0644\u0629','\u0627\u0644\u062A\u0627\u0631\u064A\u062E','\u0645\u0644\u062E\u0635 \u0627\u0644\u062A\u062D\u062F\u064A\u062B'],history):H('p',{},'\u0644\u0627 \u062A\u0648\u062C\u062F \u062A\u062D\u062F\u064A\u062B\u0627\u062A \u0645\u0633\u062C\u0644\u0629 \u0628\u0639\u062F.')));
    }
    sel.addEventListener('change',function(){msg.textContent='';load();}); channel.addEventListener('change',function(){msg.textContent='';load();});
    main.replaceChildren(H('div',{class:'card'},H('h3',{},'\u0625\u062F\u0627\u0631\u0629 \u062A\u062D\u062F\u064A\u062B\u0627\u062A \u0627\u0644\u062A\u0637\u0628\u064A\u0642\u0627\u062A'),H('p',{},'\u064A\u062F\u0639\u0645 \u0627\u0644\u0646\u0638\u0627\u0645 \u0642\u0646\u0648\u0627\u062A Stable \u0648Beta\u060C \u0627\u0644\u0625\u0637\u0644\u0627\u0642 \u0627\u0644\u062A\u062F\u0631\u064A\u062C\u064A\u060C \u062D\u062F SDK \u0627\u0644\u0623\u062F\u0646\u0649\u060C \u0625\u0644\u063A\u0627\u0621 \u0625\u0635\u062F\u0627\u0631\u060C \u0648\u0627\u0644\u062A\u0631\u0642\u064A\u0629 \u0645\u0646 Beta \u0625\u0644\u0649 Stable. \u0627\u0644\u0625\u0635\u062F\u0627\u0631\u0627\u062A \u0627\u0644\u062C\u0632\u0626\u064A\u0629 \u062A\u062D\u062A\u0627\u062C \u0639\u0645\u0644\u0627\u0621 Update API v2.'),sel,channel,storageTest),out,msg);
    await load();
  };

  // ---------- view: webhooks + diagnostics ----------
  views.wh = async function () {
    var d = await api('/diagnostics');
    var e = await api('/webhooks');
    if (!d.ok) { return fail('\u062A\u0639\u0630\u0631 \u062A\u062D\u0645\u064A\u0644 \u0627\u0644\u062A\u0634\u062E\u064A\u0635: ' + why(d), 'wh'); }
    var regMsg = H('p', {});
    var register = H('button', { on: { click: async function () {
      var r = await api('/webhooks/register', 'POST');
      regMsg.textContent = r.subscriptions ? JSON.stringify(r.subscriptions) : why(r);
    } } }, '\u062A\u0633\u062C\u064A\u0644 \u0627\u0634\u062A\u0631\u0627\u0643\u0627\u062A Gumroad');
    var rows = (e.ok ? e.events : []).map(function (x) {
      var retry = '';
      if (x.processing_status === 'failed') {
        retry = H('button', { on: { click: async function () {
          var r = await api('/webhooks/' + x.event_id + '/retry', 'POST');
          if (!r.ok) { regMsg.textContent = '\u0641\u0634\u0644\u062A \u0625\u0639\u0627\u062F\u0629 \u0627\u0644\u0645\u0639\u0627\u0644\u062C\u0629: ' + (r.error || why(r)); }
          views.wh();
        } } }, '\u0625\u0639\u0627\u062F\u0629');
      }
      return [x.resource_name, x.processing_status, x.error_message || '', D(x.received_at), retry];
    });
    main.replaceChildren(
      H('div', { class: 'card' }, H('h3', {}, '\u0627\u0644\u062A\u0634\u062E\u064A\u0635'), H('pre', { style: 'direction:ltr;white-space:pre-wrap' }, JSON.stringify(d, null, 1)), register, regMsg),
      H('div', { class: 'card' }, H('h3', {}, '\u0627\u0644\u0623\u062D\u062F\u0627\u062B'), e.ok ? table(['\u0627\u0644\u062D\u062F\u062B', '\u0627\u0644\u062D\u0627\u0644\u0629', '\u062E\u0637\u0623', '\u0627\u0644\u0648\u0642\u062A', ''], rows) : H('p', { class: 'err' }, '\u062A\u0639\u0630\u0631 \u062A\u062D\u0645\u064A\u0644 \u0627\u0644\u0623\u062D\u062F\u0627\u062B: ' + why(e)))
    );
  };

  // ---------- view: manual subscriptions ----------
  views.subs = async function () {
    var r=await api('/subscriptions'); if(!r.ok)return fail('\u062A\u0639\u0630\u0631 \u062A\u062D\u0645\u064A\u0644 \u0627\u0644\u0627\u0634\u062A\u0631\u0627\u0643\u0627\u062A: '+why(r),'subs');
    var rows=(r.subscriptions||[]).map(function(s){var actions='';if(!s.cancel_at_period_end&&['active','renewal_due','grace'].indexOf(s.status)>=0)actions=H('button',{class:'r',on:{click:async function(){if(confirm('\u0625\u0644\u063A\u0627\u0621 \u0627\u0644\u062A\u062C\u062F\u064A\u062F \u0639\u0646\u062F \u0646\u0647\u0627\u064A\u0629 \u0627\u0644\u0641\u062A\u0631\u0629\u061F')){var z=await api('/subscriptions/'+s.subscription_id+'/cancel','POST');if(!z.ok)banner(why(z));await show('subs');}}}},'\u0625\u0644\u063A\u0627\u0621 \u0639\u0646\u062F \u0646\u0647\u0627\u064A\u0629 \u0627\u0644\u0641\u062A\u0631\u0629');return [s.product_code,s.buyer_email||'\u2014',s.customer_phone||'\u2014',s.plan_code,s.amount_snapshot+' '+s.currency_snapshot,s.status,D(s.period_end),s.grace_days,yesno(!!s.cancel_at_period_end),actions];});
    main.replaceChildren(card('\u0627\u0644\u0627\u0634\u062A\u0631\u0627\u0643\u0627\u062A \u0627\u0644\u064A\u062F\u0648\u064A\u0629',table(['\u0627\u0644\u062A\u0637\u0628\u064A\u0642','\u0627\u0644\u0628\u0631\u064A\u062F','\u0627\u0644\u0647\u0627\u062A\u0641','\u0627\u0644\u062E\u0637\u0629','\u0627\u0644\u0633\u0639\u0631','\u0627\u0644\u062D\u0627\u0644\u0629','\u0646\u0647\u0627\u064A\u0629 \u0627\u0644\u0641\u062A\u0631\u0629','\u0627\u0644\u0633\u0645\u0627\u062D','\u0625\u0644\u063A\u0627\u0621 \u0645\u062C\u062F\u0648\u0644',''],rows)));
  };
  // ---------- dashboard-only administration notifications ----------
  views.notify = async function () {
    var r=await api('/notifications');if(!r.ok)return fail('\u062A\u0639\u0630\u0631 \u062A\u062D\u0645\u064A\u0644 \u0625\u0634\u0639\u0627\u0631\u0627\u062A \u0627\u0644\u0625\u062F\u0627\u0631\u0629: '+why(r),'notify');
    var unread=Number(r.unread_count||0),msg=H('p',{}),canManage=['owner','support','finance'].indexOf(currentAdminRole)>=0;
    var readAll=canManage?H('button',{class:'g',on:{click:async function(){var z=await api('/notifications/read-all','POST');msg.textContent=z.ok?'\u062A\u0645 \u0648\u0636\u0639 \u0643\u0644 \u0627\u0644\u0625\u0634\u0639\u0627\u0631\u0627\u062A \u0643\u0645\u0642\u0631\u0648\u0621\u0629.':why(z);await show('notify');}}},'\u062A\u062D\u062F\u064A\u062F \u0627\u0644\u0643\u0644 \u0643\u0645\u0642\u0631\u0648\u0621'):null;
    var rows=(r.notifications||[]).map(function(n){
      var d=n.details||{}, phone=String(d.customer_phone||''), phoneDigits=phone.replace(/[^0-9]/g,'');
      var contact=[d.customer_name,d.customer_email,d.customer_phone].filter(Boolean).join(' | ')||'\u0644\u0627 \u062A\u0648\u062C\u062F \u0628\u064A\u0627\u0646\u0627\u062A \u062A\u0648\u0627\u0635\u0644 \u0645\u0633\u062C\u0644\u0629';
      var actions=[];
      if(phoneDigits.length>=5) actions.push(H('a',{href:'https://wa.me/'+phoneDigits,target:'_blank',rel:'noopener noreferrer'},'\u0641\u062A\u062D WhatsApp'));
      if((currentAdminRole==='owner'||currentAdminRole==='support')&&n.target_type==='license'&&n.target_id) actions.push(H('button',{class:'g',on:{click:async function(){await show('lic');}}},'\u0641\u062A\u062D \u0627\u0644\u062A\u0631\u0627\u062E\u064A\u0635'));
      if((currentAdminRole==='owner'||currentAdminRole==='finance')&&n.target_type==='payment_request'&&n.target_id) actions.push(H('button',{class:'g',on:{click:async function(){await show('requests');}}},'\u0641\u062A\u062D \u0637\u0644\u0628\u0627\u062A \u0627\u0644\u062F\u0641\u0639'));
      if(currentAdminRole==='owner'&&n.target_type==='subscription'&&n.target_id) actions.push(H('button',{class:'g',on:{click:async function(){await show('subs');}}},'\u0641\u062A\u062D \u0627\u0644\u0627\u0634\u062A\u0631\u0627\u0643\u0627\u062A'));
      if(canManage){
        if(n.status==='unread') actions.push(H('button',{on:{click:async function(){var z=await api('/notifications/'+n.notification_id+'/read','POST');if(!z.ok)banner(why(z));await show('notify');}}},'\u0645\u0642\u0631\u0648\u0621'));
        else actions.push(H('span',{},'\u0645\u0642\u0631\u0648\u0621'));
        actions.push(H('button',{class:'r',on:{click:async function(){var z=await api('/notifications/'+n.notification_id+'/archive','POST');if(!z.ok)banner(why(z));await show('notify');}}},'\u0623\u0631\u0634\u0641\u0629'));
      } else actions.push(H('span',{},'\u0639\u0631\u0636 \u0641\u0642\u0637'));
      return [n.severity,n.title,n.message,contact,D(n.created_at),actions];
    });
    var legacy=H('p',{},'\u0625\u0631\u0633\u0627\u0644 \u0627\u0644\u0628\u0631\u064A\u062F \u0627\u0644\u0625\u0644\u0643\u062A\u0631\u0648\u0646\u064A \u0645\u062A\u0648\u0642\u0641 \u0628\u0627\u0644\u0643\u0627\u0645\u0644. \u0627\u0644\u0631\u0633\u0627\u0626\u0644 \u0627\u0644\u0642\u062F\u064A\u0645\u0629 \u0641\u064A Outbox \u0644\u0646 \u062A\u064F\u0631\u0633\u0644\u060C \u0648\u064A\u062D\u062A\u0641\u0638 \u0627\u0644\u0646\u0638\u0627\u0645 \u0628\u0647\u0627 \u0643\u0633\u062C\u0644 \u062A\u0627\u0631\u064A\u062E\u064A \u0641\u0642\u0637.');
    var intro=H('p',{},'\u063A\u064A\u0631 \u0627\u0644\u0645\u0642\u0631\u0648\u0621: '+unread+' \u2014 \u0627\u0644\u0625\u0634\u0639\u0627\u0631\u0627\u062A \u0647\u0646\u0627 \u062F\u0627\u062E\u0644 \u0644\u0648\u062D\u0629 \u0627\u0644\u062A\u062D\u0643\u0645 \u0641\u0642\u0637. \u0627\u0644\u0639\u0645\u0644\u0627\u0621 \u062A\u062A\u0645 \u0645\u062A\u0627\u0628\u0639\u062A\u0647\u0645 \u064A\u062F\u0648\u064A\u064B\u0627 \u0639\u0628\u0631 WhatsApp.'+(canManage?'':' \u2014 \u0635\u0644\u0627\u062D\u064A\u062A\u0643 \u062A\u0633\u0645\u062D \u0628\u0627\u0644\u0639\u0631\u0636 \u0641\u0642\u0637.'));
    main.replaceChildren(card('\u0645\u0631\u0643\u0632 \u0625\u0634\u0639\u0627\u0631\u0627\u062A \u0627\u0644\u0625\u062F\u0627\u0631\u0629',intro,H('div',{class:'row'},readAll,msg)),card('\u0627\u0644\u0625\u0634\u0639\u0627\u0631\u0627\u062A \u0627\u0644\u062D\u0627\u0644\u064A\u0629',rows.length?table(['\u0627\u0644\u062E\u0637\u0648\u0631\u0629','\u0627\u0644\u0639\u0646\u0648\u0627\u0646','\u0627\u0644\u062A\u0641\u0627\u0635\u064A\u0644','\u0628\u064A\u0627\u0646\u0627\u062A \u0627\u0644\u0639\u0645\u064A\u0644','\u0627\u0644\u062A\u0627\u0631\u064A\u062E','\u0625\u062C\u0631\u0627\u0621\u0627\u062A'],rows):H('p',{},'\u0644\u0627 \u062A\u0648\u062C\u062F \u0625\u0634\u0639\u0627\u0631\u0627\u062A \u062D\u0627\u0644\u064A\u0629.')),card('\u0633\u064A\u0627\u0633\u0629 \u0627\u0644\u062A\u0648\u0627\u0635\u0644 \u0627\u0644\u062D\u0627\u0644\u064A\u0629',legacy));
  };
  // ---------- view: operations, alerts and backups ----------
  views.ops = async function () {
    var d=await api('/diagnostics'),a=await api('/alerts'),b=await api('/backups');if(!d.ok)return fail('\u062A\u0639\u0630\u0631 \u062A\u062D\u0645\u064A\u0644 \u0627\u0644\u062A\u0634\u062E\u064A\u0635: '+why(d),'ops');
    var msg=H('p',{}),run=H('button',{on:{click:async function(){run.disabled=true;var z=await api('/backups/run','POST');run.disabled=false;msg.textContent=z.ok&&z.backup&&z.backup.verified?'\u062A\u0645 \u0625\u0646\u0634\u0627\u0621 \u0646\u0633\u062E\u0629 \u0627\u062D\u062A\u064A\u0627\u0637\u064A\u0629 \u0648\u0627\u0644\u062A\u062D\u0642\u0642 \u0645\u0646\u0647\u0627: '+JSON.stringify(z.backup):z.ok&&z.backup&&z.backup.skipped?'\u0627\u0644\u0646\u0633\u062E \u0627\u0644\u0627\u062D\u062A\u064A\u0627\u0637\u064A \u063A\u064A\u0631 \u0645\u0641\u0639\u0651\u0644 \u0628\u0639\u062F: '+z.backup.skipped:'\u0641\u0634\u0644 \u0627\u0644\u0646\u0633\u062E \u0627\u0644\u0627\u062D\u062A\u064A\u0627\u0637\u064A: '+why(z);await show('ops');}},},'\u0625\u0646\u0634\u0627\u0621 \u0646\u0633\u062E\u0629 \u0627\u062D\u062A\u064A\u0627\u0637\u064A\u0629 \u0627\u0644\u0622\u0646');
    var restoreMsg=H('p',{}),restore=H('button',{class:'warn',on:{click:async function(){restore.disabled=true;restoreMsg.textContent='جارٍ إنشاء نسخة احتياطية واختبار استعادتها في قاعدة معزولة...';var z=await api('/backups/restore-test','POST');restore.disabled=false;if(z.ok&&z.backup&&z.restore&&z.restore.verified){restoreMsg.textContent='نجح اختبار النسخ والاستعادة: '+z.restore.table_count+' جدول، '+z.restore.row_count+' سجل. تم تنظيف قاعدة الاختبار بعد التحقق.';}else{restoreMsg.textContent='لم يكتمل الاختبار: '+why(z)+(z.detail_code?' ('+z.detail_code+')':'');}}}},'إنشاء نسخة واختبار استعادتها');
    var alertRows=(a.alerts||[]).map(function(x){var actions=[];if(x.status==='open')actions.push(H('button',{class:'g',on:{click:async function(){await api('/alerts/'+x.alert_id+'/acknowledge','POST');await show('ops');}}},'\u0627\u0633\u062A\u0644\u0627\u0645'));if(x.status!=='resolved')actions.push(H('button',{on:{click:async function(){await api('/alerts/'+x.alert_id+'/resolve','POST');await show('ops');}}},'\u062D\u0644'));return [x.severity,x.alert_type,x.message,x.status,D(x.created_at),actions];});
    var backupRows=(b.backups||[]).map(function(x){return [x.status,D(x.created_at),x.table_count,x.row_count,x.size_bytes,x.sha256.slice(0,16)+'\u2026'];});
    main.replaceChildren(card('\u062D\u0627\u0644\u0629 \u0627\u0644\u062A\u0634\u063A\u064A\u0644',H('div',{},H('pre',{style:'direction:ltr;white-space:pre-wrap'},JSON.stringify(d,null,1)),run,restore,restoreMsg,msg)),card('\u0627\u0644\u062A\u0646\u0628\u064A\u0647\u0627\u062A \u0627\u0644\u062A\u0634\u063A\u064A\u0644\u064A\u0629',table(['\u0627\u0644\u062E\u0637\u0648\u0631\u0629','\u0627\u0644\u0646\u0648\u0639','\u0627\u0644\u0648\u0635\u0641','\u0627\u0644\u062D\u0627\u0644\u0629','\u0627\u0644\u062A\u0627\u0631\u064A\u062E',''],alertRows)),card('\u0627\u0644\u0646\u0633\u062E \u0627\u0644\u0627\u062D\u062A\u064A\u0627\u0637\u064A\u0629 \u0627\u0644\u0645\u0634\u0641\u0631\u0629 \u0639\u0644\u0649 Backblaze B2',table(['\u0627\u0644\u062D\u0627\u0644\u0629','\u0627\u0644\u062A\u0627\u0631\u064A\u062E','\u0627\u0644\u062C\u062F\u0627\u0648\u0644','\u0627\u0644\u0633\u062C\u0644\u0627\u062A','\u0627\u0644\u062D\u062C\u0645','SHA-256'],backupRows)));
  };
  // ---------- view: administrator roles ----------
  views.users = async function () {
    var r=await api('/users');if(!r.ok)return fail('\u062A\u0639\u0630\u0631 \u062A\u062D\u0645\u064A\u0644 \u0627\u0644\u0635\u0644\u0627\u062D\u064A\u0627\u062A: '+why(r),'users');
    var email=H('input',{placeholder:'admin@example.com',type:'email'}),role=H('select',{},[['owner','Owner'],['support','Support'],['finance','Finance'],['release_manager','Release Manager'],['readonly','Read Only']].map(function(x){return H('option',{value:x[0]},x[1]);})),enabled=H('select',{},H('option',{value:'1'},'\u0645\u0641\u0639\u0651\u0644'),H('option',{value:'0'},'\u0645\u0639\u0637\u0651\u0644')),msg=H('p',{});
    var save=H('button',{on:{click:async function(){var z=await api('/users','POST',{email:email.value.trim(),role:role.value,enabled:enabled.value==='1'});msg.textContent=z.ok?'\u062A\u0645 \u062D\u0641\u0638 \u0627\u0644\u0635\u0644\u0627\u062D\u064A\u0629':why(z);await show('users');}}},'\u062D\u0641\u0638 \u0627\u0644\u0645\u0634\u0631\u0641');
    var rows=(r.users||[]).map(function(u){return [u.email,u.role,yesno(!!u.enabled),u.created_by,D(u.created_at)];});
    main.replaceChildren(card('\u0625\u062F\u0627\u0631\u0629 \u0635\u0644\u0627\u062D\u064A\u0627\u062A \u0627\u0644\u0645\u0634\u0631\u0641\u064A\u0646',H('p',{},r.bootstrap_mode?'\u0648\u0636\u0639 \u0627\u0644\u062A\u0647\u064A\u0626\u0629: \u0623\u0648\u0644 \u0625\u0636\u0627\u0641\u0629 \u0633\u062A\u0633\u062C\u0644 \u062D\u0633\u0627\u0628\u0643 \u0627\u0644\u062D\u0627\u0644\u064A \u0643\u0640 Owner.':'\u0623\u0636\u0641 \u0623\u0648 \u062D\u062F\u0651\u062B \u0627\u0644\u0645\u0634\u0631\u0641\u064A\u0646 \u062D\u0633\u0628 \u0623\u0642\u0644 \u0635\u0644\u0627\u062D\u064A\u0629 \u0644\u0627\u0632\u0645\u0629.'),H('div',{class:'row'},email,role,enabled,save),msg),card('\u0627\u0644\u0645\u0634\u0631\u0641\u0648\u0646 \u0627\u0644\u0645\u0633\u062C\u0644\u0648\u0646',table(['\u0627\u0644\u0628\u0631\u064A\u062F','\u0627\u0644\u062F\u0648\u0631','\u0627\u0644\u062D\u0627\u0644\u0629','\u0623\u0636\u064A\u0641 \u0628\u0648\u0627\u0633\u0637\u0629','\u0627\u0644\u062A\u0627\u0631\u064A\u062E'],rows)));
  };

  // ---------- startup: show the menu immediately, never leave a blank page ----------
  window.addEventListener('error', function (ev) { banner('\u062E\u0637\u0623 \u0641\u064A \u0627\u0644\u0648\u0627\u062C\u0647\u0629: ' + (ev && ev.message ? ev.message : 'unknown')); });
  window.addEventListener('unhandledrejection', function () { banner('\u0641\u0634\u0644 \u0637\u0644\u0628 \u063A\u064A\u0631 \u0645\u062A\u0648\u0642\u0639. \u0623\u0639\u062F \u062A\u062D\u0645\u064A\u0644 \u0627\u0644\u0635\u0641\u062D\u0629.'); });
  renderNav();
  show('dash');
  api('/me').then(function (m) {
    currentAdminRole = m.ok ? String(m.role || '') : '';
    document.querySelector('#me').textContent = m.ok ? (m.email || '') : '';
    if (!m.ok) { banner('\u062A\u0639\u0630\u0631 \u0627\u0644\u062A\u062D\u0642\u0642 \u0645\u0646 \u0647\u0648\u064A\u0629 \u0627\u0644\u0645\u0634\u0631\u0641 (/me): ' + why(m)); }
  });
})();
<\/script></body></html>`;

async function featureContext(env,req){
  let b;try{b=await readJson(req.clone(),8192);}catch(e){return {error:fail(e.code||"INVALID_REQUEST")};}
  if(!b||typeof b!=="object"||Array.isArray(b))return {error:fail("INVALID_REQUEST")};
  const product=String(b.product_code||"").toUpperCase(),deviceId=b.device_id,appVersion=b.app_version;
  if(!CODE_RE.test(product)||typeof deviceId!=="string"||!/^[\x21-\x7E]{8,256}$/.test(deviceId)||typeof appVersion!=="string"||!SEMVER.test(appVersion))return {error:fail("INVALID_REQUEST")};
  if(!await rateLimit(env,req,"feature_access",120,":"+product+":"+await sha256hex(deviceId)))return {error:fail("RATE_LIMITED")};
  const app=await getApp(env,product);if(!app||!app.enabled)return {error:fail("UNKNOWN_PRODUCT")};
  const deviceHash=await sha256hex(deviceId);let grant=null,plan="free",licenseHash=null;
  if(typeof b.license_key==="string"&&b.license_key.trim()){
    if(!["gumroad","manual"].includes(b.license_type))return {error:fail("INVALID_LICENSE_TYPE")};
    const checked=await licenseOp(env,req.clone(),"check");
    const data=await checked.json().catch(()=>null);
    if(!checked.ok||!data||data.ok!==true||!data.grant)return {error:J(data||{ok:false,code:"LICENSE_CHECK_FAILED"},checked.status)};
    grant=data.grant;plan="pro";licenseHash=await sha256hex(b.license_key.trim().toUpperCase());
  }
  const settings=await env.DB.prepare("SELECT * FROM app_feature_settings WHERE product_code=?").bind(product).first();
  if(!settings)return {error:fail("FEATURES_NOT_CONFIGURED",404)};
  return {b,product,deviceId,deviceHash,appVersion,grant,plan,licenseHash,settings};
}
async function resolveFeaturePolicy(env,ctx,featureId){
  const row=await env.DB.prepare("SELECT * FROM feature_registry WHERE product_code=? AND feature_id=? AND status='active' AND global_enabled=1 AND registry_version<=?").bind(ctx.product,featureId,ctx.settings.approved_registry_version).first();
  if(!row)return null;
  let policy=await env.DB.prepare("SELECT * FROM feature_policies WHERE product_code=? AND feature_id=? AND plan_code=?").bind(ctx.product,featureId,ctx.plan).first();
  if(!policy&&ctx.plan==="pro")policy=await env.DB.prepare("SELECT * FROM feature_policies WHERE product_code=? AND feature_id=? AND plan_code='free'").bind(ctx.product,featureId).first();
  let override=null;
  if(ctx.licenseHash)override=await env.DB.prepare("SELECT * FROM feature_access_overrides WHERE product_code=? AND feature_id=? AND subject_type='license' AND subject_hash=? AND (expires_at IS NULL OR expires_at>?)").bind(ctx.product,featureId,ctx.licenseHash,now()).first();
  if(!override)override=await env.DB.prepare("SELECT * FROM feature_access_overrides WHERE product_code=? AND feature_id=? AND subject_type='device' AND subject_hash=? AND (expires_at IS NULL OR expires_at>?)").bind(ctx.product,featureId,ctx.deviceHash,now()).first();
  const required=ctx.plan==="free"&&JSON.parse(ctx.settings.required_free_feature_ids_json||"[]").includes(featureId);
  const enabled=ctx.settings.global_enabled===1&&(override?override.enabled===1:(required||!!policy?.enabled));
  const limit=override?override.limit_count:policy?.limit_count??null;
  const period=override?override.period:policy?.period||"none";
  const scope=override?(override.subject_type==="license"?"license":"device"):policy?.scope||"device";
  const offline=override?false:!!policy?.offline_allowed;
  return {feature_id:featureId,feature_kind:row.feature_kind,enabled,limit_count:limit,period,scope,offline_allowed:offline,source:override?"override":policy?"policy":required?"required_free":"default"};
}
async function signedFeatureEntitlements(env,req){
  const ctx=await featureContext(env,req);if(ctx.error)return ctx.error;
  const registry=await env.DB.prepare("SELECT feature_id FROM feature_registry WHERE product_code=? AND status='active' AND global_enabled=1 AND registry_version<=? ORDER BY feature_id").bind(ctx.product,ctx.settings.approved_registry_version).all();
  const features={};let freeEnabled=0;
  for(const f of registry.results){const item=await resolveFeaturePolicy(env,ctx,f.feature_id);if(item){features[f.feature_id]=item;if(item.enabled&&ctx.plan==="free")freeEnabled++;}}
  if(ctx.settings.global_enabled===1&&ctx.plan==="free"&&freeEnabled<ctx.settings.minimum_free_feature_count)return fail("FREE_FEATURE_POLICY_INCOMPLETE",503,{minimum:ctx.settings.minimum_free_feature_count,enabled:freeEnabled});
  const t=now(),expires=ctx.grant?Math.min(ctx.grant.offline_grace_until||t+GRACE_SECONDS,t+GRACE_SECONDS):t+86400;
  const payload={schema_version:1,product_code:ctx.product,plan_code:ctx.plan,license_id:ctx.grant?.license_id||null,device_fingerprint:ctx.deviceHash,policy_version:ctx.settings.policy_version,registry_version:ctx.settings.approved_registry_version,issued_at:t,expires_at:expires,features};
  return J({ok:true,algorithm:"Ed25519",entitlements:payload,signature:await signObj(env,"HMZ-FEATURE-ENTITLEMENTS-V1",payload)});
}
async function consumeFeature(env,req){
  const ctx=await featureContext(env,req);if(ctx.error)return ctx.error;
  const featureId=String(ctx.b.feature_id||"");
  if(!/^[a-z][a-z0-9_]{1,63}$/.test(featureId))return fail("INVALID_FEATURE_ID");
  const access=await resolveFeaturePolicy(env,ctx,featureId);
  if(!access)return fail("UNKNOWN_FEATURE",404);
  const t=now(),eventId=crypto.randomUUID();
  if(!access.enabled){
    await env.DB.prepare("INSERT INTO feature_usage_events(event_id,product_code,feature_id,principal_type,principal_hash,window_key,outcome,created_at) VALUES(?,?,?,?,?,?,?,?)").bind(eventId,ctx.product,featureId,ctx.plan==="pro"?"license":"device",ctx.plan==="pro"?await sha256hex(ctx.grant.license_id):ctx.deviceHash,"none","feature_disabled",t).run();
    return fail("FEATURE_DISABLED",403,{feature_id:featureId});
  }
  if(access.limit_count===null||access.period==="none"){
    await env.DB.prepare("INSERT INTO feature_usage_events(event_id,product_code,feature_id,principal_type,principal_hash,window_key,outcome,created_at) VALUES(?,?,?,?,?,?,?,?)").bind(eventId,ctx.product,featureId,ctx.plan==="pro"?"license":"device",ctx.plan==="pro"?await sha256hex(ctx.grant.license_id):ctx.deviceHash,"none","accepted",t).run();
    return J({ok:true,allowed:true,feature_id:featureId,unlimited:true});
  }
  const principalType=access.scope==="license"?"license":"device";
  const principalHash=principalType==="license"?await sha256hex(ctx.grant.license_id):ctx.deviceHash;
  if(principalType==="license"&&!ctx.grant)return fail("LICENSE_REQUIRED",403);
  let windowKey="total";
  if(access.period==="day")windowKey="day:"+Math.floor(t/86400);
  else if(access.period==="week")windowKey="week:"+Math.floor(t/604800);
  else if(access.period==="month"){const d=new Date(t*1000);windowKey="month:"+d.getUTCFullYear()+"-"+String(d.getUTCMonth()+1).padStart(2,"0");}
  const result=await env.DB.prepare("INSERT INTO feature_usage_buckets(product_code,feature_id,principal_type,principal_hash,window_key,used_count,last_event_id,updated_at) VALUES(?,?,?,?,?,1,?,?) ON CONFLICT(product_code,feature_id,principal_type,principal_hash,window_key) DO UPDATE SET used_count=used_count+1,last_event_id=excluded.last_event_id,updated_at=excluded.updated_at WHERE used_count < ?").bind(ctx.product,featureId,principalType,principalHash,windowKey,eventId,t,access.limit_count).run();
  const bucket=await env.DB.prepare("SELECT used_count FROM feature_usage_buckets WHERE product_code=? AND feature_id=? AND principal_type=? AND principal_hash=? AND window_key=?").bind(ctx.product,featureId,principalType,principalHash,windowKey).first();
  const accepted=result.meta.changes>0,outcome=accepted?"accepted":"quota_exceeded";
  await env.DB.prepare("INSERT INTO feature_usage_events(event_id,product_code,feature_id,principal_type,principal_hash,window_key,outcome,used_after,created_at) VALUES(?,?,?,?,?,?,?,?,?)").bind(eventId,ctx.product,featureId,principalType,principalHash,windowKey,outcome,bucket?.used_count??null,t).run();
  if(!accepted)return fail("FEATURE_QUOTA_EXCEEDED",429,{feature_id:featureId,limit:access.limit_count,period:access.period,used:bucket?.used_count??access.limit_count});
  return J({ok:true,allowed:true,feature_id:featureId,used:bucket.used_count,limit:access.limit_count,period:access.period,reset_window:windowKey});
}

async function publicProductCatalog(env, req) {
  if (!await rateLimit(env, req, "app_catalog", 15)) return fail("RATE_LIMITED");
  const rows = await env.DB.prepare(
    "SELECT product_code FROM products WHERE enabled=1 ORDER BY product_name COLLATE NOCASE, product_code"
  ).all();
  const products = [];
  for (const row of rows.results || []) {
    const code = String(row.product_code || "");
    if (!CODE_RE.test(code)) continue;
    const response = await publicAppConfig(env, req, code);
    if (response.status === 429) return fail("RATE_LIMITED", 429);
    if (!response.ok) return fail("CATALOG_INCOMPLETE", 503);
    let config;
    try { config = await response.json(); } catch { return fail("CATALOG_INCOMPLETE", 503); }
    const app = config.application;
    if (!config.ok || !app || app.enabled !== true || app.product_code !== code) return fail("CATALOG_INCOMPLETE", 503);
    const gumroad = Array.isArray(config.payments?.gumroad_purchase_options)
      ? config.payments.gumroad_purchase_options : [];
    const purchase = gumroad.find((item) => item && typeof item.checkout_url === "string" &&
      item.checkout_url.startsWith("https://"));
    products.push({
      product_code: code,
      name: String(app.name || ""),
      description: String(app.description || ""),
      homepage_url: typeof app.homepage_url === "string" ? app.homepage_url : null,
      purchase_url: purchase?.checkout_url || app.homepage_url || null,
      price_amount: purchase?.price_amount ?? null,
      currency: purchase?.currency ?? null,
      current_version: config.updates?.current_version || null
    });
  }
  const payload = { ok: true, api_version: "v1", schema_version: 1, products };
  const body = JSON.stringify(payload);
  const etag = '"' + await sha256hex(body) + '"';
  const headers = {
    "content-type": "application/json; charset=utf-8",
    "cache-control": "public, max-age=300, stale-while-revalidate=900",
    "etag": etag,
    "vary": "Accept-Encoding",
    ...SECURITY_HEADERS
  };
  if (req.headers.get("if-none-match") === etag) return new Response(null, { status: 304, headers });
  return new Response(body, { status: 200, headers });
}
__name(publicProductCatalog, "publicProductCatalog");
async function route(req, env) {
  const url = new URL(req.url), p = url.pathname, m = req.method;
  if (p === "/health" && m === "GET") {
    try {
      await env.DB.prepare("SELECT 1").first();
      return J({ ok: true, service: "HMZ License Server", api_version: "v1", database: "connected" });
    } catch {
      return J({ ok: false, service: "HMZ License Server", api_version: "v1", database: "unavailable" }, 503);
    }
  }
  if (p === "/") return J({ ok: true, service: "HMZ License Server", api_version: "v1" });
  if (p === "/api/v1/public-key" && m === "GET") return J({ ok: true, algorithm: "Ed25519", public_key_b64: await publicKeyB64(env) });
  if (p === "/api/v1/catalog" && m === "GET") return publicProductCatalog(env, req);
  if(p==="/api/v1/features/entitlements"&&m==="POST")return signedFeatureEntitlements(env,req);
  if(p==="/api/v1/features/consume"&&m==="POST")return consumeFeature(env,req);
  let x;
  if (p === "/api/v1/licenses/activate" && m === "POST") return licenseOp(env, req, "activate");
  if (p === "/api/v1/licenses/check" && m === "POST") return licenseOp(env, req, "check");
  if (p === "/api/v1/licenses/deactivate-device" && m === "POST") return licenseOp(env, req, "deactivate");
  if ((x = /^\/api\/v2\/releases\/([A-Za-z0-9]+)\/download-url$/.exec(p)) && m === "POST") return issueReleaseDownload(env,req,x[1]);
  if ((x = /^\/api\/v2\/updates\/([A-Za-z0-9]+)\.json$/.exec(p)) && m === "GET") return serveUpdateV2(env, req, x[1]);
  if ((x = /^\/api\/v1\/updates\/([A-Za-z0-9]+)\.json$/.exec(p)) && m === "GET") return serveUpdate(env, req, x[1]);
  if ((x = /^\/api\/v1\/apps\/([A-Za-z0-9]+)\/config\.json$/.exec(p)) && m === "GET") return publicAppConfig(env, req, x[1]);
  if ((x = /^\/api\/v1\/payment-info\/([A-Za-z0-9]+)\.json$/.exec(p)) && m === "GET") return publicPaymentInfo(env, req, x[1]);
  if ((x = /^\/api\/v1\/purchase-catalog\/([A-Za-z0-9]+)\.json$/.exec(p)) && m === "GET") return publicPurchaseCatalog(env, req, x[1]);
  if (p === "/api/v1/payment-requests" && m === "POST") return createPublicPaymentRequest(env, req);
  if ((x = /^\/api\/v1\/payment-requests\/([0-9a-f-]{36})\/proof$/.exec(p)) && m === "POST") return uploadPaymentProof(env, req, x[1]);
  if ((x = /^\/api\/v1\/payment-requests\/([0-9a-f-]{36})\/license$/.exec(p)) && m === "GET") return publicPaymentRequestLicense(env, req, x[1]);
  if ((x = /^\/api\/v1\/payment-requests\/([0-9a-f-]{36})$/.exec(p)) && m === "GET") return publicPaymentRequestStatus(env, req, x[1]);
  if ((x = /^\/api\/v1\/webhooks\/gumroad\/([A-Za-z0-9_-]{16,200})$/.exec(p)) && m === "POST") return webhook(req, env, x[1]);
  if (p.startsWith("/api/v1/portal/")) return fail("PORTAL_DISABLED", 503, { feature: "customer_portal" });
  if (p === "/portal" && m === "GET") return secureHtmlResponse(PORTAL_DISABLED_HTML);
  if (p === "/admin/b2-storage-test" && m === "GET") {
    const who = await verifyAccess(req, env);
    if (!who) return new Response("Forbidden", { status: 403, headers: { "cache-control": "no-store", ...SECURITY_HEADERS } });
    const access = await resolveAdminRole(env, who.email);
    if (!access || access.role !== "owner") return fail("FORBIDDEN");
    return secureHtmlResponse("<!doctype html><html lang=\"ar\" dir=\"rtl\"><head><meta charset=\"utf-8\"><meta name=\"viewport\" content=\"width=device-width,initial-scale=1\"><title>HMZ-Bytes | اختبار تخزين B2</title><style>body{font:16px system-ui;max-width:720px;margin:40px auto;padding:0 18px;color:#18202a}button{padding:12px 20px;border:0;border-radius:8px;background:#155eef;color:white;font-size:16px;cursor:pointer}button:disabled{opacity:.6}pre{white-space:pre-wrap;background:#f3f5f7;padding:16px;border-radius:8px;min-height:80px}</style></head><body><h2>اختبار Backblaze B2</h2><p>سيتم إنشاء ملف اختبار عشوائي مؤقت داخل <b>system-tests/</b>، ثم رفعه وتنزيله ومقارنة SHA-256 وحذفه فورًا. لن يتم إنشاء طلب دفع أو تعديل بيانات العملاء.</p><button id=\"run\">ابدأ الاختبار</button><pre id=\"result\">لم يبدأ الاختبار بعد.</pre><script>const b=document.getElementById(\"run\"),o=document.getElementById(\"result\");b.addEventListener(\"click\",async()=>{b.disabled=true;o.textContent=\"جارٍ تنفيذ الرفع والتنزيل والتحقق والحذف...\";try{const r=await fetch(\"/api/v1/admin/b2-storage-test\",{method:\"POST\",headers:{\"content-type\":\"application/json\",\"x-hmz-admin\":\"1\"},body:\"{}\"});const j=await r.json();o.textContent=JSON.stringify(j,null,2);if(j.ok)o.textContent+=\"\\n\\nنجح الاختبار بالكامل وتم التحقق من حذف الملف.\";else o.textContent+=\"\\n\\nلم يكتمل الاختبار. راجع error_code وحالة delete_verified.\";}catch(e){o.textContent=\"تعذر الاتصال: \"+String(e);}finally{b.disabled=false;}});</script></body></html>");
  }
  if (p.startsWith("/api/v1/admin/") || p === "/api/v1/admin") return admin(req, env, url);
  if ((p === "/admin" || p === "/admin/") && m === "GET") {
    if (!await verifyAccess(req, env)) return new Response("Forbidden", { status: 403, headers: { "cache-control": "no-store", ...SECURITY_HEADERS } });
    return secureHtmlResponse(UI);
  }
  return fail("NOT_FOUND");
}
__name(route, "route");
function routeLabel(pathname) {
  const p = String(pathname || "");
  if (p.startsWith("/api/v1/webhooks/")) return "webhook";
  if (p.startsWith("/api/v1/admin")) return "admin_api";
  if (p === "/admin" || p === "/admin/") return "admin_ui";
  if (p.startsWith("/api/v1/licenses/")) return "licenses";
  if (p.startsWith("/api/v1/features/")) return "features";
  if (p.startsWith("/api/v1/updates/") || p.startsWith("/api/v2/updates/")) return "updates";
  if (p.startsWith("/api/v2/releases/")) return "release_download";
  if (p === "/api/v1/catalog") return "app_catalog";
  if (p.startsWith("/api/v1/apps/") && p.endsWith("/config.json")) return "app_config";
  if (p.startsWith("/api/v1/payment-info/") || p.startsWith("/api/v1/purchase-catalog/")) return "payment_config";
  if (p === "/api/v1/payment-requests" || p.startsWith("/api/v1/payment-requests/")) return "payment_request";
  if (p === "/health" || p === "/" || p === "/api/v1/public-key") return p;
  return "other";
}
__name(routeLabel, "routeLabel");
var worker_default = {
  async fetch(req, env) {
    if (env.FEATURE_TEST_MODE === "true") {
      const testPath = new URL(req.url).pathname;
      const testMethod = String(req.method).toUpperCase();
      let allowed = ["/", "/health", "/admin", "/admin/", "/api/v1/public-key", "/api/v1/catalog", "/api/v1/features/entitlements", "/api/v1/features/consume"].includes(testPath);
      if (testPath.startsWith("/api/v1/admin/")) {
        const adminPath = testPath.slice("/api/v1/admin".length);
        const getPaths = ["/me", "/stats", "/apps", "/features", "/features/usage"];
        const postPaths = ["/features/registry/sync", "/features/registry/approve", "/features/registry/reject", "/features/registry/toggle", "/features/settings", "/features/policy", "/features/override"];
        allowed = (testMethod === "GET" && getPaths.includes(adminPath)) || (testMethod === "POST" && (postPaths.includes(adminPath) || /^\/features\/override\/[0-9a-f-]{36}$/.test(adminPath)));
      }
      if (!allowed) return J({ ok: false, code: "TEST_MODE_ROUTE_DISABLED", message: "This endpoint is disabled in feature-test mode." }, 404);
    }
    const started = Date.now();
    let route_id = "unknown";
    try {
      try {
        route_id = routeLabel(new URL(req.url).pathname);
      } catch {
      }
      const response = await route(req, env);
      const elapsed = Date.now() - started;
      if (response.status >= 500 || elapsed >= 1500) console.warn(JSON.stringify({ event: response.status >= 500 ? "request_server_error" : "request_slow", route: route_id, method: String(req.method).slice(0, 8), status: response.status, duration_ms: elapsed }));
      return response;
    } catch (e) {
      if (route_id === "unknown") {
        try {
          route_id = routeLabel(new URL(req.url).pathname);
        } catch {
        }
      }
      console.error(JSON.stringify({ event: "unhandled_error", code: "SERVER_ERROR", route: route_id, method: String(req.method).slice(0, 8), duration_ms: Date.now() - started, error_type: String(e && e.name || "Error").slice(0, 40) }));
      return fail("SERVER_ERROR");
    }
  },
  async scheduled(controller, env, ctx) {
    const task = runScheduledTasks(env, controller?.scheduledTime || Date.now(), controller?.cron || "");
    if (ctx?.waitUntil) ctx.waitUntil(task);
    else await task;
  },
  async queue(batch, env) {
    for (const message of batch.messages || []) {
      const id = String(message.body?.notification_id || "");
      if (id && env?.DB) {
        try {
          await env.DB.prepare("UPDATE notification_outbox SET status='dead',last_error_code='email_delivery_disabled' WHERE notification_id=? AND status IN ('queued','retry','sending')").bind(id).run();
        } catch {
        }
      }
      message.ack();
    }
  }
};
export {
  GRACE_SECONDS,
  MAX_DEVICES_PER_LICENSE,
  MAX_OFFLINE_GRACE_DAYS,
  canon,
  classify404,
  worker_default as default,
  interpret,
  newSerial,
  publicKeyB64,
  routeLabel,
  validateManifest
};
async function runB2StorageSelfTest(env, adminEmail) {
  const id = crypto.randomUUID();
  const key = "system-tests/" + id + "_probe";
  const bytes = crypto.getRandomValues(new Uint8Array(64));
  const expected = await sha256bytes(bytes);
  let put = false, get = false, sha256_match = false, deleted = false, error_code = null;
  const safeError = (e) => { const m = String(e?.message || "storage_test_failed"); return /^b2_[a-z0-9_]+$/.test(m) ? m : "storage_test_failed"; };
  try {
    await b2PutObject(env, key, bytes, "application/octet-stream"); put = true;
    const response = await b2GetObject(env, key); if (!response) throw new Error("b2_test_object_missing"); get = true;
    const received = new Uint8Array(await response.arrayBuffer()); sha256_match = await sha256bytes(received) === expected;
    if (!sha256_match) throw new Error("b2_test_integrity_mismatch");
  } catch (e) { error_code = safeError(e); }
  finally { try { await b2DeleteObject(env, key); const remaining = await b2GetObject(env, key); if (remaining !== null) throw new Error("b2_test_delete_not_verified"); deleted = true; } catch (e) { if (!error_code) error_code = safeError(e); } }
  const ok = put && get && sha256_match && deleted;
  try { await audit(env, adminEmail, "b2_storage_self_test", "storage_test", id, { put, get, sha256_match, deleted, ok, error_code, object_key: key }); } catch {}
  return J({ ok, checks: { put, get, sha256_match, delete_verified: deleted }, error_code, ...(deleted ? {} : { cleanup_object_key: key }) }, ok ? 200 : 503);
}

//# sourceMappingURL=worker.js.map
