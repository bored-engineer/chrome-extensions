"""Fetch and decode the Chrome Web Store `xY2Ddd` (item detail) batchexecute RPC.

Since April 2025 the store no longer serves the old `getitemdetail` API. The
current chromewebstore.google.com frontend instead uses Google's generic
`batchexecute` RPC, and the `xY2Ddd` call returns the full item detail
including the raw `manifest.json` text. It is anonymous and supports many
extension IDs per request, so no CRX download is needed.

Usage:
    decode.py fetch ID [ID...]             print the raw response for the IDs
    decode.py decode SUFFIX FILE [FILE...] decode raw responses into tarballs
    decode.py scrape [--bz2] SUFFIX < ids.txt
                                           fetch + decode every ID on stdin (CONCURRENCY=N env
                                           sets parallel requests); --bz2 writes .tar.bz2 directly

Both `decode` and `scrape` write `manifests-SUFFIX.tar` (manifest.json as
served) and `details-SUFFIX.tar` (every identified store field, as JSON).

Field positions below were reverse engineered from live responses and verified
against the rendered store pages; anything populated but not understood is kept
under `unidentified` (keyed by its path) so it is not silently lost.
"""

from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from io import BytesIO
from itertools import islice
from os import environ
from json import JSONDecoder, dumps, loads
from sys import argv, stderr, stdin
from tarfile import open as tar_open, TarFile, TarInfo
from time import sleep, time
from typing import Any, Dict, Iterable, Iterator, List, Optional, Tuple, Union
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

ENDPOINT = "https://chromewebstore.google.com/_/ChromeWebStoreConsumerFeUi/data/batchexecute"
RPC_ID = "xY2Ddd"
XSSI_PREFIX = ")]}'"

# A null payload carries a gRPC-style status code in envelope[5][0]
CODE_UNKNOWN = 5  # an ID the store never had
CODE_REMOVED = 7  # an item that was taken down
CODE_RATE_LIMITED = 8  # RESOURCE_EXHAUSTED: returned with HTTP 200, the ID must be retried later
USER_AGENT = "https://github.com/bored-engineer/chrome-extensions"

# Extensions requested per RPC (each response is ~50-100KB per extension)
BATCH_SIZE = 40
CONCURRENCY = int(environ.get("CONCURRENCY", "10"))
RETRIES = 5

# Data categories in the "Privacy" section (item[7]), as displayed by the store.
# 2 is presumably "Health information" but has not been observed.
DATA_TYPES = {
    1: "Personally identifiable information",
    2: "Health information",
    3: "Financial and payment information",
    4: "Authentication information",
    5: "Personal communications",
    6: "Location",
    7: "Web history",
    8: "User activity",
    9: "Website content",
}


def build_request(ids: List[str]) -> Request:
    """Build a batchexecute request fetching the details of every ID."""
    envelopes = [[RPC_ID, dumps([i], separators=(",", ":")), None, str(n)] for n, i in enumerate(ids)]
    body = "f.req=" + quote(dumps([envelopes], separators=(",", ":")), safe="")
    return Request(
        f"{ENDPOINT}?rpcids={RPC_ID}&hl=en",
        data=body.encode(),
        headers={
            "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8",
            "User-Agent": USER_AGENT,
        },
    )


def fetch(ids: List[str], retries: int = RETRIES) -> str:
    """POST the batch, retrying transient failures with exponential backoff."""
    for attempt in range(retries):
        try:
            with urlopen(build_request(ids), timeout=120) as resp:
                return resp.read().decode("utf-8")
        except HTTPError as e:
            if e.code not in (429, 500, 502, 503, 504) or attempt == retries - 1:
                raise
        except (URLError, TimeoutError, ConnectionError):
            if attempt == retries - 1:
                raise
        sleep(2**attempt * 2)
    raise AssertionError("unreachable")


def traverse(data: Any, *keys: Union[str, int]) -> Optional[Any]:
    """Safely traverse nested lists/dicts, returning None if any step is missing."""
    try:
        for key in keys:
            data = data[key]
        return data
    except (IndexError, KeyError, TypeError):
        return None


def parse_response(raw: str) -> Iterator[Tuple[str, Optional[List[Any]], Optional[int]]]:
    """Yield (tag, item, error_code) for each `wrb.fr` entry in a batchexecute response.

    `tag` is the per-request tag we sent (the index into `ids`); responses may
    come back in any order. `item` is the decoded payload (None if the
    extension was not found/removed, with `error_code` set, e.g. 5 = NOT_FOUND).
    """
    raw = raw.lstrip().removeprefix(XSSI_PREFIX).strip()
    # Without `rt=c` the body is a single JSON array; with it, length-prefixed
    # chunks follow. Handle both by decoding successive JSON values.
    decoder = JSONDecoder()
    pos, entries = 0, []
    while pos < len(raw):
        while pos < len(raw) and raw[pos].isspace():
            pos += 1
        if pos >= len(raw):
            break
        if raw[pos].isdigit():  # chunk length prefix, skip the line
            pos = raw.find("\n", pos) + 1 or len(raw)
            continue
        value, pos = decoder.raw_decode(raw, pos)
        entries.extend(value)
    for entry in entries:
        if not entry or entry[0] != "wrb.fr" or entry[1] != RPC_ID:
            continue
        payload, tag = entry[2], entry[-1]
        yield str(tag), (loads(payload) if payload else None), traverse(entry, 5, 0)


