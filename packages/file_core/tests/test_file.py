import pytest
from file_core import Files
from storage_core import LocalObjects, NotFound, StorageError


async def test_files(tmp_path):
    store = LocalObjects(tmp_path)
    files = Files(store, tenant="north", max_bytes=4, allowed=frozenset({"text/plain"}))
    file = await files.upload("test.txt", "text/plain", b"hi\n")
    assert await files.download(file.id) == (file, b"hi\n")
    with pytest.raises(NotFound):
        await Files(store, tenant="south").download(file.id)
    key = f"files/north/{file.id}"
    await store.put(key, (await store.get(key)) + b"x")
    with pytest.raises(StorageError):
        await files.download(file.id)
    await store.put(key, b"invalid")
    with pytest.raises(StorageError):
        await files.download(file.id)
    await files.delete(file.id)
    with pytest.raises(NotFound):
        await files.download(file.id)
    with pytest.raises(ValueError):
        Files(store, tenant="/")
    with pytest.raises(ValueError):
        await files.download("../x")
    for args in (
        ("../x", "text/plain", b""),
        ("x", "image/png", b"x"),
        ("x", "text/plain", b"12345"),
    ):
        with pytest.raises(ValueError):
            await files.upload(*args)
