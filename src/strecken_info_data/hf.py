"""Incremental monthly Parquet sync with HuggingFace Hub."""

from __future__ import annotations

import logging
import shutil
from pathlib import Path
from typing import TYPE_CHECKING

from huggingface_hub import HfApi
from huggingface_hub.utils import EntryNotFoundError, RepositoryNotFoundError

from strecken_info_data.storage import monthly_parquet_filename

if TYPE_CHECKING:
    from strecken_info_data.config import DatasetName

logger = logging.getLogger(__name__)

HF_SUBDIR = "monthly_processed_data"


class HuggingFaceStore:
    """Download and upload monthly Parquet datasets to a HuggingFace Hub dataset repo.

    Defaults to `private=True` because DB InfraGO's `strecken-info.de` does not
    grant an open-data license.
    """

    def __init__(
        self,
        *,
        repo_id: str,
        token: str | None = None,
        private: bool = True,
        api: HfApi | None = None,
    ) -> None:
        """Initialize the HuggingFace Hub store.

        Args:
            repo_id: Target dataset repo (`owner/name`).
            token: HuggingFace Hub token with write permissions.
            private: Whether to create the repository as private (default: True).
            api: Optional injected `HfApi` instance for testing.
        """
        self._repo_id = repo_id
        self._token = token
        self._private = private
        self._api = api or HfApi(token=token)
        if not private:
            logger.warning(
                "HF_PRIVATE is false for %s; note that strecken-info.de has no "
                "open-data license grant and keeping the dataset private is strongly "
                "recommended.",
                repo_id,
            )

    @staticmethod
    def remote_path(dataset: DatasetName, month: str) -> str:
        """Return the repository-relative path for a monthly Parquet file."""
        return f"{HF_SUBDIR}/{monthly_parquet_filename(dataset, month)}"

    def ensure_repo(self) -> None:
        """Ensure the target dataset repository exists on HuggingFace Hub."""
        self._api.create_repo(
            repo_id=self._repo_id,
            repo_type="dataset",
            private=self._private,
            exist_ok=True,
        )

    def download_monthly_parquet(
        self,
        dataset: DatasetName,
        month: str,
        destination: Path,
    ) -> Path | None:
        """Download an existing monthly Parquet file from HuggingFace if present.

        Args:
            dataset: Dataset name.
            month: Month string (`YYYY-MM`).
            destination: Local destination path to copy the downloaded file into.

        Returns:
            `destination` if the file existed on HuggingFace Hub, else `None`.
        """
        path_in_repo = self.remote_path(dataset, month)
        try:
            cached_path = self._api.hf_hub_download(
                repo_id=self._repo_id,
                repo_type="dataset",
                filename=path_in_repo,
                token=self._token,
            )
        except (EntryNotFoundError, RepositoryNotFoundError):
            logger.info(
                "No existing remote file %s in %s; starting new monthly Parquet",
                path_in_repo,
                self._repo_id,
            )
            return None

        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(Path(cached_path), destination)
        logger.info("Downloaded %s from %s", path_in_repo, self._repo_id)
        return destination

    def upload_monthly_parquet(
        self,
        dataset: DatasetName,
        month: str,
        local_path: Path,
        *,
        commit_message: str | None = None,
    ) -> str:
        """Upload a monthly Parquet file to HuggingFace Hub.

        Args:
            dataset: Dataset name.
            month: Month string (`YYYY-MM`).
            local_path: Local Parquet file to upload.
            commit_message: Optional commit message.

        Returns:
            The uploaded path inside the HuggingFace repository.
        """
        self.ensure_repo()
        path_in_repo = self.remote_path(dataset, month)
        message = commit_message or f"Update {path_in_repo}"
        self._api.upload_file(
            path_or_fileobj=str(local_path),
            path_in_repo=path_in_repo,
            repo_id=self._repo_id,
            repo_type="dataset",
            commit_message=message,
        )
        logger.info("Uploaded %s to %s", path_in_repo, self._repo_id)
        return path_in_repo