def manifest_of(item: List[Any]) -> Optional[str]:
    """The raw manifest.json text, only if present (and a valid JSON object)."""
    manifest = traverse(item, 0, 18)
    if not isinstance(manifest, str):
        return None
    with suppress(ValueError):
        if isinstance(loads(manifest), dict):
            return manifest
    return None


def timestamp(value: Any) -> Optional[int]:
    """[seconds, nanos] (nanos sometimes omitted) -> unix seconds."""
    seconds = traverse(value, 0)
    return seconds if isinstance(seconds, int) else None


def listing(item: List[Any]) -> Dict[str, Any]:
    """The summary fields shared by an item and its entries in the related list (item[22])."""
    return {
        "id": traverse(item, 0),
        "icon": traverse(item, 1),
        "name": traverse(item, 2),
        "rating": traverse(item, 3),
        "ratings": traverse(item, 4),
        "small_promo_image": traverse(item, 5),
        "summary": traverse(item, 6),
        "website": traverse(item, 7),
        "category": traverse(item, 11, 0),
        "category_id": traverse(item, 11, 2),
        # 1 is an extension, 2 is a theme, 3 and 4 are (legacy) Chrome apps
        "item_type": traverse(item, 12),
        "users": traverse(item, 14),
        "marquee_promo_image": traverse(item, 16),
        "created": timestamp(traverse(item, 17)),
        "featured": traverse(item, 9) is not None,
        # Both flags are always set together (inferred; see fleet-hound's notes)
        "established_publisher": traverse(item, 8) is not None and traverse(item, 15) is not None,
    }


def publisher_of(item: List[Any]) -> Dict[str, Any]:
    publisher = traverse(item, 10)
    if not publisher:
        return {}
    return {
        "id": traverse(publisher, 10),
        "email": traverse(publisher, 0),
        "address": traverse(publisher, 1),
        "trader": traverse(publisher, 3) is not None,
        "name": traverse(publisher, 5),
        "trader_name": traverse(publisher, 6),
        "organization": traverse(publisher, 7),
        # 9 digits, only populated for some organizations
        "duns": traverse(publisher, 8),
        "phone": traverse(publisher, 9),
    }


# Populated slots that are not (yet) understood: (path, description of evidence).
UNIDENTIFIED = [
    (0, 8), (0, 10), (0, 13), (0, 15), (0, 20),  # per-listing flags (0.8/0.15 feed established_publisher)
    (8,), (9,), (21,), (29,), (32,), (36,), (39,),
    (10, 4),
]


def details_of(item: List[Any]) -> Dict[str, Any]:
    """Every identified store field of an `xY2Ddd` item, as a JSON-able dict."""
    details = listing(traverse(item, 0) or [])
    details.update(
        {
            "description": traverse(item, 6),
            "version": traverse(item, 13),
            "updated": timestamp(traverse(item, 14)),
            "size": traverse(item, 15),
            "manifest_version": traverse(item, 37),
            "min_chrome_version": traverse(item, 27),
            # Languages as displayed, and as locale codes
            "languages": traverse(item, 16) or [],
            "locales": traverse(item, 38) or [],
            "screenshots": [x[1] for x in traverse(item, 5) or [] if traverse(x, 0) == 1],
            "support_url": traverse(item, 26),
            "privacy_policy_url": traverse(item, 33),
            "analytics_id": traverse(item, 25),
            "in_app_purchases": traverse(item, 34) is not None,
            "data_types": [DATA_TYPES.get(t, str(t)) for t in traverse(item, 7) or []],
            "publisher": publisher_of(item),
            "related": [traverse(x, 0) for x in traverse(item, 22) or []],
        }
    )
    unidentified = {}
    for path in UNIDENTIFIED:
        value = traverse(item, *path)
        if value is not None:
            unidentified[".".join(map(str, path))] = value
    if unidentified:
        details["unidentified"] = unidentified
    return details


def addfile(tar: TarFile, filename: str, contents: str):
    data = contents.encode("utf-8")
    info = TarInfo(filename)
    info.size = len(data)
    info.mtime = int(time())
    tar.addfile(info, BytesIO(data))


