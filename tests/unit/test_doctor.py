"""Test Doctor orchestration without a database."""

from __future__ import annotations

from coco_wiki.doctor import STALENESS_MINUTES, Doctor


DUMMY_DSN = "postgresql://test:test@localhost:5432/test"


def test_doctor_constructor_does_not_connect() -> None:
    """Engine creation is lazy; constructor must not touch the network."""
    doctor = Doctor(db_dsn=DUMMY_DSN)
    assert doctor.engine is not None


def test_staleness_threshold_is_sixty_minutes() -> None:
    """The default staleness threshold matches the poll interval."""
    assert STALENESS_MINUTES == 60


def test_run_all_checks_aggregates(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """Top-level orchestration calls every check and assembles the report."""
    doctor = Doctor(db_dsn=DUMMY_DSN)
    monkeypatch.setattr(
        doctor, "check_database",
        lambda: {"status": "ok", "pgvector_enabled": True},
    )
    monkeypatch.setattr(
        doctor, "check_repos",
        lambda: {"total": 1, "stale": 0, "repos": []},
    )
    monkeypatch.setattr(
        doctor, "check_broken_links",
        lambda: {"broken_count": 0, "broken_refs": []},
    )
    monkeypatch.setattr(
        doctor, "check_index_stats",
        lambda: {
            "code": {"chunks": 10, "repos": 1, "files": 3},
            "wiki": {"chunks": 5, "pages": 2},
            "symbols": {"total": 25, "unique_names": 20},
        },
    )

    report = doctor.run_all_checks()
    assert set(report.keys()) == {
        "database", "repos", "broken_links", "index_stats",
    }
    assert report["database"]["status"] == "ok"
    assert report["index_stats"]["code"]["chunks"] == 10
