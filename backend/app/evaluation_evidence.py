"""What two captured results can and cannot show, for the evaluation harnesses.

Text is compared only where it preserves the captured bytes. A channel that was not valid UTF-8 is
compared by the raw-byte digest the executor recorded (`ExecResult.undecoded_sha256`, when present).
Nothing is concluded from text that may have lost bytes, or from a file neither side wrote."""
from pathlib import PurePosixPath

REPLACED = "\ufffd"  # what lossy decoding leaves behind


def _lossy(result, channel: str, text: str):
    """(digest, unknown): the raw digest of a channel, or whether its bytes are unrecoverable."""
    recorded = getattr(result, "undecoded_sha256", None)
    digest = (recorded or {}).get(channel)
    return digest, recorded is None and REPLACED in text


def compare_channel(expected, actual, channel: str, left: str, right: str, normalize=None) -> str:
    """'same', 'different' or 'unavailable'. Digests cover raw bytes, so are never normalized."""
    (first, unknown_left), (second, unknown_right) = _lossy(expected, channel, left), _lossy(actual, channel, right)
    if unknown_left or unknown_right:
        return "unavailable"
    if first or second:
        return "same" if first == second else "different"
    if normalize:
        left, right = normalize(left), normalize(right)
    return "same" if left == right else "different"


def compare_files(expected, actual, declared=(), normalize=None) -> dict[str, str]:
    """File name -> 'same', 'different' or 'unavailable', for every written or declared file. An
    empty file is a file; one that neither side wrote is no evidence of anything."""
    left, right = expected.output_files, actual.output_files
    found = {}
    for name in sorted(left.keys() | right.keys() | {PurePosixPath(n).name for n in declared}):
        if name in left and name in right:
            found[name] = compare_channel(expected, actual, f"file:{name}", left[name], right[name], normalize)
        else:
            found[name] = "different" if name in left or name in right else "unavailable"
    return found


def overall(verdicts) -> str:
    """A proven difference stands; otherwise anything unknown leaves the whole comparison unknown."""
    verdicts = list(verdicts)
    return next((v for v in ("different", "unavailable") if v in verdicts), "same")


def compare_outputs(expected, actual, declared=(), normalize=None) -> str:
    """stdout, stderr and output files. `normalize` applies to stdout and files, not to stderr."""
    return overall([compare_channel(expected, actual, "stdout", expected.stdout, actual.stdout, normalize),
                    compare_channel(expected, actual, "stderr", expected.stderr, actual.stderr),
                    *compare_files(expected, actual, declared, normalize).values()])
