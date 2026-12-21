// Type declarations for @spanstack/data.

export interface WorkbookMeta {
  id: string;
  name: string;
  source?: string;
  created?: string;
  updated?: string;
  [key: string]: unknown;
}

export interface CellDetail {
  value: unknown;
  formula: string | null;
  style: Record<string, unknown> | null;
  numberFormat?: string;
}

export interface SheetDetail {
  name: string;
  maxRow: number;
  maxColumn: number;
  truncated: boolean;
  cells: Record<string, CellDetail>;
  values: unknown[][];
  validationErrors: Array<{ ref: string | null; message: string }>;
  conditionalFormats: Array<Record<string, unknown> & { matches?: string[] }>;
}

export interface WorkbookDetail extends WorkbookMeta {
  sheets: SheetDetail[];
}

export interface TableData {
  columns: string[];
  rows: Array<Record<string, unknown>>;
}

export interface DownloadResult {
  content: Uint8Array;
  contentType: string | null;
  filename: string | null;
  status: number;
}

export interface DataEndpoints {
  info: string;
  workbooks: string;
  import: string;
}

export interface DataClientOptions {
  baseUrl?: string;
  fetch?: typeof fetch;
  /** Studio launch token (or app auth token): string or (async) getter. */
  token?: string | (() => string | null | undefined | Promise<string | null | undefined>);
  /** Header for the token; default 'X-Studio-Token'. 'Authorization' sends Bearer. */
  tokenHeader?: string;
  headers?: Record<string, string>;
  /** Milliseconds; default 30000, 0 disables. Applies until response headers. */
  timeout?: number;
  endpoints?: Partial<DataEndpoints>;
}

export interface ImportSpec {
  filename: string;
  content?: string | Uint8Array | ArrayBuffer | number[];
  contentBase64?: string;
  content_base64?: string;
}

export interface ChartSpecInput {
  sheet?: string;
  type?: string;
  x?: string;
  y?: string;
  title?: string;
  theme?: string;
  format?: 'svg' | 'chartjs' | 'echarts';
  [key: string]: unknown;
}

export interface ReportSpec {
  sheet?: string;
  title?: string;
  text?: string;
  sections?: Array<Record<string, unknown>>;
  includeTable?: boolean;
  includeChart?: boolean;
  includeKpis?: boolean;
  chart?: Record<string, unknown>;
  format?: 'html' | 'pdf' | 'xlsx' | 'csv';
  [key: string]: unknown;
}

export interface SpanstackDataClient {
  baseUrl: string;
  endpoints: DataEndpoints;
  info(): Promise<Record<string, unknown>>;
  listWorkbooks(): Promise<{ workbooks: WorkbookMeta[] }>;
  createWorkbook(name: string): Promise<{ workbook: WorkbookDetail }>;
  importWorkbook(spec: ImportSpec): Promise<{ workbook: WorkbookDetail }>;
  getWorkbook(id: string): Promise<{ workbook: WorkbookDetail }>;
  deleteWorkbook(id: string): Promise<{ ok: boolean; id: string }>;
  editCell(
    id: string,
    spec: { sheet?: string; ref: string; value: unknown },
  ): Promise<{ workbook: WorkbookDetail }>;
  addSheet(id: string, name: string): Promise<{ workbook: WorkbookDetail }>;
  deleteSheet(id: string, name: string): Promise<{ workbook: WorkbookDetail }>;
  structure(
    id: string,
    spec: {
      sheet?: string;
      kind: 'row' | 'column';
      action: 'insert' | 'delete';
      index: number;
      count?: number;
    },
  ): Promise<{ workbook: WorkbookDetail }>;
  table(
    id: string,
    spec?: {
      sheet?: string;
      sort?: { column: string; descending?: boolean };
      filter?: { column: string; op?: string; value?: unknown };
      limit?: number;
    },
  ): Promise<{ table: TableData }>;
  analytics(
    id: string,
    spec: {
      sheet?: string;
      operation: 'describe' | 'groupby' | 'pivot' | 'query' | string;
      params?: Record<string, unknown>;
    },
  ): Promise<{ operation: string; table: TableData }>;
  chart(
    id: string,
    spec?: ChartSpecInput,
  ): Promise<{ format: string; svg?: string; config?: Record<string, unknown> }>;
  report(id: string, spec?: ReportSpec): Promise<{ title: string; html: string }>;
  reportDownload(id: string, spec?: ReportSpec): Promise<DownloadResult>;
  exportWorkbook(
    id: string,
    spec?: { format?: 'xlsx' | 'csv' | 'json' | 'ods'; sheet?: string },
  ): Promise<DownloadResult>;
}

export declare class SpanstackDataError extends Error {
  status: number;
  code: string;
  body: unknown;
  constructor(
    message: string,
    options?: { status?: number; code?: string; body?: unknown; cause?: unknown },
  );
}

export declare class DataAuthError extends SpanstackDataError {}
export declare class DataNotFoundError extends SpanstackDataError {}
export declare class DataUnavailableError extends SpanstackDataError {}
export declare class DataNetworkError extends SpanstackDataError {}

export declare class DataTimeoutError extends SpanstackDataError {
  timeout: number | null;
}

export declare function dataErrorFromResponse(status: number, body: unknown): SpanstackDataError;
export declare function toBase64(
  content: string | Uint8Array | ArrayBuffer | number[],
): string;
export declare function createDataClient(options?: DataClientOptions): SpanstackDataClient;
export default createDataClient;
