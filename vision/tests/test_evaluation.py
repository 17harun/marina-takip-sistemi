from datetime import datetime, timedelta

from liman_vision.evaluation import Passage, evaluate, format_report

T0 = datetime(2026, 11, 1, 8, 0, 0)


def p(cam, sec, direction="entry", cls="yat"):
    return Passage(cam, T0 + timedelta(seconds=sec), direction, cls)


def test_perfect_match():
    gt = [p("kamera1", 10), p("kamera2", 20, "exit")]
    r = evaluate(gt, list(gt))
    assert r.recall == 1.0
    assert r.false_rate == 0.0
    assert r.direction_accuracy == 1.0


def test_missed_false_and_duplicate():
    gt = [p("kamera1", 10), p("kamera1", 100)]
    pred = [p("kamera1", 12), p("kamera1", 14), p("kamera1", 500)]  # 14 = mükerrer, 500 = yanlış
    r = evaluate(gt, pred, tolerance_s=10)
    assert len(r.matched) == 1
    assert r.recall == 0.5
    assert len(r.false) == 2
    assert len(r.missed) == 1


def test_camera_must_match():
    r = evaluate([p("kamera1", 10)], [p("kamera2", 10)])
    assert r.matched == []


def test_wrong_direction_and_class_counted_separately():
    r = evaluate([p("kamera1", 10, "entry", "yat")], [p("kamera1", 11, "exit", "bot")])
    assert r.recall == 1.0
    assert r.direction_accuracy == 0.0
    assert r.class_accuracy == 0.0
    assert "Yönü hatalı" in format_report(r, 10)


def test_closest_pair_wins():
    gt = [p("kamera1", 10), p("kamera1", 18)]
    pred = [p("kamera1", 17)]
    r = evaluate(gt, pred, tolerance_s=10)
    assert r.matched[0][0].timestamp == T0 + timedelta(seconds=18)
