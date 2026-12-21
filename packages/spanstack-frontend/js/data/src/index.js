// @spanstack/data — zero-dependency client for the Spanstack Studio Data API
// (Milestone 9). Talks to /api/data/* on a Studio backend.
//
//   import { createDataClient } from '@spanstack/data';
//   const data = createDataClient({ baseUrl: 'http://127.0.0.1:8765', token });
//   const { workbook } = await data.importWorkbook({ filename: 'sales.csv', content: csvText });
//   await data.editCell(workbook.id, { sheet: 'sales', ref: 'B2', value: '=SUM(B3:B9)' });
//   const { table } = await data.analytics(workbook.id, { operation: 'describe' });
//   const { svg } = await data.chart(workbook.id, { type: 'bar', x: 'region', y: 'revenue' });
//   const pdf = await data.reportDownload(workbook.id, { title: 'Sales', format: 'pdf' });
//
// The token is the Studio launch token, sent as `X-Studio-Token`
// (override with `tokenHeader: 'Authorization'` for app backends that
// mount the same routes behind Bearer auth). Responses are plain JSON
// ({ workbook } / { table } / { svg } / { error }); the Spanstack envelope
// { success, data } is also unwrapped when present.

export class SpanstackDataError extends Error {
  /**
   * @param {string} message
   * @param {{status?: number, code?: string, body?: unknown, cause?: unknown}} [options]
   */
  constructor(message, options = {}) {
    super(message);
    this.name = 'SpanstackDataError';
    this.status = options.status ?? 0;
    this.code = options.code ?? 'data_error';
    this.body = options.body ?? null;
    if (options.cause !== undefined) this.cause = options.cause;
  }
}

/** HTTP 401/403 (missing/invalid Studio token). */
export class DataAuthError extends SpanstackDataError {
  constructor(message, options = {}) {
    super(message, { ...options, status: options.status ?? 401, code: 'auth_error' });
    this.name = 'DataAuthError';
  }
}

/** HTTP 404 (workbook/sheet not found). */
export class DataNotFoundError extends SpanstackDataError {
  constructor(message, options = {}) {
    super(message, { ...options, status: 404, code: 'not_found' });
    this.name = 'DataNotFoundError';
  }
}

/** HTTP 501 (spanstack-data core package not installed on the backend). */
export class DataUnavailableError extends SpanstackDataError {
  constructor(message, options = {}) {
    super(message, { ...options, status: 501, code: 'unavailable' });
    this.name = 'DataUnavailableError';
  }
}

/** fetch itself rejected (DNS, connection refused, CORS, offline...). */
export class DataNetworkError extends SpanstackDataError {
  constructor(message, options = {}) {
    super(message, { ...options, status: 0, code: 'network_error' });
    this.name = 'DataNetworkError';
  }
}

/** The client-side timeout elapsed before a response arrived. */
export class DataTimeoutError extends SpanstackDataError {
  constructor(message, options = {}) {
    super(message, { ...options, status: 0, code: 'timeout' });
    this.name = 'DataTimeoutError';
    this.timeout = options.timeout ?? null;
  }
}

/** Build the right typed error from a parsed response body. */
export function dataErrorFromResponse(status, body) {
  const envelopeError =
    body && typeof body === 'object' && body.error && typeof body.error === 'object'
      ? body.error
      : null;
  const message =
    (envelopeError && typeof envelopeError.message === 'string' && envelopeError.message) ||
    (body && typeof body === 'object' && typeof body.error === 'string' && body.error) ||
    (body && typeof body === 'object' && typeof body.message === 'string' && body.message) ||
    `Data request failed with status ${status}`;
  if (status === 401 || status === 403) return new DataAuthError(message, { status, body });
  if (status === 404) return new DataNotFoundError(message, { body });
  if (status === 501) return new DataUnavailableError(message, { body });
  return new SpanstackDataError(message, { status, body, code: `http_${status}` });
}

const DEFAULT_ENDPOINTS = {
  info: '/api/data/info',
  workbooks: '/api/data/workbooks',
  import: '/api/data/import',
};

