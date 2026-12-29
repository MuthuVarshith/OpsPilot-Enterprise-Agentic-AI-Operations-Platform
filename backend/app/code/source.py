"""A project's files at one exact commit, held in memory. Nothing here runs or imports them."""

from __future__ import annotations

import ast
import hashlib
import io
import re
import tarfile
import tomllib
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from app.code.github import GitHubClient
from app.core.errors import AppError, IntegrationError
from app.models import CodeProject

SAMPLES = Path(__file__).resolve().parents[2] / "seed" / "projects"
MAX_FILES, MAX_FILE_BYTES, MAX_TOTAL_BYTES = 3000, 1_000_000, 12_000_000
SKIPPED_FOLDERS = {
    ".git",
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    "dist",
    "build",
    ".tox",
    ".mypy_cache",
}
# Files that often hold credentials are neither run nor shown to a model.
SECRET_FILE = re.compile(
    r"(^|/)(\.env(\..+)?|.*\.(pem|key|p12|pfx|keystore)|id_(rsa|ed25519)|\.netrc|\.pypirc)$", re.I
)
WORD = re.compile(r"[a-z]{3,}")


class SourceError(AppError):
    status, code = 422, "source_not_usable"


@dataclass(slots=True)
class Snapshot:
    commit: str
    files: dict[str, bytes]
    executable: set[str] = field(default_factory=set)

    def text(self, path: str) -> str | None:
        data = self.files.get(path)
        if data is None:
            return None
        try:
            return data.decode("utf-8")
        except UnicodeDecodeError:
            return None

    @property
    def python_files(self) -> list[str]:
        return sorted(p for p in self.files if p.endswith(".py") and self.text(p) is not None)

    @property
    def test_files(self) -> list[str]:
        return [p for p in self.python_files if is_test_path(p)]

    @property
    def source_files(self) -> list[str]:
        return [p for p in self.python_files if not is_test_path(p)]

    def requirements(self) -> list[str]:
        """Plain package names from requirements.txt, or the dependencies in pyproject.toml. Pip options are refused."""
        if (text := self.text("requirements.txt")) is not None:
            lines = [re.sub(r"(^|\s)#.*$", "", line).strip() for line in text.splitlines()]
            wanted = [line for line in lines if line]
        elif (text := self.text("pyproject.toml")) is not None:
            try:
                found = tomllib.loads(text).get("project", {}).get("dependencies", [])
            except tomllib.TOMLDecodeError as exc:
                raise SourceError("pyproject.toml cannot be read") from exc
            wanted = [str(x).strip() for x in found] if isinstance(found, list) else []
        else:
            return []
        for line in wanted:
            if line.startswith(("-", ".", "/")) or "://" in line or " @ " in line or "\\" in line:
                raise SourceError(
                    f"The sandbox installs only named packages, so it cannot use this requirement: {line[:120]}"
                )
        return wanted

    def archive(self, changes: dict[str, str] | None = None) -> bytes:
        files = {**self.files, **{k: v.encode() for k, v in (changes or {}).items()}}
        data = io.BytesIO()
        with tarfile.open(fileobj=data, mode="w") as archive:
            for path, content in sorted(files.items()):
                info = tarfile.TarInfo(path)
                info.size, info.mode = len(content), 0o755 if path in self.executable else 0o644
                archive.addfile(info, io.BytesIO(content))
        return data.getvalue()


def is_test_path(path: str) -> bool:
    p = PurePosixPath(path)
    return (
        p.name == "conftest.py"
        or p.name.startswith("test_")
        or p.name.endswith("_test.py")
        or bool({"tests", "test"} & set(p.parts[:-1]))
    )


def _wanted(path: str, size: int) -> bool:
    return (
        size <= MAX_FILE_BYTES
        and not SKIPPED_FOLDERS & set(PurePosixPath(path).parts)
        and not SECRET_FILE.search(path)
    )


def read_folder(root: Path) -> Snapshot:
    files = {}
    for path in sorted(root.rglob("*")):
        name = path.relative_to(root).as_posix()
        if path.is_file() and not path.is_symlink() and _wanted(name, path.stat().st_size):
            files[name] = path.read_bytes()
    digest = hashlib.sha256()
    for name, data in files.items():
        digest.update(f"{name}\0{len(data)}\0".encode() + data)
    return Snapshot(digest.hexdigest()[:40], files)


