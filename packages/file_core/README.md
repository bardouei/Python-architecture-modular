# FileCore

Manage opaque private file IDs and metadata on top of a local or S3-compatible object store.

```python
import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
from file_core import Files
from storage_core import LocalObjects


async def main():
    with TemporaryDirectory() as folder:
        files = Files(LocalObjects(Path(folder)), tenant="demo")
        info = await files.upload("guide.txt", "text/plain", b"sample")
        assert (await files.download(info.id))[1] == b"sample"
        await files.delete(info.id)


asyncio.run(main())
```

Inject `S3Objects(client, bucket, prefix=...)` with a configured boto3 S3 or MinIO client for remote objects. Reserve 4096 bytes above the file limit for the private metadata envelope. The media allowlist checks the declared type. Inspect untrusted content separately. The digest checks accidental corruption. Authenticate the caller and derive the tenant before selecting the store.
