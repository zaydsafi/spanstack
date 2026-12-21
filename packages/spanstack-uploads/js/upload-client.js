// spanstack-uploads JS client: plain ESM, fetch only, no dependencies.
//
// Talks to any HTTP layer that exposes the UploadManager protocol as:
//
//   POST   {baseUrl}/uploads/init                 JSON {filename, size,
//                                                  chunk_size, sha256?,
//                                                  content_type?}
//                                               -> {upload_id, chunk_size,
//                                                   total_chunks, ...}
//   GET    {baseUrl}/uploads/{id}/status        -> {missing: [indexes],
//                                                   received, progress_percent}
//   PUT    {baseUrl}/uploads/{id}/chunks/{i}    raw bytes, header
//                                               X-Chunk-SHA256: <hex>
//   POST   {baseUrl}/uploads/{id}/complete      -> {filename, size, sha256,
//                                                   path|key}
//   DELETE {baseUrl}/uploads/{id}               -> abort
//
// Resume: keep the upload_id (e.g. in localStorage) and pass it back as
// `uploadId`; the client asks the server which chunks are missing and
// sends only those. Chunk SHA-256 uses crypto.subtle when available
// (secure contexts); without it chunks are sent unchecksummed and the
// server still verifies size and the optional total checksum.
//
// Usage:
//   import { uploadFile } from "./upload-client.js";
//   const done = await uploadFile(file, {
//     baseUrl: "/api",
//     chunkSize: 1024 * 1024,
//     onProgress: ({ progressPercent, uploadId }) => { ... },
//   });

const DEFAULT_CHUNK_SIZE = 1024 * 1024;

function toHex(buffer) {
  return [...new Uint8Array(buffer)]
    .map((byte) => byte.toString(16).padStart(2, "0"))
    .join("");
}

async function sha256Hex(blob) {
  if (!globalThis.crypto?.subtle) return null;
  const digest = await crypto.subtle.digest("SHA-256", await blob.arrayBuffer());
  return toHex(digest);
}

function sleep(ms, signal) {
  return new Promise((resolve, reject) => {
    const timer = setTimeout(resolve, ms);
    signal?.addEventListener(
      "abort",
      () => {
        clearTimeout(timer);
        reject(signal.reason ?? new DOMException("Aborted", "AbortError"));
      },
      { once: true },
    );
  });
}

async function requestJson(url, options, fetchImpl) {
  const response = await fetchImpl(url, options);
  if (!response.ok) {
    const text = await response.text().catch(() => "");
    throw new Error(`upload request failed: ${response.status} ${url} ${text}`.trim());
  }
  return response.status === 204 ? null : response.json();
}

export class ResumableUploader {
  constructor({
    baseUrl = "",
    chunkSize = DEFAULT_CHUNK_SIZE,
    maxRetries = 3,
    retryDelayMs = 500,
    headers = {},
    fetchImpl = (...args) => fetch(...args),
  } = {}) {
    this.baseUrl = baseUrl.replace(/\/$/, "");
    this.chunkSize = chunkSize;
    this.maxRetries = maxRetries;
    this.retryDelayMs = retryDelayMs;
    this.headers = headers;
    this.fetchImpl = fetchImpl;
  }

  async init(file, { sha256 = null, signal } = {}) {
    return requestJson(
      `${this.baseUrl}/uploads/init`,
      {
        method: "POST",
        signal,
        headers: { "Content-Type": "application/json", ...this.headers },
        body: JSON.stringify({
          filename: file.name,
          size: file.size,
          chunk_size: this.chunkSize,
          sha256,
          content_type: file.type || null,
        }),
      },
      this.fetchImpl,
    );
  }

  async status(uploadId, { signal } = {}) {
    return requestJson(
      `${this.baseUrl}/uploads/${encodeURIComponent(uploadId)}/status`,
      { signal, headers: { ...this.headers } },
      this.fetchImpl,
    );
  }

  async putChunk(uploadId, index, blob, { signal } = {}) {
    const digest = await sha256Hex(blob);
    let lastError;
    for (let attempt = 0; attempt <= this.maxRetries; attempt += 1) {
      try {
        return await requestJson(
          `${this.baseUrl}/uploads/${encodeURIComponent(uploadId)}/chunks/${index}`,
          {
            method: "PUT",
            signal,
            headers: {
              "Content-Type": "application/octet-stream",
              ...(digest ? { "X-Chunk-SHA256": digest } : {}),
              ...this.headers,
            },
            body: blob,
          },
          this.fetchImpl,
        );
      } catch (error) {
        if (signal?.aborted) throw error;
        lastError = error;
        if (attempt < this.maxRetries) {
          await sleep(this.retryDelayMs * 2 ** attempt, signal);
        }
      }
    }
    throw lastError;
  }

  async complete(uploadId, { signal } = {}) {
    return requestJson(
      `${this.baseUrl}/uploads/${encodeURIComponent(uploadId)}/complete`,
      { method: "POST", signal, headers: { ...this.headers } },
      this.fetchImpl,
    );
  }

  async abort(uploadId, { signal } = {}) {
    const response = await this.fetchImpl(
      `${this.baseUrl}/uploads/${encodeURIComponent(uploadId)}`,
      { method: "DELETE", signal, headers: { ...this.headers } },
    );
    return response.ok;
  }

  /**
   * Upload `file` (a File/Blob with .name/.size/.slice). Pass a previous
   * `uploadId` to resume: only chunks the server reports missing are sent.
   * `onProgress({uploadId, sentChunks, totalChunks, progressPercent})` is
   * called after init/status and after each chunk. Resolves with the
   * server's complete() response.
   */
  async upload(file, { uploadId = null, sha256 = null, onProgress, signal } = {}) {
    let session;
    let missing;
    if (uploadId) {
      session = { upload_id: uploadId, chunk_size: this.chunkSize };
      const status = await this.status(uploadId, { signal });
      session.chunk_size = status.chunk_size ?? this.chunkSize;
      session.total_chunks = status.total_chunks;
      missing = status.missing;
    } else {
      session = await this.init(file, { sha256, signal });
      uploadId = session.upload_id;
      missing = Array.from({ length: session.total_chunks }, (_, i) => i);
    }
    const chunkSize = session.chunk_size ?? this.chunkSize;
    const totalChunks = session.total_chunks ?? Math.ceil(file.size / chunkSize);
    let sent = totalChunks - missing.length;
    const report = () =>
      onProgress?.({
        uploadId,
        sentChunks: sent,
        totalChunks,
        progressPercent: totalChunks ? (100 * sent) / totalChunks : 100,
      });
    report();
    for (const index of missing) {
      const start = index * chunkSize;
      const blob = file.slice(start, Math.min(start + chunkSize, file.size));
      await this.putChunk(uploadId, index, blob, { signal });
      sent += 1;
      report();
    }
    return this.complete(uploadId, { signal });
  }
}

export async function uploadFile(file, options = {}) {
  const { uploadId, sha256, onProgress, signal, ...clientOptions } = options;
  const uploader = new ResumableUploader(clientOptions);
  return uploader.upload(file, { uploadId, sha256, onProgress, signal });
}

export default ResumableUploader;
