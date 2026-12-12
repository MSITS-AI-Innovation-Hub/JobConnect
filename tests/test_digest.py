"""
Tests for the weekly job email: job picking, rendering, senders, and the send script.

Users are fictional; no email is sent (the SES client is a fake).
"""

import email
import sys
from pathlib import Path

import pytest

from jobconnect.accounts import digest as digest_module
from jobconnect.accounts.digest import match_label, render_digest, run_digests
from jobconnect.accounts.email import OutboxSender, OutgoingEmail, SESSender, get_sender
from jobconnect.accounts.repository import AccountRepository
from jobconnect.api.schemas import JobMatch, JobPosting
from jobconnect.api.services import Services
from jobconnect.config import settings
from jobconnect.jobs.ingest import ingest
from jobconnect.jobs.repository import JobRepository
from jobconnect.jobs.sources.fixture_source import FixtureJobSource
from jobconnect.matching.embeddings import HashingEmbedder, refresh_job_embeddings
from jobconnect.matching.rank import JobRecommender
from jobconnect.resumes.parse_profile import parse_resume

ROOT = Path(__file__).parent.parent
NURSE_TEXT = (ROOT / "data" / "fixtures" / "sample_resume_nurse.txt").read_text()
ANALYST_TEXT = (ROOT / "data" / "fixtures" / "sample_resume.txt").read_text()


class RecordingSender:
    def __init__(self, real=False, fail_for=()):
        self.sends_real_email = real
        self.fail_for = set(fail_for)
        self.sent = []

    def send(self, message: OutgoingEmail):
        if message.user_id in self.fail_for:
            raise ConnectionError("simulated")
        self.sent.append(message)


@pytest.fixture
def services(tmp_path):
    repository = JobRepository.from_url(f"sqlite:///{tmp_path / 'jc.db'}")
    ingest(FixtureJobSource(), repository)
    embedder = HashingEmbedder()
    refresh_job_embeddings(repository, embedder)
    return Services(repository=repository,
                    recommender=JobRecommender(repository, embedder, refresh_missing=False),
                    accounts=AccountRepository(repository.engine))


def _user(services, sub, text=NURSE_TEXT, opt_in=True, location=None, with_resume=True):
    user = services.accounts.sign_in(sub, f"user{sub}@example.com", f"Test{sub} User")
    if with_resume:
        services.accounts.save_resume(
            user.id, file_key=f"{user.id}/a.txt", file_sha256="0" * 64, file_type="txt",
            file_size=1, filename="a.txt", parsed_by="RuleBasedParser:-:v",
            profile=parse_resume(text))
    return services.accounts.update_preferences(user.id, digest_opt_in=opt_in,
                                                digest_location=location)


def _match(title="Nurse", score=0.8, **job):
    posting = JobPosting(id="fixture:X", title=title, company="Example Clinic",
                         location="Jackson, MS", apply_url="https://jobs.example.org/x",
                         is_synthetic=True, **job)
    return JobMatch(job=posting, score=score, matched_skills=["BLS"], explanation="Fits.")


class TestLabels:
    @pytest.mark.parametrize("score, label", [(0.9, "Strong match"), (0.75, "Strong match"),
                                              (0.7, "Good match"), (0.55, "Fair match")])
    def test_labels(self, score, label):
        assert match_label(score) == label


class TestRender:
    def test_contents(self, services):
        user = _user(services, "1")
        subject, html, text = render_digest(user, [_match(), _match("Charge Nurse", 0.65)],
                                            "https://api.example.org/unsubscribe?token=abc")
        assert subject == "2 new job matches, including Nurse"
        assert "Hi Test1, here are 2 new jobs" in text
        assert "Strong match" in html and "Good match" in html
        assert "Sample data" in html
        assert "https://api.example.org/unsubscribe?token=abc" in html
        assert "Unsubscribe: https://api.example.org/unsubscribe?token=abc" in text
        assert "%" not in text  # no percentage scores

    def test_single_job_wording(self, services):
        subject, _, text = render_digest(_user(services, "1"), [_match()], "https://u")
        assert subject == "New job match: Nurse"
        assert "here is 1 new job that matches" in text

    def test_job_text_is_escaped(self, services):
        _, html, _ = render_digest(_user(services, "1"),
                                   [_match('<script>alert(1)</script>')], "https://u")
        assert "<script>" not in html
        assert "&lt;script&gt;" in html

    def test_full_or_part_time_reads_plainly(self, services):
        _, html, text = render_digest(_user(services, "1"),
                                      [_match(employment_type="full-or-part-time")], "https://u")
        assert "full or part time" in text
        assert "full-or-part-time" not in html

    def test_no_apply_button_without_link(self, services):
        match = _match()
        match.job.apply_url = None
        _, html, _ = render_digest(_user(services, "1"), [match], "https://u")
        assert "View and apply" not in html


