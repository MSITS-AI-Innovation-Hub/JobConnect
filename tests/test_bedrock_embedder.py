"""
Tests for the Amazon Bedrock embedder, using a fake bedrock-runtime client (no AWS calls).
"""

import io
import json
import sys
from pathlib import Path

import numpy as np
import pytest
from sqlalchemy import select

from jobconnect.config import settings
from jobconnect.jobs.ingest import ingest
from jobconnect.jobs.models import JobEmbedding
from jobconnect.jobs.repository import JobRepository
from jobconnect.jobs.sources.fixture_source import FixtureJobSource
from jobconnect.matching.bedrock_embedder import (
    MAX_INPUT_CHARS,
    NOVA_MAX_CHARS,
    NOVA_MODEL_ID,
    TITAN_MODEL_ID,
    BedrockEmbedder,
    BedrockNotConfiguredError,
)
from jobconnect.matching.embeddings import (
    EmbeddingModelNotFoundError,
    HashingEmbedder,
    SentenceTransformerEmbedder,
    get_embedder,
    refresh_job_embeddings,
)
from jobconnect.matching.rank import JobRecommender
from jobconnect.resumes.parse_profile import parse_resume

FIXTURES_DIR = Path(__file__).parent.parent / "data" / "fixtures"


class FakeBedrockClient:
    """Answers invoke_model like Nova or Titan V2, with bag-of-words vectors so similarity is
    real."""

    def __init__(self, error=None):
        self.calls = []
        self.error = error
        self._words = HashingEmbedder()

    def invoke_model(self, modelId, body, contentType, accept):  # noqa: N803 (boto3 names)
        self.calls.append({"modelId": modelId, "body": json.loads(body),
                           "contentType": contentType, "accept": accept})
        if self.error:
            raise self.error
        request = json.loads(body)
        if "inputText" in request:  # Titan
            text, dimensions = request["inputText"], request["dimensions"]
        else:  # Nova
            params = request["singleEmbeddingParams"]
            text, dimensions = params["text"]["value"], params["embeddingDimension"]
        words = self._words.embed([text])[0]
        vector = (np.resize(words, dimensions) * 3.0).tolist()  # not unit length on purpose
        if "inputText" in request:
            payload = {"embedding": vector, "inputTextTokenCount": 10}
        else:
            payload = {"embeddings": [{"embeddingType": "TEXT", "embedding": vector}]}
        return {"body": io.BytesIO(json.dumps(payload).encode())}


class FakeClientError(Exception):
    """Shaped like botocore's ClientError."""

    def __init__(self, code):
        super().__init__(code)
        self.response = {"Error": {"Code": code, "Message": "fake"}}


class NoCredentialsError(Exception):
    """Same class name as botocore's."""


def _embedder(client=None, **kwargs):
    return BedrockEmbedder(region="us-east-1", client=client or FakeBedrockClient(), **kwargs)


