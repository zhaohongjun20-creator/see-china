# -*- coding: utf-8 -*-
"""CLI 边界：坏序号、人工审核只查看、doctor 配音闸门、status 空失败原因。"""
import sys

from src import jobman
from src.store import READY, Store


def _patch_dirs(monkeypatch, tmp_path, module):
    monkeypatch.setattr(module, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(module, "JOBS_DIR", tmp_path / "data" / "jobs")
    monkeypatch.setattr(module, "LOG_DIR", tmp_path / "logs")


def test_stored_review_decision_reads_payload(tmp_path):
    import autopost as A
    j = jobman.new_job(tmp_path, "T", {}, "h")
    j.manifest.stage_done("review")
    # 旧任务只把 decision 写在顶层载荷，阶段记录上没有
    j.manifest.set("review", {"status": "pass", "decision": "ready", "issues": []})
    assert A.stored_review_decision(j.manifest) == "ready"
    j.manifest.stage("review")["decision"] = "human"
    j.manifest.save()
    assert A.stored_review_decision(j.manifest) == "human"
    j.manifest.stage_fail("review", "channel down")
    assert A.stored_review_decision(j.manifest) is None


def test_redo_zero_does_not_reset_last_topic(tmp_path, monkeypatch):
    import autopost as A
    _patch_dirs(monkeypatch, tmp_path, A)
    monkeypatch.setattr(A, "load_config", lambda: {"topics": ["First", "Last"]})
    store = Store(str(A.DATA_DIR / "topics.db"))
    store.mark_ready("Last", "title")
    store.conn.close()
    monkeypatch.setattr(sys, "argv", ["autopost.py", "redo", "0"])
    assert A.main() == 1
    again = Store(str(A.DATA_DIR / "topics.db"))
    assert again.topic_row("Last")["status"] == READY


def test_mark_published_requires_ready_and_real_index(tmp_path, monkeypatch):
    import autopost as A
    _patch_dirs(monkeypatch, tmp_path, A)
    monkeypatch.setattr(A, "load_config", lambda: {"topics": ["First", "Last"]})
    store = Store(str(A.DATA_DIR / "topics.db"))
    store.mark_ready("Last", "title")
    store.conn.close()

    monkeypatch.setattr(sys, "argv", ["autopost.py", "mark-published", "0"])
    assert A.main() == 1
    monkeypatch.setattr(sys, "argv", ["autopost.py", "mark-published", "1"])
    assert A.main() == 1
    again = Store(str(A.DATA_DIR / "topics.db"))
    assert again.topic_row("First") is None
    assert again.topic_row("Last")["status"] == READY
    again.conn.close()

    monkeypatch.setattr(sys, "argv", ["autopost.py", "mark-published", "2"])
    assert A.main() == 0
    published = Store(str(A.DATA_DIR / "topics.db"))
    assert published.topic_row("Last")["status"] == "published"
    monkeypatch.setattr(sys, "argv", ["autopost.py", "mark-published", "2"])
    assert A.main() == 0


def test_status_tolerates_null_fail_reason(tmp_path, monkeypatch, capsys):
    import autopost as A
    _patch_dirs(monkeypatch, tmp_path, A)
    store = Store(str(A.DATA_DIR / "topics.db"))
    store.claim_topic("T")
    store.mark_failed("T", "script", "boom")
    store.conn.execute(
        "UPDATE topics SET fail_reason=NULL, fail_stage=NULL WHERE topic='T'")
    store.conn.commit()
    assert A.cmd_status() == 0
    assert "failed" in capsys.readouterr().out


def test_review_job_view_does_not_decide(tmp_path, monkeypatch, capsys):
    import autopost as A
    _patch_dirs(monkeypatch, tmp_path, A)
    j = jobman.new_job(A.JOBS_DIR, "Topic", {}, "h")
    j.manifest.set("review", {"decision": "human", "issues": [
        {"section": 0, "severity": "high", "issue": "wrong year",
         "suggestion": "fix the year", "needs_source": True}]})
    store = Store(str(A.DATA_DIR / "topics.db"))
    store.mark_review("Topic", "Title")
    assert A.cmd_review_job(j.dir.name, None) == 0
    out = capsys.readouterr().out
    assert "wrong year" in out and "No decision" in out
    assert store.topic_row("Topic")["status"] == "review"
    assert not j.upload_info.exists()
    assert A.cmd_review_job(j.dir.name, True) == 1
    assert "REFUSED" in capsys.readouterr().out
    assert A.cmd_review_job(j.dir.name, False) == 0
    assert store.topic_row("Topic")["status"] == "failed"
    loaded = jobman.load_job(A.JOBS_DIR, j.dir.name)
    assert loaded.manifest.stage("review")["retryable"] is False
    assert jobman.find_resumable(A.JOBS_DIR, "Topic", "h") is None


def test_doctor_blocks_when_no_neural_voice(tmp_path, monkeypatch, capsys):
    import autopost as A
    _patch_dirs(monkeypatch, tmp_path, A)

    class PC:
        ok = True

        def summary(self):
            return "  [ok]   stub"

    monkeypatch.setattr(A, "load_config", lambda: {
        "narrator": {"allow_sapi_fallback": False}})
    monkeypatch.setattr(A.precheck, "run_precheck", lambda *a, **k: PC())
    monkeypatch.setattr(A, "tts_report", lambda cfg: [
        ("edge-tts", "blocked403", "blocked"),
        ("piper", "missing:model", "no model"),
        ("cosyvoice2", "missing:env", "no env"),
    ])
    assert A.cmd_doctor(check_services=False) == 1
    assert "配音质量闸门" in capsys.readouterr().out

    monkeypatch.setattr(A, "tts_report", lambda cfg: [
        ("edge-tts", "blocked403", "blocked"),
        ("piper", "ok", "local"),
    ])
    assert A.cmd_doctor(check_services=False) == 0