class TestRun:
    def test_sends_once_per_job(self, services):
        _user(services, "1")
        sender = RecordingSender()
        user = services.accounts.digest_users()[0]
        first = run_digests(services, sender, "https://api.example.org", record=True)
        assert first.sent == 1
        assert "Registered Nurse" in sender.sent[0].html
        week_one = services.accounts.sent_job_ids(user.id)
        assert "fixture:MS-RN-006" in week_one and len(week_one) <= digest_module.MAX_JOBS
        week_two = digest_module.pick_jobs(services, user, parse_resume(NURSE_TEXT), week_one)
        assert not {m.job.id for m in week_two} & week_one
        run_digests(services, sender, "https://api.example.org", record=True)
        assert week_one < services.accounts.sent_job_ids(user.id) or not week_two

    def test_jobs_already_sent_do_not_crowd_out_new_ones(self, services, monkeypatch):
        monkeypatch.setattr(digest_module, "MIN_SCORE", 0.0)
        user = _user(services, "1")
        profile = parse_resume(NURSE_TEXT)
        top_twenty = digest_module.pick_jobs(services, user, profile, set(), max_jobs=20)
        assert len(top_twenty) == 20
        later = digest_module.pick_jobs(services, user, profile,
                                        {m.job.id for m in top_twenty})
        assert len(later) == digest_module.MAX_JOBS
        assert not {m.job.id for m in later} & {m.job.id for m in top_twenty}

    def test_preview_does_not_record(self, services):
        _user(services, "1")
        sender = RecordingSender()
        run_digests(services, sender, "https://u", record=False)
        run_digests(services, sender, "https://u", record=False)
        assert len(sender.sent) == 2
        assert sender.sent[0].html == sender.sent[1].html

    def test_only_opted_in_users_with_resume(self, services):
        _user(services, "1")
        _user(services, "2", opt_in=False)
        _user(services, "3", with_resume=False)
        summary = run_digests(services, RecordingSender(), "https://u", record=True)
        assert summary.users == 1

    def test_real_email_held_for_sample_jobs(self, services):
        _user(services, "1")
        sender = RecordingSender(real=True)
        summary = run_digests(services, sender, "https://u", record=True)
        assert summary.held_sample_jobs == 1 and not sender.sent
        summary = run_digests(services, sender, "https://u", record=True,
                              allow_sample_jobs=True)
        assert summary.sent == 1

    def test_one_failure_does_not_stop_others(self, services):
        bad = _user(services, "1")
        _user(services, "2", text=ANALYST_TEXT)
        summary = run_digests(services, RecordingSender(fail_for={bad.id}), "https://u",
                              record=True)
        assert summary.failed == 1 and summary.sent == 1
        assert services.accounts.sent_job_ids(bad.id) == set()

    def test_error_for_one_user_does_not_stop_the_run(self, services, monkeypatch):
        bad = _user(services, "1")
        _user(services, "2", text=ANALYST_TEXT)
        real_pick = digest_module.pick_jobs

        def pick(services_, user, *args, **kwargs):
            if user.id == bad.id:
                raise TimeoutError("ranking failed")
            return real_pick(services_, user, *args, **kwargs)

        monkeypatch.setattr(digest_module, "pick_jobs", pick)
        summary = run_digests(services, RecordingSender(), "https://u", record=True)
        assert summary.failed == 1 and summary.sent == 1

    def test_no_email_when_the_meaning_score_is_down(self, services, monkeypatch):
        user = _user(services, "1")

        def down(texts):
            raise TimeoutError("Bedrock timed out")

        monkeypatch.setattr(services.recommender.embedder, "embed_query", down)
        sender = RecordingSender()
        summary = run_digests(services, sender, "https://u", record=True)
        assert summary.failed == 1 and not sender.sent
        assert services.accounts.sent_job_ids(user.id) == set()

    def test_resume_deleted_during_the_run(self, services, monkeypatch):
        user = _user(services, "1")
        monkeypatch.setattr(services.accounts, "get_resume", lambda user_id: None)
        summary = run_digests(services, RecordingSender(), "https://u", record=True)
        assert summary.failed == 0 and summary.sent == 0
        assert services.accounts.sent_job_ids(user.id) == set()

    def test_sample_jobs_are_skipped_not_the_whole_email(self, services):
        with services.repository.session() as session:
            from jobconnect.jobs.models import JobRow

            session.get(JobRow, "fixture:MS-RN-006").is_synthetic = False
            session.commit()
        _user(services, "1")
        sender = RecordingSender(real=True)
        summary = run_digests(services, sender, "https://u", record=True)
        assert summary.sent == 1 and summary.held_sample_jobs == 0
        assert services.accounts.sent_job_ids(services.accounts.digest_users()[0].id) == {
            "fixture:MS-RN-006"}

    def test_rerun_within_days_does_not_email_twice(self, services, monkeypatch):
        monkeypatch.setattr(digest_module, "MIN_SCORE", 0.0)
        _user(services, "1")
        sender = RecordingSender()
        first = run_digests(services, sender, "https://u", record=True, min_days_between=6)
        second = run_digests(services, sender, "https://u", record=True, min_days_between=6)
        assert first.sent == 1 and second.sent == 0 and second.skipped_recent == 1
        assert len(sender.sent) == 1

    def test_failed_send_can_be_retried(self, services):
        user = _user(services, "1")
        run_digests(services, RecordingSender(fail_for={user.id}), "https://u", record=True,
                    min_days_between=6)
        summary = run_digests(services, RecordingSender(), "https://u", record=True,
                              min_days_between=6)
        assert summary.sent == 1

    def test_location_preference_and_min_score(self, services):
        _user(services, "1", location="Hattiesburg")
        sender = RecordingSender()
        run_digests(services, sender, "https://u", record=False, max_jobs=5)
        for m in digest_module.pick_jobs(services, services.accounts.digest_users()[0],
                                         parse_resume(NURSE_TEXT), set()):
            assert m.score >= digest_module.MIN_SCORE
            assert "Hattiesburg" in m.job.location or m.job.remote_type == "remote"

    def test_only_user(self, services):
        one = _user(services, "1")
        _user(services, "2", text=ANALYST_TEXT)
        summary = run_digests(services, RecordingSender(), "https://u", record=False,
                              only_user=one.id)
        assert summary.users == 1 and summary.sent_user_ids == [one.id]

    def test_logs_have_no_addresses(self, services, caplog):
        _user(services, "1")
        with caplog.at_level("INFO"):
            run_digests(services, RecordingSender(), "https://u", record=True)
        assert "@example.com" not in caplog.text


