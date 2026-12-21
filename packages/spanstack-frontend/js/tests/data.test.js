// @spanstack/data tests: mock fetch only. No network.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
  DataAuthError,
  DataNetworkError,
  DataNotFoundError,
  DataUnavailableError,
  SpanstackDataError,
  createDataClient,
  dataErrorFromResponse,
  toBase64,
} from '../data/src/index.js';
import { jsonResponse, mockFetch } from './helpers.js';

const workbook = { id: 'sales', name: 'sales', sheets: [{ name: 'sales' }] };

test('importWorkbook base64-encodes content and sends the studio token', async () => {
  const fetch = mockFetch(() => jsonResponse(201, { workbook }));
  const data = createDataClient({ baseUrl: 'http://studio.test/', fetch, token: 'tok-1' });
  const result = await data.importWorkbook({
    filename: 'sales.csv',
    content: 'region,revenue\nNorth,100\n',
  });
  assert.equal(result.workbook.id, 'sales');
  assert.equal(fetch.calls[0].url, 'http://studio.test/api/data/import');
  assert.equal(fetch.calls[0].init.method, 'POST');
  assert.equal(fetch.calls[0].init.headers['X-Studio-Token'], 'tok-1');
  const body = JSON.parse(fetch.calls[0].init.body);
  assert.equal(body.filename, 'sales.csv');
  assert.equal(Buffer.from(body.contentBase64, 'base64').toString(), 'region,revenue\nNorth,100\n');
});

test('getWorkbook/editCell/analytics/chart hit the workbook routes', async () => {
  const fetch = mockFetch((url) => {
    if (url.endsWith('/analytics')) {
      return jsonResponse(200, { operation: 'describe', table: { columns: ['a'], rows: [] } });
    }
    if (url.endsWith('/chart')) return jsonResponse(200, { format: 'svg', svg: '<svg/>' });
    return jsonResponse(200, { workbook });
  });
  const data = createDataClient({ fetch, token: async () => 'tok-2' });
  await data.getWorkbook('sales');
  await data.editCell('sales', { sheet: 'sales', ref: 'C5', value: '=SUM(C2:C4)' });
  const analytics = await data.analytics('sales', {
    operation: 'groupby',
    params: { keys: ['region'], aggs: { revenue: 'sum' } },
  });
  const chart = await data.chart('sales', { type: 'bar', x: 'region', y: 'revenue' });
  assert.equal(analytics.operation, 'describe');
  assert.equal(chart.svg, '<svg/>');
  assert.deepEqual(
    fetch.calls.map((call) => call.url),
    [
      '/api/data/workbooks/sales',
      '/api/data/workbooks/sales/cell',
      '/api/data/workbooks/sales/analytics',
      '/api/data/workbooks/sales/chart',
    ],
  );
  assert.deepEqual(JSON.parse(fetch.calls[1].init.body), {
    sheet: 'sales',
    ref: 'C5',
    value: '=SUM(C2:C4)',
  });
  assert.deepEqual(JSON.parse(fetch.calls[3].init.body), {
    spec: { type: 'bar', x: 'region', y: 'revenue' },
  });
  assert.equal(fetch.calls[0].init.headers['X-Studio-Token'], 'tok-2');
});

test('reportDownload/exportWorkbook return bytes and filename', async () => {
  const pdf = new TextEncoder().encode('%PDF-fake');
  const fetch = mockFetch(() => ({
    status: 200,
    ok: true,
    headers: {
      get: (name) =>
        ({
          'content-type': 'application/pdf',
          'content-disposition': 'attachment; filename="sales.pdf"',
        })[name.toLowerCase()] ?? null,
    },
    arrayBuffer: async () => pdf.buffer,
    text: async () => '',
  }));
  const data = createDataClient({ baseUrl: 'http://x.test', fetch });
  const download = await data.reportDownload('sales', { title: 'Sales', format: 'pdf' });
  assert.equal(download.filename, 'sales.pdf');
  assert.equal(download.contentType, 'application/pdf');
  assert.equal(new TextDecoder().decode(download.content), '%PDF-fake');
  await data.exportWorkbook('sales', { format: 'csv', sheet: 'sales' });
  assert.equal(
    fetch.calls[1].url,
    'http://x.test/api/data/workbooks/sales/export?format=csv&sheet=sales',
  );
});

test('typed errors: auth, not found, unavailable, plain error body', async () => {
  const cases = [
    [401, DataAuthError],
    [404, DataNotFoundError],
    [501, DataUnavailableError],
    [400, SpanstackDataError],
  ];
  for (const [status, ErrorClass] of cases) {
    const fetch = mockFetch(() => jsonResponse(status, { error: `e${status}` }));
    const data = createDataClient({ fetch });
    await assert.rejects(
      () => data.getWorkbook('sales'),
      (err) => err instanceof ErrorClass && err.status === status && err.message === `e${status}`,
    );
  }
  assert.ok(dataErrorFromResponse(500, null) instanceof SpanstackDataError);
});

test('network failure and envelope unwrap', async () => {
  const failing = createDataClient({
    fetch: async () => {
      throw new Error('connection refused');
    },
  });
  await assert.rejects(() => failing.listWorkbooks(), DataNetworkError);

  const fetch = mockFetch(() =>
    jsonResponse(200, { success: true, data: { workbooks: [workbook] } }),
  );
  const data = createDataClient({ fetch });
  const listing = await data.listWorkbooks();
  assert.equal(listing.workbooks[0].id, 'sales');
});

test('toBase64 handles strings and bytes; import validates filename', async () => {
  assert.equal(Buffer.from(toBase64('héllo'), 'base64').toString(), 'héllo');
  assert.equal(toBase64(new Uint8Array([1, 2, 3])), 'AQID');
  const data = createDataClient({ fetch: mockFetch(() => jsonResponse(200, {})) });
  await assert.rejects(() => data.importWorkbook({ content: 'x' }), SpanstackDataError);
});