function joinUrl(baseUrl, path) {
  if (/^https?:\/\//i.test(path)) return path;
  if (!baseUrl) return path;
  return `${baseUrl.replace(/\/+$/, '')}${path.startsWith('/') ? path : `/${path}`}`;
}

function unwrap(status, body) {
  if (body && typeof body === 'object' && 'success' in body) {
    if (body.success) return body.data;
    throw dataErrorFromResponse(status === 200 ? 400 : status, body);
  }
  if (status >= 400) throw dataErrorFromResponse(status, body);
  return body;
}

/** Bytes/string -> base64 without Node Buffer (browser-safe). */
export function toBase64(content) {
  let bytes;
  if (typeof content === 'string') {
    bytes = new TextEncoder().encode(content);
  } else if (content instanceof Uint8Array) {
    bytes = content;
  } else if (content instanceof ArrayBuffer) {
    bytes = new Uint8Array(content);
  } else if (Array.isArray(content)) {
    bytes = Uint8Array.from(content);
  } else {
    throw new SpanstackDataError('content must be a string, Uint8Array, ArrayBuffer or number[]', {
      code: 'invalid_content',
    });
  }
  let binary = '';
  const chunk = 0x8000;
  for (let i = 0; i < bytes.length; i += chunk) {
    binary += String.fromCharCode(...bytes.subarray(i, i + chunk));
  }
  return btoa(binary);
}

function filenameFromDisposition(header) {
  if (!header) return null;
  const match = /filename="?([^";]+)"?/i.exec(header);
  return match ? match[1] : null;
}

/**
 * Create a Data API client.
 * @param {{baseUrl?: string, fetch?: typeof fetch,
 *   token?: string | (() => string | null | undefined | Promise<string | null | undefined>),
 *   tokenHeader?: string, headers?: Record<string,string>, timeout?: number,
 *   endpoints?: Partial<typeof DEFAULT_ENDPOINTS>}} [options]
 */
