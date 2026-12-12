"""Regression tests for the 2026-12 hardening pass."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from agentos.api.app import create_app
from agentos.config import Settings
from agentos.core.errors import ApprovalError
from agentos.core.kernel import AgentOS
from agentos.core.permissions import PermissionLevel


def test_emergency_stop_survives_restart(settings: Settings) -> None:
    kernel = AgentOS(settings)
    kernel.emergency_stop()
    assert kernel.settings.permission_level is PermissionLevel.READ_ONLY

    restarted = AgentOS(Settings(root=settings.root))
    assert restarted.settings.permission_level is PermissionLevel.READ_ONLY


def test_permission_change_is_persisted(settings: Settings) -> None:
    kernel = AgentOS(settings)
    kernel.set_permission_level(PermissionLevel.SUGGESTION)

    restarted = AgentOS(Settings(root=settings.root))
    assert restarted.settings.permission_level is PermissionLevel.SUGGESTION


def test_snapshot_listing_hides_bookkeeping_file(kernel: AgentOS) -> None:
    kernel.run_action("content.create_draft", {"title": "Visible"})
    outcome = kernel.run_action("content.create_draft", {"title": "Second"})
    assert outcome.rollback_id is not None

    snapshot = kernel.snapshots.get(outcome.rollback_id)
    assert snapshot is not None
    assert ".label" not in snapshot.files
    assert "content/drafts/visible.md" in snapshot.files


def test_restore_leaves_no_temporary_directories(kernel: AgentOS) -> None:
    kernel.run_action("content.create_draft", {"title": "First"})
    second = kernel.run_action("content.create_draft", {"title": "Second"})
    assert second.rollback_id is not None

    kernel.rollback(second.rollback_id)

    workspace = kernel.settings.workspace
    assert (workspace / "content/drafts/first.md").exists()
    assert not (workspace / "content/drafts/second.md").exists()
    siblings = [p.name for p in workspace.parent.iterdir()]
    assert not any(".restoring-" in name or name.endswith(".previous") for name in siblings)


def test_failed_restore_keeps_current_workspace(
    kernel: AgentOS, monkeypatch: pytest.MonkeyPatch
) -> None:
    kernel.run_action("content.create_draft", {"title": "Keep me"})
    target = kernel.run_action("content.create_draft", {"title": "Later"})
    assert target.rollback_id is not None

    def broken_copy(*args: object, **kwargs: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(shutil, "copytree", broken_copy)
    with pytest.raises(OSError):
        kernel.rollback(target.rollback_id)

    drafts = kernel.settings.workspace / "content/drafts"
    assert (drafts / "keep-me.md").exists()
    assert (drafts / "later.md").exists()


def test_second_resolution_of_approval_is_rejected(kernel: AgentOS) -> None:
    outcome = kernel.run_action("website.create_page", {"title": "Contact"})
    delete = kernel.run_action("website.delete_page", {"title": "Contact"})
    assert delete.approval_id is not None

    kernel.reject(delete.approval_id)
    with pytest.raises(ApprovalError):
        kernel.reject(delete.approval_id)
    assert outcome.decision.name == "EXECUTE"


def test_audit_limit_is_validated(settings: Settings) -> None:
    client = TestClient(create_app(settings))
    assert client.get("/api/audit?limit=-3").status_code == 422
    assert client.get("/api/audit?limit=100000").status_code == 422
    assert client.get("/api/audit?limit=5").status_code == 200


def test_snapshot_files_helper_ignores_label(tmp_path: Path) -> None:
    from agentos.core.snapshots import SnapshotStore

    workspace = tmp_path / "workspace"
    store = SnapshotStore(workspace, tmp_path / "snapshots")
    (workspace / "note.md").write_text("hi", encoding="utf-8")
    snapshot = store.create("label")

    assert snapshot.files == ["note.md"]