class TestRequests:
    def test_nova_is_default(self):
        assert _embedder().model_id == NOVA_MODEL_ID

    def test_nova_job_request_body(self):
        client = FakeBedrockClient()
        _embedder(client, dimensions=384).embed(["Registered nurse"])
        call = client.calls[0]
        assert call["modelId"] == NOVA_MODEL_ID
        assert call["body"] == {
            "schemaVersion": "nova-multimodal-embed-v1",
            "taskType": "SINGLE_EMBEDDING",
            "singleEmbeddingParams": {
                "embeddingPurpose": "GENERIC_INDEX",
                "embeddingDimension": 384,
                "text": {"truncationMode": "END", "value": "Registered nurse"},
            },
        }

    def test_nova_resume_uses_retrieval_purpose(self):
        client = FakeBedrockClient()
        _embedder(client).embed_query(["Registered nurse"])
        purpose = client.calls[0]["body"]["singleEmbeddingParams"]["embeddingPurpose"]
        assert purpose == "TEXT_RETRIEVAL"

    def test_nova_long_text_cut_to_limit(self):
        client = FakeBedrockClient()
        _embedder(client).embed(["x" * (NOVA_MAX_CHARS + 500)])
        text = client.calls[0]["body"]["singleEmbeddingParams"]["text"]["value"]
        assert len(text) == NOVA_MAX_CHARS

    def test_titan_request_body(self):
        client = FakeBedrockClient()
        _embedder(client, model_id=TITAN_MODEL_ID, dimensions=512).embed(["Registered nurse"])
        call = client.calls[0]
        assert call["modelId"] == TITAN_MODEL_ID
        assert call["body"] == {"inputText": "Registered nurse", "dimensions": 512,
                                "normalize": True}
        assert call["contentType"] == call["accept"] == "application/json"

    def test_one_request_per_text_and_unit_vectors(self):
        client = FakeBedrockClient()
        vectors = _embedder(client).embed(["nurse", "truck driver", "welder"])
        assert vectors.shape == (3, 1024)
        assert vectors.dtype == np.float32
        assert np.allclose(np.linalg.norm(vectors, axis=1), 1.0, atol=1e-5)
        assert len(client.calls) == 3

    def test_empty_text_is_not_sent(self):
        client = FakeBedrockClient()
        vectors = _embedder(client).embed(["   "])
        assert not vectors.any()
        assert client.calls == []

    def test_empty_list(self):
        assert _embedder().embed([]).shape == (0, 1024)

    def test_titan_long_text_truncated(self):
        client = FakeBedrockClient()
        _embedder(client, model_id=TITAN_MODEL_ID).embed(["x" * (MAX_INPUT_CHARS + 500)])
        assert len(client.calls[0]["body"]["inputText"]) == MAX_INPUT_CHARS


class TestConfiguration:
    def test_name_includes_dimensions(self):
        assert _embedder(dimensions=256).name == f"{NOVA_MODEL_ID}/256"

    @pytest.mark.parametrize("model_id, dimensions, ok", [
        (NOVA_MODEL_ID, 3072, True), (NOVA_MODEL_ID, 512, False),
        (TITAN_MODEL_ID, 512, True), (TITAN_MODEL_ID, 384, False),
    ])
    def test_dimensions_checked_per_model(self, model_id, dimensions, ok):
        if ok:
            _embedder(model_id=model_id, dimensions=dimensions)
        else:
            with pytest.raises(ValueError):
                _embedder(model_id=model_id, dimensions=dimensions)

    def test_score_range_per_model(self, monkeypatch):
        monkeypatch.setattr(settings, "bedrock_similarity_floor", None)
        monkeypatch.setattr(settings, "bedrock_similarity_ceiling", None)
        nova = _embedder()
        assert (nova.similarity_floor, nova.similarity_ceiling) == (0.33, 0.60)
        assert nova.to_score(0.30) == 0.0 and nova.to_score(0.62) == 1.0
        titan = _embedder(model_id=TITAN_MODEL_ID)
        assert (titan.similarity_floor, titan.similarity_ceiling) == (0.15, 0.70)

    def test_score_range_from_settings(self, monkeypatch):
        monkeypatch.setattr(settings, "bedrock_similarity_floor", 0.2)
        monkeypatch.setattr(settings, "bedrock_similarity_ceiling", 0.6)
        embedder = _embedder()
        assert embedder.to_score(0.4) == pytest.approx(0.5)

    def test_bad_score_range_from_settings_uses_defaults(self, monkeypatch):
        monkeypatch.setattr(settings, "bedrock_similarity_floor", 0.5)
        monkeypatch.setattr(settings, "bedrock_similarity_ceiling", 0.5)
        embedder = _embedder()
        assert (embedder.similarity_floor, embedder.similarity_ceiling) == (0.33, 0.60)

    def test_missing_region(self, monkeypatch):
        monkeypatch.setattr(settings, "bedrock_region", None)
        monkeypatch.setattr(settings, "aws_region", None)
        with pytest.raises(BedrockNotConfiguredError, match="no region"):
            BedrockEmbedder().embed(["nurse"])

    def test_missing_boto3(self, monkeypatch):
        monkeypatch.setitem(sys.modules, "boto3", None)
        with pytest.raises(BedrockNotConfiguredError, match="boto3"):
            BedrockEmbedder(region="us-east-1").embed(["nurse"])

    def test_setup_error_is_a_model_not_found_error(self):
        # Scripts already handle EmbeddingModelNotFoundError with a clear message.
        assert issubclass(BedrockNotConfiguredError, EmbeddingModelNotFoundError)