export function createDataClient(options = {}) {
  const baseUrl = options.baseUrl ?? '';
  const fetchImpl = options.fetch ?? globalThis.fetch;
  if (typeof fetchImpl !== 'function') {
    throw new SpanstackDataError('no fetch implementation available; pass { fetch }', {
      code: 'no_fetch',
    });
  }
  const tokenHeader = options.tokenHeader ?? 'X-Studio-Token';
  const timeout = options.timeout ?? 30000;
  const endpoints = { ...DEFAULT_ENDPOINTS, ...(options.endpoints ?? {}) };
  const extraHeaders = options.headers ?? {};

  async function resolveToken() {
    if (typeof options.token === 'function') return options.token();
    return options.token;
  }

  async function request(path, { method = 'GET', body, binary = false, headers } = {}) {
    const token = await resolveToken();
    const finalHeaders = { ...extraHeaders, ...(headers ?? {}) };
    if (token) {
      finalHeaders[tokenHeader] =
        tokenHeader.toLowerCase() === 'authorization' ? `Bearer ${token}` : token;
    }
    const init = { method, headers: finalHeaders };
    if (body !== undefined) {
      finalHeaders['Content-Type'] = 'application/json';
      init.body = JSON.stringify(body);
    }
    let controller = null;
    let timer = null;
    if (timeout > 0 && typeof AbortController !== 'undefined') {
      controller = new AbortController();
      init.signal = controller.signal;
      timer = setTimeout(() => controller.abort(), timeout);
    }
    let response;
    try {
      response = await fetchImpl(joinUrl(baseUrl, path), init);
    } catch (err) {
      if (controller?.signal.aborted) {
        throw new DataTimeoutError(`Data request timed out after ${timeout}ms`, {
          timeout,
          cause: err,
        });
      }
      throw new DataNetworkError(err?.message ?? 'network request failed', { cause: err });
    } finally {
      if (timer) clearTimeout(timer);
    }
    const status = response.status ?? (response.ok ? 200 : 500);
    if (binary && status < 400) {
      let content;
      if (typeof response.arrayBuffer === 'function') {
        content = new Uint8Array(await response.arrayBuffer());
      } else if (typeof response.text === 'function') {
        content = new TextEncoder().encode(await response.text());
      } else {
        content = new Uint8Array();
      }
      return {
        content,
        contentType: response.headers?.get?.('content-type') ?? null,
        filename: filenameFromDisposition(
          response.headers?.get?.('content-disposition'),
        ),
        status,
      };
    }
    let parsed = null;
    if (typeof response.text === 'function') {
      const text = await response.text();
      if (text) {
        try {
          parsed = JSON.parse(text);
        } catch {
          parsed = binary ? text : { error: text };
        }
      }
    } else if (typeof response.json === 'function') {
      parsed = await response.json().catch(() => null);
    }
    return unwrap(status, parsed);
  }

  const workbookPath = (id, suffix = '') =>
    `${endpoints.workbooks}/${encodeURIComponent(id)}${suffix}`;

  return {
    baseUrl,
    endpoints,

    info() {
      return request(endpoints.info);
    },

    listWorkbooks() {
      return request(endpoints.workbooks);
    },

    createWorkbook(name) {
      return request(endpoints.workbooks, { method: 'POST', body: { name } });
    },

    /**
     * Import csv/tsv/json/xlsx/ods. Pass { filename, content } where
     * content is string/Uint8Array/ArrayBuffer, or pre-encoded
     * { filename, contentBase64 }.
     */
    importWorkbook({ filename, content, contentBase64, content_base64 } = {}) {
      if (!filename) {
        return Promise.reject(
          new SpanstackDataError('importWorkbook needs a filename', { code: 'invalid_argument' }),
        );
      }
      const encoded = contentBase64 ?? content_base64 ?? toBase64(content ?? '');
      return request(endpoints.import, {
        method: 'POST',
        body: { filename, contentBase64: encoded },
      });
    },

    getWorkbook(id) {
      return request(workbookPath(id));
    },

    deleteWorkbook(id) {
      return request(workbookPath(id), { method: 'DELETE' });
    },

    /** Edit one cell; value may be a formula string starting with '='. */
    editCell(id, { sheet, ref, value } = {}) {
      return request(workbookPath(id, '/cell'), {
        method: 'POST',
        body: { sheet, ref, value },
      });
    },

    addSheet(id, name) {
      return request(workbookPath(id, '/sheets'), { method: 'POST', body: { name } });
    },

    deleteSheet(id, name) {
      return request(workbookPath(id, `/sheets/${encodeURIComponent(name)}`), {
        method: 'DELETE',
      });
    },

    /** Insert/delete rows or columns: { sheet, kind, action, index, count }. */
    structure(id, spec = {}) {
      return request(workbookPath(id, '/structure'), { method: 'POST', body: spec });
    },

    /** Sheet as a table, optionally sorted/filtered: { sheet, sort, filter, limit }. */
    table(id, spec = {}) {
      return request(workbookPath(id, '/table'), { method: 'POST', body: spec });
    },

    /** Analytics: { sheet, operation: describe|groupby|pivot|query, params }. */
    analytics(id, spec = {}) {
      return request(workbookPath(id, '/analytics'), { method: 'POST', body: spec });
    },

    /** Chart: { sheet, type, x, y, title, theme, format: svg|chartjs|echarts }. */
    chart(id, spec = {}) {
      const { sheet, ...chartSpec } = spec;
      return request(workbookPath(id, '/chart'), {
        method: 'POST',
        body: { sheet, spec: chartSpec },
      });
    },

    /** Report HTML preview: { sheet, title, sections, includeTable, ... }. */
    report(id, spec = {}) {
      return request(workbookPath(id, '/report'), { method: 'POST', body: spec });
    },

    /** Report download (html|pdf|xlsx|csv bundle) as bytes + filename. */
    reportDownload(id, spec = {}) {
      return request(workbookPath(id, '/report/download'), {
        method: 'POST',
        body: spec,
        binary: true,
      });
    },

    /** Workbook export download: format xlsx|csv|json|ods. */
    exportWorkbook(id, { format = 'xlsx', sheet } = {}) {
      const params = new URLSearchParams({ format });
      if (sheet) params.set('sheet', sheet);
      return request(`${workbookPath(id, '/export')}?${params}`, { binary: true });
    },
  };
}

export default createDataClient;
