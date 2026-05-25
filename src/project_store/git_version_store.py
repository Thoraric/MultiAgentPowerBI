import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Dict, List, Optional

from dulwich import porcelain
from dulwich.errors import NotGitRepository
from dulwich.repo import Repo

from config.settings import settings


class GitVersionStore:
    '''Stores managed PBIP artifacts inside a dedicated Git repository.'''

    def __init__(self, repo_path: str):
        self.repo_path = Path(repo_path).resolve()
        self.projects_root = self.repo_path / 'projects'
        self._ensure_repo()

    def _ensure_repo(self) -> None:
        self.projects_root.mkdir(parents=True, exist_ok=True)
        if not (self.repo_path / '.git').exists():
            porcelain.init(str(self.repo_path))

    def _project_destination(self, project_id: str) -> Path:
        return self.projects_root / project_id

    def store_project(
        self,
        project_id: str,
        source_path: str,
        commit_message: Optional[str] = None,
        post_copy: Optional[Callable[[Path], None]] = None,
    ) -> Dict[str, str]:
        source_root = self._resolve_source_root(source_path)
        destination = self._project_destination(project_id)

        if destination.exists():
            shutil.rmtree(destination)

        shutil.copytree(
            source_root,
            destination,
            ignore=shutil.ignore_patterns('.git', '.venv', '__pycache__', '*.pyc'),
        )

        if post_copy is not None:
            post_copy(destination)

        relative_path = destination.relative_to(self.repo_path).as_posix()
        self._stage_path(relative_path)

        if self._has_changes(relative_path):
            message = commit_message or f'Update PBIP project {project_id}'
            self._commit(message)

        return {
            'managed_path': str(destination),
            'commit': self.head_commit(),
        }

    def commit_project(self, project_id: str, commit_message: str) -> Optional[str]:
        relative_path = self._project_destination(project_id).relative_to(self.repo_path).as_posix()
        self._stage_path(relative_path)
        if not self._has_changes(relative_path):
            return None
        self._commit(commit_message)
        return self.head_commit()

    def head_commit(self) -> Optional[str]:
        try:
            repo = Repo(str(self.repo_path))
        except NotGitRepository:
            return None

        try:
            return repo.head().decode('ascii')
        except KeyError:
            return None

    def list_versions(self, project_id: str, limit: int = 20) -> List[Dict[str, str]]:
        project_path = self._project_destination(project_id)
        relative_path = project_path.relative_to(self.repo_path).as_posix().encode('utf-8')

        try:
            repo = Repo(str(self.repo_path))
        except NotGitRepository:
            return []

        versions: List[Dict[str, str]] = []
        try:
            walker = repo.get_walker(paths=[relative_path], max_entries=limit)
        except KeyError:
            return []

        for entry in walker:
            commit = entry.commit
            committed_at = datetime.fromtimestamp(commit.commit_time, tz=timezone.utc).isoformat()
            versions.append(
                {
                    'commit': commit.id.decode('ascii'),
                    'committed_at': committed_at,
                    'message': commit.message.decode('utf-8').strip(),
                }
            )
        return versions

    def get_project_path(self, project_id: str) -> Path:
        return self._project_destination(project_id)

    def _stage_path(self, relative_path: str) -> None:
        porcelain.add(str(self.repo_path), paths=[relative_path])

    def _commit(self, message: str) -> None:
        author = f'{settings.git_user_name} <{settings.git_user_email}>'.encode('utf-8')
        result = porcelain.commit(
            str(self.repo_path),
            message=message.encode('utf-8'),
            author=author,
            committer=author,
        )
        if result is None:
            raise RuntimeError('Failed to create a commit for the managed PBIP project.')

    def _has_changes(self, relative_path: str) -> bool:
        status = porcelain.status(str(self.repo_path))
        project_prefix = relative_path.replace('\\', '/')
        staged_groups = getattr(status, 'staged', {}) or {}

        for paths in staged_groups.values():
            for path in paths:
                normalized = path.decode('utf-8') if isinstance(path, bytes) else str(path)
                normalized = normalized.replace('\\', '/')
                if normalized == project_prefix or normalized.startswith(f'{project_prefix}/'):
                    return True

        for path in getattr(status, 'unstaged', []) or []:
            normalized = path.decode('utf-8') if isinstance(path, bytes) else str(path)
            normalized = normalized.replace('\\', '/')
            if normalized == project_prefix or normalized.startswith(f'{project_prefix}/'):
                return True

        for path in getattr(status, 'untracked', []) or []:
            normalized = path.decode('utf-8') if isinstance(path, bytes) else str(path)
            normalized = normalized.replace('\\', '/')
            if normalized == project_prefix or normalized.startswith(f'{project_prefix}/'):
                return True

        return False

    def _resolve_source_root(self, source_path: str) -> Path:
        candidate = Path(source_path).resolve()
        if not candidate.exists():
            raise FileNotFoundError(f'Project source path not found: {source_path}')
        if candidate.is_file() and candidate.suffix.lower() == '.pbip':
            return candidate.parent
        if candidate.is_dir():
            return candidate
        raise ValueError('Project source path must be a PBIP directory or .pbip file.')
