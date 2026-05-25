from functools import lru_cache

from src.project_store.service import ManagedProjectService


@lru_cache(maxsize=1)
def get_managed_project_service() -> ManagedProjectService:
    return ManagedProjectService()


__all__ = ['ManagedProjectService', 'get_managed_project_service']