class Writer:
    """Writes decoded items into the manifests/details tarballs, tracking counts."""

    def __init__(self, suffix: str, bz2: bool = False):
        # Compressing while writing (the C codec releases the GIL) overlaps
        # with the fetching threads and avoids a separate bzip2 pass
        mode, ext = ("w:bz2", "tar.bz2") if bz2 else ("w", "tar")
        self.manifests = tar_open(f"manifests-{suffix}.{ext}", mode)
        self.details = tar_open(f"details-{suffix}.{ext}", mode)
        self.decoded = self.removed = self.unknown = self.errors = self.no_manifest = 0

    def write(self, item: List[Any]):
        filename = f"{traverse(item, 0, 0)}.json"
        manifest = manifest_of(item)
        if manifest is None:
            self.no_manifest += 1
        else:
            addfile(self.manifests, filename, manifest)
        addfile(self.details, filename, dumps(details_of(item), indent=2, ensure_ascii=False))
        self.decoded += 1

    def missing(self, code: Optional[int]):
        if code == CODE_REMOVED:
            self.removed += 1
        elif code == CODE_UNKNOWN:
            self.unknown += 1
        else:
            self.errors += 1

    def close(self):
        self.manifests.close()
        self.details.close()
        print(
            f"decoded={self.decoded} removed={self.removed} unknown={self.unknown} "
            f"errors={self.errors} no_manifest={self.no_manifest}",
            file=stderr,
        )


def decode(suffix: str, paths: Iterable[str]):
    writer = Writer(suffix)
    for path in paths:
        with open(path, "r") as file:
            for _, item, code in parse_response(file.read()):
                if item is None:
                    writer.missing(code)
                else:
                    writer.write(item)
    writer.close()


def chunks(iterable: Iterable[Any], size: int) -> Iterator[List[Any]]:
    iterator = iter(iterable)
    while batch := list(islice(iterator, size)):
        yield batch


def resolve(ids: List[str]) -> Tuple[List[List[Any]], List[Optional[int]], List[str]]:
    """Fetch a batch to completion: (items, status codes of items without a payload, unresolved IDs).

    Rate limiting is reported per ID inside a successful (HTTP 200) response,
    and an ID can be silently absent from it, so anything that is not a
    definitive answer (an item, removed or unknown) is retried with backoff.
    """
    items: List[List[Any]] = []
    codes: List[Optional[int]] = []
    pending = ids
    for attempt in range(RETRIES):
        if attempt:
            sleep(2**attempt * 2)
        try:
            responses = {tag: (item, code) for tag, item, code in parse_response(fetch(pending, retries=1))}
        except Exception as e:  # HTTP/network failure: retry the whole batch
            print(f"batch of {len(pending)} ({pending[0]}...) failed: {e}", file=stderr)
            continue
        retry: List[str] = []
        for n, eid in enumerate(pending):
            item, code = responses.get(str(n), (None, None))
            if item is not None:
                if traverse(item, 0, 0) == eid:
                    items.append(item)
                else:  # a mismatched payload is never trusted
                    retry.append(eid)
            elif code in (CODE_UNKNOWN, CODE_REMOVED):
                codes.append(code)
            else:
                retry.append(eid)
        pending = retry
        if not pending:
            break
    return items, codes, pending


def scrape(suffix: str, ids: Iterable[str], bz2: bool = False):
    """Fetch every ID (batched, concurrently) and decode straight into tarballs."""
    writer = Writer(suffix, bz2)
    total = unresolved = 0
    with ThreadPoolExecutor(CONCURRENCY) as pool:
        # Keep a bounded window of in-flight batches so responses (several MB
        # each) never pile up in memory faster than they are decoded
        for window in chunks(chunks(ids, BATCH_SIZE), CONCURRENCY * 2):
            for batch, (items, codes, failed) in zip(window, pool.map(resolve, window)):
                total += len(batch)
                unresolved += len(failed)
                for item in items:
                    writer.write(item)
                for code in codes:
                    writer.missing(code)
                if failed:
                    writer.errors += len(failed)
    writer.close()
    if unresolved:
        print(f"unresolved={unresolved}/{total}", file=stderr)
        # Better to fail the run than to publish a silently incomplete dataset
        if unresolved * 20 > total:
            raise SystemExit(1)


if __name__ == "__main__":
    if len(argv) >= 3 and argv[1] == "fetch":
        print(fetch(argv[2:]))
    elif len(argv) >= 4 and argv[1] == "decode":
        decode(argv[2], argv[3:])
    elif len(argv) in (3, 4) and argv[1] == "scrape":
        # decode.py scrape [--bz2] SUFFIX
        flags = [a for a in argv[2:] if a.startswith("--")]
        names = [a for a in argv[2:] if not a.startswith("--")]
        scrape(names[0], (line.strip() for line in stdin if line.strip()), bz2="--bz2" in flags)
    else:
        raise SystemExit(__doc__)
