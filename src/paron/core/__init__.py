"""Paron arayüzden bağımsız çekirdek (core) katmanı."""

from __future__ import annotations

from paron.core.archive_browser import (
    ArchiveBrowser,
    ArchiveItem,
    ArchiveQuery,
    DeviceStorageStat,
    MirrorSummary,
    StorageAnalytics,
)
from paron.core.backup_service import (
    BackupProgress,
    BackupService,
    BackupSummary,
    PlannedAction,
)
from paron.core.db import SCHEMA_VERSION, Database
from paron.core.dedup import (
    CleanupResult,
    ExactDuplicateGroup,
    NearCandidate,
    NearDuplicateGroup,
    compute_dhash,
    ensure_phashes,
    find_exact_duplicates,
    find_near_duplicates,
    hamming_distance,
    remove_duplicate_files,
    similarity_percent,
)
from paron.core.ledger import (
    BackupLedger,
    BackupRunRecord,
    LedgerEntry,
    compute_file_sha256,
)
from paron.core.legacy_importer import (
    LegacyImporter,
    LegacyImportProgress,
    LegacyImportSummary,
)
from paron.core.models import (
    AppPreferences,
    ConnectedDevice,
    DetectedDevice,
    DeviceIdentity,
    DeviceRecord,
    DeviceSnapshot,
    ProfileSettings,
    ResolvedProfile,
)
from paron.core.organizer import (
    extract_capture_datetime,
    infer_category,
    matches_profile_filters,
    resolve_destination_path,
)
from paron.core.paths import AppPaths, resolve_logo_path, resolve_tray_icon_path
from paron.core.profiles import ProfileService
from paron.core.registry import DeviceRegistry

__all__ = [
    "AppPaths",
    "AppPreferences",
    "ArchiveBrowser",
    "ArchiveItem",
    "ArchiveQuery",
    "BackupLedger",
    "BackupProgress",
    "BackupRunRecord",
    "BackupService",
    "BackupSummary",
    "CleanupResult",
    "ConnectedDevice",
    "Database",
    "DetectedDevice",
    "DeviceIdentity",
    "DeviceRecord",
    "DeviceRegistry",
    "DeviceSnapshot",
    "DeviceStorageStat",
    "ExactDuplicateGroup",
    "LedgerEntry",
    "LegacyImportProgress",
    "LegacyImportSummary",
    "LegacyImporter",
    "MirrorSummary",
    "NearCandidate",
    "NearDuplicateGroup",
    "PlannedAction",
    "ProfileService",
    "ProfileSettings",
    "ResolvedProfile",
    "SCHEMA_VERSION",
    "StorageAnalytics",
    "compute_dhash",
    "compute_file_sha256",
    "ensure_phashes",
    "extract_capture_datetime",
    "find_exact_duplicates",
    "find_near_duplicates",
    "hamming_distance",
    "infer_category",
    "matches_profile_filters",
    "remove_duplicate_files",
    "resolve_destination_path",
    "resolve_logo_path",
    "resolve_tray_icon_path",
    "similarity_percent",
]
