# File storage (`spanstack-storage`) — local TESTED, S3 TESTED-MOCK

Storage protocol, local disk (traversal/symlink defence, HMAC signed temporary URLs), memory storage, S3-compatible adapter (SigV4 signing, presigned URLs, list pagination, mock transport), upload validation (extension/type/size/magic bytes). Limits: no multipart/streaming/bucket management; validation is not malware scanning.
