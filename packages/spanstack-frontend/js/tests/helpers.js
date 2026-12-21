// Shared test helpers: mock fetch responses in the Spanstack envelope shape.
export function jsonResponse(status, body, headers = {}) {
  const map = new Map(Object.entries(headers).map(([k, v]) => [k.toLowerCase(), v]));
  return {
    status,
    ok: status >= 200 && status < 300,
    headers: {
      get: (name) => map.get(name.toLowerCase()) ?? null,
      forEach: (fn) => map.forEach((value, key) => fn(value, key)),
    },
    text: async () => (body === undefined ? '' : JSON.stringify(body)),
  };
}

export const ok = (data, status = 200) => jsonResponse(status, { success: true, data });
export const err = (status, message, extra = {}) =>
  jsonResponse(status, { success: false, error: { status, message }, ...extra });

/** fetch mock recording calls; handler(url, init, callIndex) -> response */
export function mockFetch(handler) {
  const calls = [];
  const fetch = async (url, init = {}) => {
    calls.push({ url, init });
    return handler(url, init, calls.length - 1);
  };
  fetch.calls = calls;
  return fetch;
}

export const noSleep = async () => {};
