// Typed errors for @spanstack/client. Zero dependencies, plain ESM.

export class SpanstackError extends Error {
  /**
   * @param {string} message
   * @param {{status?: number, code?: string, body?: unknown, cause?: unknown}} [options]
   */
  constructor(message, options = {}) {
    super(message);
    this.name = 'SpanstackError';
    this.status = options.status ?? 0;
    this.code = options.code ?? 'spanstack_error';
    this.body = options.body ?? null;
    if (options.cause !== undefined) this.cause = options.cause;
  }
}

/** HTTP 422 with per-field messages: `error.fields = { email: ['...'] }`. */
export class ValidationError extends SpanstackError {
  constructor(message, options = {}) {
    super(message, { ...options, status: options.status ?? 422, code: 'validation_error' });
    this.name = 'ValidationError';
    /** @type {Record<string, string[]>} */
    this.fields = options.fields ?? {};
    // Alias matching the wire envelope key.
    this.errors = this.fields;
  }
}

/** HTTP 401 (bad credentials, expired/invalid token, refresh failure). */
export class AuthError extends SpanstackError {
  constructor(message, options = {}) {
    super(message, { ...options, status: options.status ?? 401, code: 'auth_error' });
    this.name = 'AuthError';
  }
}

/** fetch itself rejected (DNS, connection refused, CORS, offline...). */
export class NetworkError extends SpanstackError {
  constructor(message, options = {}) {
    super(message, { ...options, status: 0, code: 'network_error' });
    this.name = 'NetworkError';
  }
}

/** The client-side timeout elapsed before a response arrived. */
export class TimeoutError extends SpanstackError {
  constructor(message, options = {}) {
    super(message, { ...options, status: 0, code: 'timeout' });
    this.name = 'TimeoutError';
    this.timeout = options.timeout ?? null;
  }
}

/**
 * Build the right typed error from a parsed response body.
 * Understands the Spanstack envelope:
 *   { success: false, error: { status, message }, errors?: { field: [msg] } }
 */
export function errorFromResponse(status, body) {
  const envelopeError =
    body && typeof body === 'object' && body.error && typeof body.error === 'object'
      ? body.error
      : null;
  const message =
    (envelopeError && typeof envelopeError.message === 'string' && envelopeError.message) ||
    (body && typeof body === 'object' && typeof body.message === 'string' && body.message) ||
    `Request failed with status ${status}`;
  if (status === 422) {
    const raw =
      body && typeof body === 'object' && body.errors && typeof body.errors === 'object'
        ? body.errors
        : {};
    const fields = {};
    for (const [field, messages] of Object.entries(raw)) {
      fields[field] = Array.isArray(messages) ? messages.map(String) : [String(messages)];
    }
    return new ValidationError(message, { status, body, fields });
  }
  if (status === 401) return new AuthError(message, { status, body });
  return new SpanstackError(message, { status, body, code: `http_${status}` });
}
