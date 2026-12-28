"""Write a file only inside one folder, also when a path or a symlink would lead out of it."""

from __future__ import annotations

import errno
import os
import sys
import uuid
from pathlib import Path

from nn_gdocs.nn_gdocs_errors import ExportTargetExistsError


def _supports_safe_dir_fd() -> bool:
    # Note: CPython omits `os.replace` from `os.supports_dir_fd` on macOS even though
    # `os.replace(..., src_dir_fd=..., dst_dir_fd=...)` works via POSIX `renameat`.
    return (
        os.name == "posix"
        and os.open in os.supports_dir_fd
        and os.link in os.supports_dir_fd
        and os.unlink in os.supports_dir_fd
        and os.mkdir in os.supports_dir_fd
    )


def _validate_contained_relative_parts(output_path: str | Path, allowed_dir: str | Path) -> tuple[Path, tuple[str, ...]]:
    if not _supports_safe_dir_fd():
        raise RuntimeError(
            "Contained MCP file export requires POSIX dir_fd support (not available on this OS). Omit output_path to return Markdown inline instead."
        )
    root = Path(allowed_dir).expanduser().resolve()
    if not root.is_dir():
        raise FileNotFoundError(
            f"Nothing was exported: the configured export directory {root} does not exist. Omit output_path to get the Markdown inline instead."
        )
    raw = Path(output_path).expanduser()
    candidate = raw.resolve() if raw.is_absolute() else (root / raw).resolve()
    try:
        rel = candidate.relative_to(root)
    except ValueError as exc:
        raise ValueError(f"Export path {output_path!r} escapes configured export directory {root}.") from exc
    if not rel.parts:
        raise ValueError(f"Export path {output_path!r} cannot target the export root directory itself.")
    return root, rel.parts


def _write_contained_file(
    root: Path,
    rel_parts: tuple[str, ...],
    content: str,
    *,
    overwrite: bool,
) -> Path:
    """Safely write ``content`` inside ``root`` via dir_fd + O_NOFOLLOW + 0600 temp-file staging."""
    dir_flags = os.O_RDONLY
    if hasattr(os, "O_DIRECTORY"):
        dir_flags |= os.O_DIRECTORY
    if hasattr(os, "O_NOFOLLOW"):
        dir_flags |= os.O_NOFOLLOW

    current_fd = os.open(root, dir_flags)
    try:
        for segment in rel_parts[:-1]:
            try:
                os.mkdir(segment, 0o700, dir_fd=current_fd)
            except FileExistsError:
                pass
            next_fd = os.open(segment, dir_flags, dir_fd=current_fd)
            os.close(current_fd)
            current_fd = next_fd

        filename = rel_parts[-1]
        data = content.encode()
        tmp_name = f".nn-gdocs-{uuid.uuid4().hex}.tmp"
        tmp_flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        if hasattr(os, "O_NOFOLLOW"):
            tmp_flags |= os.O_NOFOLLOW

        tmp_fd = os.open(tmp_name, tmp_flags, 0o600, dir_fd=current_fd)
        try:
            with os.fdopen(tmp_fd, "wb") as fh:
                fh.write(data)
                fh.flush()
                os.fsync(fh.fileno())
                if hasattr(os, "fchmod"):
                    os.fchmod(fh.fileno(), 0o600)

            if not overwrite:
                try:
                    os.link(tmp_name, filename, src_dir_fd=current_fd, dst_dir_fd=current_fd)
                except FileExistsError as exc:
                    raise ExportTargetExistsError(
                        f"Refusing to overwrite existing file at {root.joinpath(*rel_parts)}. Pass overwrite=True to replace it."
                    ) from exc
                except OSError as exc:
                    # SMB/CIFS/exFAT/FUSE mounts often reject linkat(); fall back to atomic O_EXCL + O_NOFOLLOW.
                    if exc.errno not in (errno.EOPNOTSUPP, errno.ENOTSUP, errno.EPERM, errno.EINVAL):
                        raise
                    os.unlink(tmp_name, dir_fd=current_fd)
                    try:
                        direct_fd = os.open(filename, tmp_flags, 0o600, dir_fd=current_fd)
                    except FileExistsError as exists_exc:
                        raise ExportTargetExistsError(
                            f"Refusing to overwrite existing file at {root.joinpath(*rel_parts)}. Pass overwrite=True to replace it."
                        ) from exists_exc
                    direct_stat = os.fstat(direct_fd)
                    try:
                        with os.fdopen(direct_fd, "wb") as direct_fh:
                            direct_fh.write(data)
                            direct_fh.flush()
                            os.fsync(direct_fh.fileno())
                            if hasattr(os, "fchmod"):
                                os.fchmod(direct_fh.fileno(), 0o600)
                    except Exception:
                        try:
                            cur_stat = os.lstat(filename, dir_fd=current_fd)
                            if cur_stat.st_dev == direct_stat.st_dev and cur_stat.st_ino == direct_stat.st_ino:
                                os.unlink(filename, dir_fd=current_fd)
                        except OSError:
                            pass
                        raise
                else:
                    os.unlink(tmp_name, dir_fd=current_fd)
            else:
                os.replace(tmp_name, filename, src_dir_fd=current_fd, dst_dir_fd=current_fd)
        except Exception:
            try:
                os.unlink(tmp_name, dir_fd=current_fd)
            except OSError:
                pass
            raise
    finally:
        os.close(current_fd)

    return root.joinpath(*rel_parts)


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs --help\n")
    sys.exit(2)
