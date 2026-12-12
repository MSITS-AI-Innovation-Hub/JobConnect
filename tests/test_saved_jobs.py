"""Tests for saved jobs and the application tracker (/me/saved-jobs)."""

from sqlalchemy import delete

from jobconnect.accounts import repository as repository_module
from jobconnect.accounts.models import SavedJobRow
from jobconnect.jobs.models import JobRow
from tests.test_accounts import _sign_in, client, services  # noqa: F401 (fixtures)

JOB = "fixture:MS-RN-006"
OTHER = "fixture:MS-DA-001"


def _save(client, headers, job_id=JOB, **body):  # noqa: F811
    return client.put(f"/me/saved-jobs/{job_id}", headers=headers, json=body)


def test_save_needs_sign_in(client):  # noqa: F811
    assert client.get("/me/saved-jobs").status_code == 401
    assert client.put(f"/me/saved-jobs/{JOB}", json={}).status_code == 401


def test_save_list_and_update(client):  # noqa: F811
    headers = _sign_in(client)
    saved = _save(client, headers, score=0.81)
    assert saved.status_code == 200, saved.text
    body = saved.json()
    assert body["status"] == "saved" and body["score"] == 0.81
    assert body["title"] and body["job"]["id"] == JOB

    updated = _save(client, headers, status="applied", note="  Sent on Monday  ", score=0.2)
    assert updated.json()["status"] == "applied"
    assert updated.json()["note"] == "Sent on Monday"
    assert updated.json()["score"] == 0.81  # kept from the first save

    listed = client.get("/me/saved-jobs", headers=headers).json()["jobs"]
    assert [j["job_id"] for j in listed] == [JOB]
    assert listed[0]["status"] == "applied"


def test_most_recent_change_first(client):  # noqa: F811
    headers = _sign_in(client)
    _save(client, headers, JOB)
    _save(client, headers, OTHER)
    _save(client, headers, JOB, status="interviewing")
    listed = client.get("/me/saved-jobs", headers=headers).json()["jobs"]
    assert [j["job_id"] for j in listed] == [JOB, OTHER]


def test_bad_status_and_long_note(client):  # noqa: F811
    headers = _sign_in(client)
    assert _save(client, headers, status="hired").status_code == 422
    assert _save(client, headers, note="x" * 1001).status_code == 422
    assert _save(client, headers, score=1.5).status_code == 422


def test_unknown_job(client):  # noqa: F811
    headers = _sign_in(client)
    response = _save(client, headers, "fixture:NOPE")
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "job_not_found"


def test_unsave(client):  # noqa: F811
    headers = _sign_in(client)
    _save(client, headers)
    assert client.delete(f"/me/saved-jobs/{JOB}", headers=headers).status_code == 204
    assert client.get("/me/saved-jobs", headers=headers).json()["jobs"] == []
    # Removing again is fine
    assert client.delete(f"/me/saved-jobs/{JOB}", headers=headers).status_code == 204


def test_removed_posting_stays_listed_and_updatable(client, services):  # noqa: F811
    headers = _sign_in(client)
    title = _save(client, headers).json()["title"]
    with services.repository.engine.begin() as connection:
        connection.execute(delete(JobRow).where(JobRow.id == JOB))
    listed = client.get("/me/saved-jobs", headers=headers).json()["jobs"]
    assert listed[0]["title"] == title and listed[0]["job"] is None
    assert _save(client, headers, status="not_selected").status_code == 200


def test_limit(client, monkeypatch):  # noqa: F811
    monkeypatch.setattr(repository_module, "MAX_SAVED_JOBS", 1)
    headers = _sign_in(client)
    assert _save(client, headers, JOB).status_code == 200
    response = _save(client, headers, OTHER)
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "too_many_saved_jobs"
    # Updating one already saved still works at the limit
    assert _save(client, headers, JOB, status="applied").status_code == 200


def test_delete_account_removes_saved_jobs(client, services):  # noqa: F811
    headers = _sign_in(client)
    _save(client, headers)
    assert client.delete("/me", headers=headers).status_code == 204
    with services.repository.engine.connect() as connection:
        assert not connection.execute(SavedJobRow.__table__.select()).fetchall()


def test_logs_have_no_note(client, caplog):  # noqa: F811
    headers = _sign_in(client)
    caplog.set_level("INFO")
    _save(client, headers, note="Called Ms. Example about the interview")
    assert "Ms. Example" not in caplog.text
