"""Role A: 파일 탐색. 선택 UI, 분류, 파일 변경은 하지 않는다."""

import logging
import os
import stat
from collections.abc import Iterator
from datetime import date, datetime, timezone
from pathlib import Path, PureWindowsPath

from models import ScannedFile

_LOG = logging.getLogger(__name__)
_EXCLUDED_ATTRIBUTES = stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_SYSTEM | stat.FILE_ATTRIBUTE_REPARSE_POINT


def _excluded_path(path: str) -> Path:
    if (
        "\\" in path
        or "\x00" in path
        or PureWindowsPath(path).drive
        or any(part in ("", ".", "..") for part in path.split("/"))
    ):
        raise ValueError(f"제외 폴더는 원본 기준 상대 경로여야 합니다: {path!r}")
    return Path(path)


def _scan_entries(directory: Path, root: Path) -> Iterator[os.DirEntry[str]]:
    try:
        with os.scandir(directory) as entries:
            yield from entries
    except OSError as error:
        if os.name != "nt" or directory == root:
            raise
        label = "권한 조회 실패" if isinstance(error, PermissionError) else "경로 스캔 실패"
        _LOG.warning("%s: %r (%s)", label, directory.relative_to(root).as_posix(), type(error).__name__)


def _normalize_extensions(extensions: tuple[str, ...]) -> set[str]:
    if not isinstance(extensions, tuple):
        raise ValueError("extensions는 확장자 문자열의 튜플이어야 합니다.")
    normalized = set()
    for extension in extensions:
        if not isinstance(extension, str):
            raise ValueError("확장자는 문자열이어야 합니다.")
        suffix = extension.strip().removeprefix(".").lower()
        if not suffix or any(char in suffix for char in (".", "/", "\\", ":", ",", "\x00")):
            raise ValueError(f"확장자 형식이 올바르지 않습니다: {extension!r}")
        normalized.add(f".{suffix}")
    return normalized


def scan_files(
    source_root: str,
    *,
    max_depth: int | None = None,
    exclude_dirs: tuple[str, ...] = (),
    modified_from: date | None = None,
    modified_to: date | None = None,
    extensions: tuple[str, ...] = (),
) -> list[ScannedFile]:
    """절대 원본 경로 -> 파일 목록. rel_path는 '/' 상대 경로, selected=False.

    TODO: 숨김/시스템/.git 제외, 심링크 디렉터리 미추적, 안정적인 ID 부여.
    TODO: 루트 파일 깊이=0, None=무제한, 음수는 ValueError.
    exclude_dirs는 원본 기준 상대 디렉터리. 사용자 제외는 이 옵션 하나로 제공.
    Windows에서는 권한을 조회할 수 없거나 열 수 없는 하위 경로를 경고하고 제외한다.
    수정일 범위는 시스템 현지 날짜이며 시작일과 종료일을 포함한다.
    extensions는 대소문자와 선행 점을 무시한다. 날짜와 확장자 기본값은 필터를 적용하지 않는다.
    """
    if max_depth is not None and (type(max_depth) is not int or max_depth < 0):
        raise ValueError("max_depth는 0 이상의 정수 또는 None이어야 합니다.")
    root = Path(source_root)
    if not root.is_absolute():
        raise ValueError("원본 루트는 절대 경로여야 합니다.")
    excluded = {_excluded_path(path) for path in exclude_dirs}
    if any(bound is not None and type(bound) is not date for bound in (modified_from, modified_to)):
        raise ValueError("수정일 범위에는 date 또는 None을 전달해야 합니다.")
    if modified_from is not None and modified_to is not None and modified_from > modified_to:
        raise ValueError("수정일 시작은 종료보다 늦을 수 없습니다.")
    allowed_extensions = _normalize_extensions(extensions)
    use_date_filter = modified_from is not None or modified_to is not None
    root = root.resolve(strict=True)
    pending = [(root, 0)]
    files: list[ScannedFile] = []

    while pending:
        directory, depth = pending.pop()
        for entry in _scan_entries(directory, root):
            # .git, .DS_Store, 숨김 이름과 desktop.ini를 건너뛴다.
            if entry.name.startswith(".") or entry.name.casefold() == "desktop.ini":
                continue
            path = Path(entry.path)
            relative = path.relative_to(root)
            if "\\" in entry.name or PureWindowsPath(relative.as_posix()).drive:
                continue
            try:
                metadata = entry.stat(follow_symlinks=False)
            except OSError as error:
                if os.name != "nt":
                    raise
                _LOG.warning("권한 조회 실패: %r (%s)", relative.as_posix(), type(error).__name__)
                continue
            # Windows 숨김·시스템 속성과 정션 등 재분석 지점도 제외한다.
            if getattr(metadata, "st_file_attributes", 0) & _EXCLUDED_ATTRIBUTES:
                continue
            if stat.S_ISDIR(metadata.st_mode):
                if relative not in excluded and (max_depth is None or depth < max_depth):
                    pending.append((path, depth + 1))
            elif stat.S_ISREG(metadata.st_mode):
                extension = path.suffix.lower()
                if allowed_extensions and extension not in allowed_extensions:
                    continue
                mtime = datetime.fromtimestamp(metadata.st_mtime, timezone.utc)
                if use_date_filter:
                    # 날짜 범위는 현지 달력으로 비교하고 저장 시각은 UTC를 유지한다.
                    modified_date = mtime.astimezone().date()
                    if modified_from is not None and modified_date < modified_from:
                        continue
                    if modified_to is not None and modified_date > modified_to:
                        continue
                file = ScannedFile(
                    file_id="",
                    rel_path=relative.as_posix(),
                    name=entry.name,
                    ext=extension,
                    size_bytes=metadata.st_size,
                    mtime=mtime.isoformat(timespec="seconds").replace("+00:00", "Z"),
                    selected=False,
                )
                if os.name == "nt":
                    file["permissions"] = {
                        "read_only": bool(metadata.st_file_attributes & stat.FILE_ATTRIBUTE_READONLY)
                    }
                files.append(file)

    files.sort(key=lambda file: file["rel_path"])
    for number, file in enumerate(files, start=1):
        file["file_id"] = f"f_{number:04d}"
    return files
