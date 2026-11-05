"""Repository access: materialise a checkout on disk, then read it locally."""

from __future__ import annotations

from pathlib import Path

from app.repo.github import GitHubClient, GitHubError
from app.repo.local import LocalRepo


async def materialize(state: dict) -> LocalRepo | None:
    """Return a LocalRepo for the incident's code, downloading it if needed."""
    if state.get("local_repo_path"):
        return LocalRepo(state["local_repo_path"])
    repo, sha = state.get("repo"), state.get("commit_sha")
    if not repo or not sha:
        return None
    path: Path = await GitHubClient.reader().download_repo(repo, sha)
    return LocalRepo(path)


__all__ = ["GitHubClient", "GitHubError", "LocalRepo", "materialize"]
