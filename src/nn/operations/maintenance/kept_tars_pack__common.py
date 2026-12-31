"""Pack old tar files of agent_temp_files_kept together, without losing anything, so that 90 days of them need less space.

Each tar file is compressed alone, although it mostly holds what others of its folder hold too. A pack is a tar file with the uncompressed tar files
in it, compressed as a whole by zstd, which finds what they have in common: of 36 sessions, 32% of the size was left. A tar file is deleted only
once the finished pack was read back and gave the same bytes. file_restore__runbook, section 5, says how to get a file out of a pack.
"""

from __future__ import annotations

import gzip
import hashlib
import sys
import tarfile
import zlib
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import IO

from compression.zstd import CompressionParameter

from nn.operations.maintenance.files_keep__common import KEPT_TAR_NAME

PACK_AFTER = timedelta(days=7)
_TAR_ENDING, _PACK_ENDING = ".tar.gz", ".tar.zst"
_BLOCK = 1 << 20
# The largest window that the zstd command unpacks without an option. It reaches back over 128 MB of earlier tar files.
_ZSTD_OPTIONS = {CompressionParameter.compression_level: 9, CompressionParameter.window_log: 27, CompressionParameter.enable_long_distance_matching: 1}


def read_tar_time(tar: Path) -> datetime:
    return datetime.strptime(tar.name, KEPT_TAR_NAME).replace(tzinfo=UTC)


def read_pack_end(pack: Path) -> datetime:
    """The time of the newest tar file in a pack, which is named FIRST_to_LAST.tar.zst."""
    return read_tar_time(Path(pack.name.removesuffix(_PACK_ENDING).split("_to_")[1] + _TAR_ENDING))


def find_tars_to_pack(kept: Path, now: datetime) -> list[list[Path]]:
    """The groups that are due, each for one pack: all tar files of a session whose last moment is 7 days ago, and those of any other folder by
    calendar week, 7 days after the week's end."""
    groups: list[list[Path]] = []
    for folder in sorted(kept.glob("*/")):
        tars = sorted(folder.glob("*" + _TAR_ENDING))
        moments = folder / "moments.jsonl"
        if moments.exists():
            if tars and now - datetime.fromtimestamp(moments.stat().st_mtime, UTC) > PACK_AFTER:
                groups.append(tars)
            continue
        weeks: dict[datetime, list[Path]] = {}
        for tar in tars:
            day = read_tar_time(tar).replace(hour=0, minute=0, second=0)
            weeks.setdefault(day + timedelta(days=7 - day.weekday()), []).append(tar)
        groups += [week for week_end, week in sorted(weeks.items()) if now - week_end > PACK_AFTER]
    return groups


def _hash_content(file: IO[bytes]) -> tuple[str, int]:
    content_hash, size = hashlib.sha256(), 0
    while block := file.read(_BLOCK):
        content_hash.update(block)
        size += len(block)
    return content_hash.hexdigest(), size


def pack_tars(tars: list[Path]) -> Path:
    """Replace the tar files of one folder with one pack."""
    first, last = (tars[at].name.removesuffix(_TAR_ENDING) for at in (0, -1))
    pack = tars[0].with_name(f"{first}_to_{last}{_PACK_ENDING}")
    unfinished = pack.with_name("unfinished_pack")
    contents: dict[str, tuple[str, int]] = {}
    try:
        unfinished.touch(mode=0o600)
        with tarfile.open(unfinished, "w:zst", options=_ZSTD_OPTIONS) as packed:
            for tar in tars:
                entry = tarfile.TarInfo(tar.name.removesuffix(".gz"))
                try:
                    with gzip.open(tar) as content:
                        contents[entry.name] = _hash_content(content)
                except (OSError, EOFError, zlib.error) as error:
                    raise OSError(f"{tar} can't be unpacked ({type(error).__name__}: {error})") from error
                entry.size, entry.mtime, entry.mode = contents[entry.name][1], int(tar.stat().st_mtime), 0o600
                with gzip.open(tar) as content:
                    packed.addfile(entry, content)
        with tarfile.open(unfinished, "r:zst") as packed:
            found = {entry.name: _hash_content(packed.extractfile(entry)) for entry in packed}
        if found != contents:
            raise OSError(f"the pack of {first} to {last} in {pack.parent} doesn't give back the same bytes, so the tar files stay")
        unfinished.rename(pack)
    finally:
        unfinished.unlink(missing_ok=True)
    for tar in tars:
        tar.unlink()
    return pack


def pack_old_tars(kept: Path, now: datetime, is_time_left: Callable[[], bool]) -> tuple[list[str], list[str]]:
    """Pack the groups that are due while there is time; a later run goes on. Returns the packs, and why a group couldn't be packed."""
    packs: list[str] = []
    problems: list[str] = []
    for tars in find_tars_to_pack(kept, now):
        if not is_time_left():
            break
        try:
            packs.append(str(pack_tars(tars)))
        except (OSError, EOFError, tarfile.TarError) as error:
            problems.append(f"couldn't pack the {len(tars)} tar files from {tars[0]} on, so they stay as they are: {type(error).__name__}: {error}")
    return packs, problems


if __name__ == "__main__":
    print("kept_tars_pack__common: import it; agent_temp_files_delete packs the old tar files.", file=sys.stderr)
    sys.exit(2)
