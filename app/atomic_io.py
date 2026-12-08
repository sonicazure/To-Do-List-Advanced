"""高可靠原子文件 I/O、Windows 锁冲突退避重试、流式哈希与非覆盖发布。"""

from __future__ import annotations

import errno
import hashlib
import json
import os
import shutil
import time
import uuid
from pathlib import Path
from typing import Any

_WINDOWS_RETRYABLE_WINERRORS = {5, 32, 33}
_HASH_CHUNK_SIZE = 256 * 1024


class DataCorruptionError(RuntimeError):
    """本地持久化数据损坏或结构非法时抛出，防止静默覆盖用户数据。"""


def _is_retryable_replace_error(exc: OSError) -> bool:
    if isinstance(exc, PermissionError):
        return True
    winerror = getattr(exc, "winerror", None)
    if winerror in _WINDOWS_RETRYABLE_WINERRORS:
        return True
    return exc.errno in (errno.EACCES, errno.EBUSY)


def replace_with_retry(src: Path, dst: Path, attempts: int = 8) -> None:
    """带 Windows 短暂文件锁退避重试的原子替换。"""
    delay = 0.015
    for idx in range(attempts):
        try:
            os.replace(src, dst)
            return
        except OSError as exc:
            if idx == attempts - 1 or not _is_retryable_replace_error(exc):
                raise
            time.sleep(delay)
            delay = min(delay * 1.8, 0.35)


def atomic_write_bytes(
    path: Path | str,
    payload: bytes,
    *,
    backup: bool = False,
    fsync: bool = True,
) -> None:
    """使用 UUID 唯一临时文件原子写入二进制内容，可选原子维护 `.bak` 备份。"""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target.parent / f".{target.name}.{uuid.uuid4().hex[:12]}.tmp"
    try:
        with open(tmp_path, "wb") as fh:
            fh.write(payload)
            fh.flush()
            if fsync:
                os.fsync(fh.fileno())
        if backup and target.exists():
            bak_path = target.with_name(f"{target.name}.bak")
            bak_tmp = target.parent / f".{target.name}.{uuid.uuid4().hex[:8]}.bak.tmp"
            try:
                shutil.copy2(target, bak_tmp)
                replace_with_retry(bak_tmp, bak_path)
            except OSError:
                try:
                    if bak_tmp.exists():
                        bak_tmp.unlink()
                except OSError:
                    pass
        replace_with_retry(tmp_path, target)
    except Exception:
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except OSError:
            pass
        raise


def atomic_write_text(
    path: Path | str,
    text: str,
    *,
    backup: bool = False,
    fsync: bool = True,
    encoding: str = "utf-8",
) -> None:
    """原子写入 UTF-8 文本文件（统一使用 LF 换行）。"""
    normalized = text.replace("\r\n", "\n")
    atomic_write_bytes(path, normalized.encode(encoding), backup=backup, fsync=fsync)


def atomic_write_json(
    path: Path | str,
    data: Any,
    *,
    backup: bool = True,
    fsync: bool = True,
    indent: int | None = 2,
) -> None:
    """原子写入格式化 JSON，默认保留原子 `.bak` 备份。"""
    serialized = json.dumps(data, ensure_ascii=False, indent=indent)
    atomic_write_text(path, serialized, backup=backup, fsync=fsync)


def read_json_safe(
    path: Path | str,
    *,
    use_backup: bool = True,
    default: Any = None,
    strict: bool = False,
) -> Any:
    """读取 JSON 文件；当主文件损坏或缺失时自动尝试回退 `.bak` 备份。"""
    target = Path(path)
    candidates = [target]
    if use_backup and not target.name.endswith(".bak"):
        candidates.append(target.with_name(f"{target.name}.bak"))

    existing = [p for p in candidates if p.exists()]
    if not existing:
        if strict:
            raise FileNotFoundError(target)
        return default

    last_error: Exception | None = None
    for candidate in existing:
        try:
            return json.loads(candidate.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            last_error = exc

    if strict:
        raise DataCorruptionError(f"无法读取或解析数据文件：{target} ({last_error})")
    return default


def sha256_bytes(data: bytes) -> str:
    """计算内存字节串的 SHA-256 十六进制摘要。"""
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path | str) -> str:
    """分块流式计算文件 SHA-256，大文件内存占用恒定 256 KiB。"""
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(_HASH_CHUNK_SIZE)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def publish_exclusive(
    target: Path | str,
    content: str,
    *,
    receipt_path: Path | str | None = None,
    encoding: str = "utf-8",
) -> str:
    """非覆盖式原子发布终稿文本：先独占落盘，成功后才写入收据文件。"""
    dst = Path(target)
    dst.parent.mkdir(parents=True, exist_ok=True)
    payload = content.replace("\r\n", "\n").encode(encoding)
    digest = sha256_bytes(payload)

    tmp_path = dst.parent / f".{dst.name}.{uuid.uuid4().hex[:12]}.pub.tmp"
    try:
        with open(tmp_path, "wb") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())

        if dst.exists():
            raise FileExistsError(f"目标文件已存在，拒绝覆盖：{dst}")

        if os.name == "nt":
            # Windows 上 os.rename 在目标已存在时必定抛出 FileExistsError，保证独占原子性
            os.rename(tmp_path, dst)
        else:
            os.link(tmp_path, dst)
            tmp_path.unlink()
    except Exception:
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except OSError:
            pass
        raise

    if receipt_path is not None:
        atomic_write_json(
            receipt_path,
            {
                "output": str(dst.resolve()),
                "sha256": digest,
                "published_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            },
            backup=False,
            fsync=True,
        )
    return digest
