"""Tests for ranking evaluation against graded labels."""

import pytest

from jobconnect.matching.evaluation import RankingScore, mean_score, score_ranking

LABELS = {"a": 3, "b": 2, "c": 1, "d": 0}


def test_best_order_scores_one():
    score = score_ranking(["a", "b", "c", "d"], LABELS, k=4)
    assert score == RankingScore(ndcg=1.0, precision=0.5, weak=2, unjudged=0)


def test_worse_order_scores_lower():
    assert score_ranking(["d", "c", "b", "a"], LABELS, k=4).ndcg < 1.0
    assert score_ranking(["b", "a"], LABELS, k=2).ndcg < score_ranking(["a", "b"], LABELS,
                                                                      k=2).ndcg


def test_unjudged_jobs_count_as_zero_and_are_reported():
    score = score_ranking(["x", "a"], LABELS, k=2)
    assert score.unjudged == 1 and score.weak == 0
    assert score.precision == 0.5
    assert score.ndcg == pytest.approx(score_ranking(["d", "a"], LABELS, k=2).ndcg)


def test_short_ranking_and_no_labels():
    assert score_ranking(["a"], LABELS, k=10).precision == 0.1
    assert score_ranking(["a"], {}, k=10).ndcg == 0.0


def test_mean_score():
    total = mean_score([RankingScore(1.0, 0.5, 1, 0), RankingScore(0.5, 0.25, 2, 3)])
    assert total == RankingScore(0.75, 0.375, 3, 3)
    assert mean_score([]) == RankingScore(0.0, 0.0, 0, 0)
