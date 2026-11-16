"""Consistency between the design dossier and the code."""
import importlib.util
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("check_classes", ROOT / "design/uml/check_classes.py")
check_classes = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check_classes)


@pytest.mark.parametrize("name", ["classes.puml", "classes_article.puml"])
def test_class_diagram_declares_every_type(name):
    assert check_classes.undeclared(ROOT / "design/uml" / name) == set()


def test_diagram_formula_matches_code():
    """The closed form written in the diagram and the README is the one the code computes."""
    from smas.utility import QuadraticComfortUtility
    rng = np.random.default_rng(0)
    for _ in range(200):
        w, a0, beta, ref = rng.uniform(0.5, 10), rng.uniform(10, 22), rng.uniform(0.1, 2), rng.uniform(18, 23)
        p_min, p_max, price = 0.0, rng.uniform(1, 6), rng.uniform(0, 3)
        u = QuadraticComfortUtility(weight=w, a0=a0, beta=beta, ref=ref, p_min=p_min, p_max=p_max)
        closed = float(np.clip((ref - a0) / beta - price / (2 * w * beta**2), p_min, p_max))
        assert u.best_response(price) == pytest.approx(closed, abs=1e-12)
    for f in ("design/uml/classes.puml", "design/README.md"):
        txt = (ROOT / f).read_text(encoding="utf-8")
        assert "clip(a_0 - price" not in txt and "clip(a₀ − π" not in txt, f