def read_archive(data: bytes, commit: str, subdirectory: str = "") -> Snapshot:
    """GitHub puts everything in one top folder. Links and special files are left out."""
    prefix = subdirectory.strip("/")
    snapshot, total = Snapshot(commit, {}), 0
    try:
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
            for member in archive:
                parts = PurePosixPath(member.name).parts[1:]
                if not member.isfile() or not parts or ".." in parts:
                    continue
                name = "/".join(parts)
                if prefix:
                    if not name.startswith(prefix + "/"):
                        continue
                    name = name.removeprefix(prefix + "/")
                if not _wanted(name, member.size):
                    continue
                total += member.size
                if len(snapshot.files) >= MAX_FILES or total > MAX_TOTAL_BYTES:
                    raise SourceError(
                        f"The project is too large for the sandbox. The limit is {MAX_FILES} files and "
                        f"{MAX_TOTAL_BYTES // 1_000_000} MB. Point the project at a subfolder"
                    )
                content = archive.extractfile(member)
                assert content is not None
                snapshot.files[name] = content.read()
                if member.mode & 0o111:
                    snapshot.executable.add(name)
    except (tarfile.TarError, EOFError, OSError) as exc:
        raise IntegrationError("GitHub sent an archive that cannot be read", transient=True) from exc
    return snapshot


class SourceService:
    def __init__(self, github: GitHubClient) -> None:
        self._github = github
        self._cache: OrderedDict[tuple[str, str], Snapshot] = OrderedDict()

    async def head(self, project: CodeProject) -> str:
        """The commit to work on. Every later step names it, so all of them see the same code."""
        if project.source == "sample":
            return self._sample(project).commit
        assert project.repository
        return await self._github.head(project.repository, project.branch)

    async def load(self, project: CodeProject, commit: str) -> Snapshot:
        key = (str(project.id), commit)
        if key in self._cache:
            self._cache.move_to_end(key)
            return self._cache[key]
        if project.source == "sample":
            snapshot = self._sample(project)
            if snapshot.commit != commit:
                raise SourceError(
                    "The sample project has changed since this ticket was started. Start it again"
                )
        else:
            assert project.repository
            data = await self._github.archive(project.repository, commit)
            snapshot = read_archive(data, commit, project.subdirectory or "")
        if not snapshot.source_files:
            raise SourceError("The project has no Python files. Only Python projects are supported so far")
        self._cache[key] = snapshot
        while len(self._cache) > 8:
            self._cache.popitem(last=False)
        return snapshot

    @staticmethod
    def _sample(project: CodeProject) -> Snapshot:
        root = SAMPLES / project.name
        if root.parent != SAMPLES or not root.is_dir():
            raise SourceError("The files of this sample project are missing")
        return read_folder(root)


def _words(text: str) -> set[str]:
    """Lower-case words. snake_case and CamelCase names are taken apart, and a plural matches its singular."""
    spaced = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", text).replace("_", " ").lower()
    return {w.rstrip("s") for w in WORD.findall(spaced)}


def outline(text: str) -> list[str]:
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return []
    kinds = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
    return [n.name for n in ast.walk(tree) if isinstance(n, kinds)][:40]


def relevant_files(
    snapshot: Snapshot, question: str, *, first: list[str] | None = None, budget: int = 60_000
) -> tuple[dict[str, str], list[str]]:
    """The source files to show a model, best match first, and the names of those that did not fit.

    `first` holds the files that a failing test really ran through, which says more than matching words.
    """
    wanted = _words(question)

    def score(path: str) -> tuple[bool, float, str]:
        text = snapshot.text(path) or ""
        names = _words(path + " " + " ".join(outline(text)))
        return (path not in (first or []), -(3 * len(wanted & names) + len(wanted & _words(text))), path)

    shown: dict[str, str] = {}
    left = []
    for path in sorted(snapshot.source_files, key=score):
        text = snapshot.text(path) or ""
        if not text.strip():
            continue
        if len(text) <= budget:
            shown[path] = text
            budget -= len(text)
        else:
            left.append(path)
    return shown, left