class TestErrors:
    @pytest.mark.parametrize(
        "error",
        [FakeClientError("AccessDeniedException"), FakeClientError("ResourceNotFoundException"),
         FakeClientError("UnrecognizedClientException"), NoCredentialsError()],
    )
    def test_setup_errors(self, error):
        with pytest.raises(BedrockNotConfiguredError):
            _embedder(FakeBedrockClient(error=error)).embed(["nurse"])

    def test_other_errors_pass_through(self):
        error = FakeClientError("ThrottlingException")
        with pytest.raises(FakeClientError):
            _embedder(FakeBedrockClient(error=error)).embed(["nurse"])


class TestFactory:
    def test_providers(self):
        assert isinstance(get_embedder("local"), SentenceTransformerEmbedder)
        assert isinstance(get_embedder("hashing"), HashingEmbedder)
        assert isinstance(get_embedder("BEDROCK"), BedrockEmbedder)

    def test_default_from_settings(self, monkeypatch):
        monkeypatch.setattr(settings, "embedding_provider", "hashing")
        assert isinstance(get_embedder(), HashingEmbedder)

    def test_unknown_provider(self):
        with pytest.raises(ValueError):
            get_embedder("openai")


class TestWithRanker:
    def test_vectors_stored_separately_per_model(self):
        repo = JobRepository.from_url("sqlite://")
        ingest(FixtureJobSource(), repo)
        assert refresh_job_embeddings(repo, HashingEmbedder()) == 35
        assert refresh_job_embeddings(repo, _embedder()) == 35
        assert refresh_job_embeddings(repo, _embedder()) == 0  # unchanged text is not resent
        with repo.session() as session:
            models = {e.model for e in session.scalars(select(JobEmbedding))}
        assert models == {"hashing-bow-v1", f"{NOVA_MODEL_ID}/1024"}

    def test_recommends_with_bedrock_vectors(self):
        repo = JobRepository.from_url("sqlite://")
        ingest(FixtureJobSource(), repo)
        profile = parse_resume((FIXTURES_DIR / "sample_resume_nurse.txt").read_text())
        client = FakeBedrockClient()
        result = JobRecommender(repo, _embedder(client)).recommend(profile, top_k=3)
        assert result.embedding_model == f"{NOVA_MODEL_ID}/1024"
        purposes = [c["body"]["singleEmbeddingParams"]["embeddingPurpose"] for c in client.calls]
        assert purposes.count("TEXT_RETRIEVAL") == 1  # the resume; every job is GENERIC_INDEX
        assert purposes.count("GENERIC_INDEX") == 35
        assert result.matches[0].job.id == "fixture:MS-RN-006"
        assert result.matches[0].semantic_similarity is not None


class TooLongClient(FakeBedrockClient):
    """Rejects input longer than a limit, like Bedrock's token limit."""

    def __init__(self, limit):
        super().__init__()
        self.limit = limit

    def invoke_model(self, modelId, body, contentType, accept):  # noqa: N803 (boto3 names)
        if len(json.loads(body)["inputText"]) > self.limit:
            self.calls.append({"body": json.loads(body)})
            raise FakeClientError("ValidationException")
        return super().invoke_model(modelId, body, contentType, accept)


