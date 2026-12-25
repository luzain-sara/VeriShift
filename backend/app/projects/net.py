"""Reading a remote response body with a size limit, a deadline and a completeness check.

`response.read(n)` is not enough: it returns a cut-off body without an error when the connection
closes early, and it keeps blocking while a server trickles bytes."""
import http.client
import time


def read_limited(response, limit: int, deadline: float) -> bytes:
    """The whole body, or its first bytes when it is longer than `limit` (the result is then longer
    than `limit`). Raises TimeoutError after `deadline` (time.monotonic) and
    http.client.IncompleteRead when the body ends before its declared length."""
    read = getattr(response, "read1", response.read)  # read1 returns after one network read
    chunks, size = [], 0
    while size <= limit:
        if time.monotonic() > deadline:
            raise TimeoutError("deadline passed while reading a response")
        chunk = read(65536)
        if not chunk:
            missing = getattr(response, "length", None)
            if missing:
                raise http.client.IncompleteRead(b"", missing)
            break
        chunks.append(chunk)
        size += len(chunk)
    return b"".join(chunks)
