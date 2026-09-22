"""Private file storage for ticket attachments.

- `base`: the `FileStorage` protocol that services depend on.
- `attachment_policy`: allowlist, size limit, file name sanitizing, and storage keys.
- `s3`: the S3-compatible implementation (AWS S3, Backblaze B2, MinIO).
- `memory`: an in-memory fake for tests.
- `factory`: builds the configured storage from settings.
"""