class TestLongInput:
    def test_retries_once_at_half_length(self):
        client = TooLongClient(limit=MAX_INPUT_CHARS // 2)
        vector = _embedder(client, model_id=TITAN_MODEL_ID).embed(["x" * MAX_INPUT_CHARS])[0]
        assert np.linalg.norm(vector) == pytest.approx(1.0, abs=1e-5)
        assert [len(c["body"]["inputText"]) for c in client.calls] == [
            MAX_INPUT_CHARS, MAX_INPUT_CHARS // 2
        ]

    def test_gives_up_after_one_retry(self):
        client = TooLongClient(limit=100)
        with pytest.raises(FakeClientError):
            _embedder(client, model_id=TITAN_MODEL_ID).embed(["x" * MAX_INPUT_CHARS])
        assert len(client.calls) == 2

    def test_short_text_validation_error_not_retried(self):
        client = FakeBedrockClient(error=FakeClientError("ValidationException"))
        with pytest.raises(FakeClientError):
            _embedder(client).embed(["nurse"])
        assert len(client.calls) == 1


class TestClientCredentials:
    @pytest.fixture
    def captured(self, monkeypatch):
        boto3 = pytest.importorskip("boto3")
        calls = []
        monkeypatch.setattr(boto3, "client", lambda service, **kw: calls.append((service, kw)))
        monkeypatch.setattr(settings, "aws_access_key_id", None)
        monkeypatch.setattr(settings, "aws_secret_access_key", None)
        monkeypatch.setattr(settings, "aws_session_token", None)
        return calls

    def test_default_credential_chain(self, captured):
        BedrockEmbedder(region="us-east-1")._get_client()
        service, kwargs = captured[0]
        assert service == "bedrock-runtime"
        assert kwargs["region_name"] == "us-east-1"
        config = kwargs["config"]
        assert (config.connect_timeout, config.read_timeout) == (3, 10)
        assert config.retries["max_attempts"] == 3
        assert "aws_access_key_id" not in kwargs  # boto3 finds role, SSO, or profile keys

    def test_explicit_keys_with_session_token(self, captured, monkeypatch):
        monkeypatch.setattr(settings, "aws_access_key_id", "test-key-id")
        monkeypatch.setattr(settings, "aws_secret_access_key", "test-secret")
        monkeypatch.setattr(settings, "aws_session_token", "test-token")
        BedrockEmbedder(region="us-east-1")._get_client()
        kwargs = captured[0][1]
        assert kwargs["aws_access_key_id"] == "test-key-id"
        assert kwargs["aws_session_token"] == "test-token"


class TestBedrockApiKey:
    def test_key_from_settings_sent_as_bearer_token(self, monkeypatch):
        """Uses real botocore and stops the request just before it leaves the machine."""
        pytest.importorskip("boto3")
        from botocore.awsrequest import AWSResponse

        monkeypatch.delenv("AWS_BEARER_TOKEN_BEDROCK", raising=False)
        for name in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_PROFILE"):
            monkeypatch.delenv(name, raising=False)
        monkeypatch.setenv("AWS_SHARED_CREDENTIALS_FILE", "/nonexistent")
        monkeypatch.setattr(settings, "aws_access_key_id", None)
        monkeypatch.setattr(settings, "aws_secret_access_key", None)
        monkeypatch.setattr(settings, "aws_bearer_token_bedrock", "test-bedrock-key")

        embedder = BedrockEmbedder(model_id=TITAN_MODEL_ID, region="us-east-1")
        client = embedder._get_client()
        sent = {}

        payload = json.dumps({"embedding": [1.0] * 1024, "inputTextTokenCount": 1}).encode()

        class Raw(io.BytesIO):
            def stream(self, *args, **kwargs):
                yield self.read()

        def intercept(request, **kwargs):
            sent["auth"] = request.headers.get("Authorization")
            sent["url"] = request.url
            return AWSResponse(request.url, 200, {"Content-Type": "application/json"}, Raw(payload))

        client.meta.events.register("before-send.bedrock-runtime.InvokeModel", intercept)
        vector = embedder.embed(["nurse"])[0]
        auth = sent["auth"]
        auth = auth.decode() if isinstance(auth, bytes) else auth
        assert auth == "Bearer test-bedrock-key"
        assert "bedrock-runtime.us-east-1" in sent["url"]
        assert vector.shape == (1024,)


def test_prepare_creates_client_without_a_request(monkeypatch):
    boto3 = pytest.importorskip("boto3")
    created = []
    monkeypatch.setattr(boto3, "client", lambda service, **kw: created.append(service) or object())
    BedrockEmbedder(region="us-east-1").prepare()
    assert created == ["bedrock-runtime"]