class TestSenders:
    MESSAGE = OutgoingEmail(user_id="user-1", to="someone@example.com", subject="Jobs",
                            html="<p>Hi</p>", text="Hi", unsubscribe_url="https://u/unsub?t=1")

    def test_outbox_writes_private_files_named_by_user_id(self, tmp_path):
        OutboxSender(tmp_path).send(self.MESSAGE)
        files = sorted(p.suffix for p in tmp_path.iterdir())
        assert files == [".eml", ".html", ".txt"]
        for path in tmp_path.iterdir():
            assert "someone" not in path.name
            assert path.stat().st_mode & 0o777 == 0o600
        eml = email.message_from_string(next(tmp_path.glob("*.eml")).read_text())
        assert eml["List-Unsubscribe"] == "<https://u/unsub?t=1>"
        assert eml["List-Unsubscribe-Post"] == "List-Unsubscribe=One-Click"

    def test_ses_sends_raw_message(self):
        class FakeSES:
            def send_email(self, **kwargs):
                self.kwargs = kwargs

        fake = FakeSES()
        SESSender("jobs@example.org", client=fake).send(self.MESSAGE)
        assert fake.kwargs["FromEmailAddress"] == "jobs@example.org"
        assert fake.kwargs["Destination"] == {"ToAddresses": ["someone@example.com"]}
        raw = email.message_from_bytes(fake.kwargs["Content"]["Raw"]["Data"])
        assert raw["Subject"] == "Jobs" and raw["List-Unsubscribe"]

    def test_sender_choice(self, monkeypatch):
        assert isinstance(get_sender("outbox"), OutboxSender)
        monkeypatch.setattr(settings, "email_from", None)
        with pytest.raises(ValueError):
            get_sender("ses")
        monkeypatch.setattr(settings, "email_from", "jobs@example.org")
        assert isinstance(get_sender("ses"), SESSender)
        with pytest.raises(ValueError):
            get_sender("pigeon")


class TestScript:
    @pytest.fixture
    def script(self, monkeypatch):
        sys.path.insert(0, str(ROOT / "scripts"))
        import send_digests

        monkeypatch.setattr(send_digests, "configure_logging", lambda: None)
        return send_digests

    def test_needs_accounts_enabled(self, script, monkeypatch):
        monkeypatch.setattr(settings, "accounts_enabled", False)
        monkeypatch.setattr(sys, "argv", ["send_digests.py"])
        assert script.main() == 1

    def test_send_needs_public_url(self, script, monkeypatch):
        monkeypatch.setattr(settings, "accounts_enabled", True)
        monkeypatch.setattr(settings, "public_base_url", None)
        monkeypatch.setattr(sys, "argv", ["send_digests.py", "--send"])
        assert script.main() == 1

    def test_preview_writes_outbox(self, script, services, monkeypatch, tmp_path, capsys):
        _user(services, "1")
        monkeypatch.setattr(settings, "accounts_enabled", True)
        monkeypatch.setattr(settings, "email_outbox_dir", str(tmp_path / "outbox"))
        monkeypatch.setattr(script, "build_services", lambda: services)
        monkeypatch.setattr(sys, "argv", ["send_digests.py"])
        assert script.main() == 0
        assert "1 emails previewed" in capsys.readouterr().out
        assert list((tmp_path / "outbox").glob("*.html"))
