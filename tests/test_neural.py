import random
import time
from pathlib import Path

import pytest

torch = pytest.importorskip("torch")


def test_real_neural_handoff_preserves_full_evidence():
    from helpcat import ParserEngine, parse_help
    from helpcat.neural import LineModel, NeuralTagger

    model = LineModel()
    with torch.no_grad():
        model.head.weight.zero_()
        model.head.bias.fill_(-20)
        model.head.bias[2] = 20
    text = "Options:\n  --name NAME  " + "é" * 100
    cat = parse_help(text, command_path=("demo",), engine=ParserEngine(tagger=NeuralTagger(model)))
    assert cat["source"]["canonical_text"] == text
    assert cat["flags"][0]["description"]["value"] == "é" * 100
    assert cat["flags"][0]["arity"]["value"] == "required"


def test_rules_backstop_changes_only_missing_option_labels():
    from helpcat.hybrid import RulesOptionBackstop

    class Learned:
        def predict(self, lines):
            return [("prose", 0.8), ("prose", 0.6), ("prose", 0.7)]

    lines = ["Options:", "  --name NAME  A name", "  explanatory prose"]
    result = RulesOptionBackstop(Learned()).predict(lines)
    assert result == [
        ("prose", 0.8),
        ("option_declaration", 0.99),
        ("prose", 0.7),
    ]


def test_checkpoint_restores_optimizer_rng_and_next_step(tmp_path):
    from helpcat.neural import LineModel, tensor_batch
    from helpcat.features import extract_features
    from helpcat.training import save_checkpoint, restore_checkpoint

    torch.set_num_threads(2)
    torch.manual_seed(17)
    random.seed(17)
    model = LineModel()
    optimizer = torch.optim.AdamW(model.parameters(), lr=1e-3)
    inputs = tensor_batch([extract_features("Options:\n  -v  Details")])

    def step(m, opt):
        m.train()
        opt.zero_grad()
        logits = m(*inputs)
        loss = torch.nn.functional.cross_entropy(logits.reshape(-1, 10), torch.tensor([1, 2]))
        loss.backward()
        torch.nn.utils.clip_grad_norm_(m.parameters(), 1.0)
        opt.step()

    step(model, optimizer)
    path = tmp_path / "checkpoint.pt"
    session = {"seed": 17, "step": 1, "elapsed_seconds": 1.0, "code_revision": "test"}
    save_checkpoint(path, model, optimizer, session)
    expected_random = random.random()
    step(model, optimizer)
    recovered = LineModel()
    resumed_optimizer = torch.optim.AdamW(recovered.parameters(), lr=1e-3)
    state = restore_checkpoint(path, recovered, resumed_optimizer, expected_revision="test")
    assert state["step"] == 1
    assert random.random() == expected_random
    step(recovered, resumed_optimizer)
    for expected, actual in zip(model.parameters(), recovered.parameters()):
        assert torch.equal(expected, actual)
    with pytest.raises(ValueError, match="revision"):
        restore_checkpoint(path, recovered, resumed_optimizer, expected_revision="changed")


def test_explicit_neural_engine_loads_checkpoint_policy_and_feature_cache(tmp_path):
    import json
    from helpcat.engines import load_engine
    from helpcat.neural import LineModel
    from helpcat.training import save_checkpoint

    model = LineModel(use_cnn=False)
    optimizer = torch.optim.AdamW(model.parameters(), lr=1e-3)
    path = tmp_path / "checkpoint.pt"
    save_checkpoint(
        path,
        model,
        optimizer,
        {"seed": 17, "step": 0, "elapsed_seconds": 0.0, "code_revision": "test"},
    )
    policy = tmp_path / "policy.json"
    policy.write_text(
        json.dumps(
            {"engine": "neural", "version": "smoke-1", "threshold": 0.0, "calibrated": False}
        )
    )
    cache = tmp_path / "features"
    engine = load_engine("neural", model=path, policy=policy, cache=cache)
    assert engine.tagger.name == "neural"
    assert len(engine.tagger.predict(["Options:", "  -v  Details"])) == 2
    assert list(cache.glob("*.json"))
    assert not engine.calibrated


def test_neural_tagger_construction_does_not_change_global_threads():
    from helpcat.neural import LineModel, NeuralTagger

    before = torch.get_num_threads()
    NeuralTagger(LineModel(use_cnn=False))

    assert torch.get_num_threads() == before


def test_neural_engine_reports_malformed_checkpoint(tmp_path):
    import json
    from helpcat.engines import load_engine

    path = tmp_path / "malformed.pt"
    path.write_bytes(b"not a checkpoint")
    policy = tmp_path / "policy.json"
    policy.write_text(json.dumps({"engine": "neural", "threshold": 0.0}))

    with pytest.raises(ValueError, match="checkpoint"):
        load_engine("neural", model=path, policy=policy)


def test_neural_engine_rejects_checkpoint_with_missing_fields(tmp_path):
    import json
    from helpcat.engines import load_engine

    path = tmp_path / "incomplete.pt"
    torch.save({"version": 1}, path)
    policy = tmp_path / "policy.json"
    policy.write_text(json.dumps({"engine": "neural", "threshold": 0.0}))

    with pytest.raises(ValueError, match="checkpoint is missing required fields"):
        load_engine("neural", model=path, policy=policy)


def test_engine_rejects_malformed_policy_structure(tmp_path):
    import json
    from helpcat.engines import load_engine

    policy = tmp_path / "policy.json"
    policy.write_text(json.dumps(["neural", 0.5]))

    with pytest.raises(ValueError, match="policy"):
        load_engine("rules", policy=policy)


def test_feature_cache_is_rejected_for_non_neural_engines():
    from helpcat.engines import load_engine

    with pytest.raises(ValueError, match="only supported by the neural engine"):
        load_engine("rules", cache="unused")


@pytest.mark.parametrize("use_cnn", [True, False])
def test_neural_training_saves_and_resumes_seed_checkpoints(tmp_path, use_cnn):
    import torch

    from helpcat.core import LABELS
    from helpcat.training import train_neural_seed

    text = "usage: demo\nOptions:\n  --name NAME  A name"
    labels = ["usage", "section_heading", "option_declaration"]
    assert set(labels) <= set(LABELS)
    train = [(text, labels)]
    dev = [(text, labels)]

    first = train_neural_seed(
        train,
        dev,
        tmp_path,
        seed=17,
        code_revision="test",
        budget_seconds=60,
        checkpoint_seconds=10,
        threads=1,
        max_steps=1,
        use_cnn=use_cnn,
    )
    assert first["step"] == 1
    assert Path(first["best_checkpoint"]).exists()
    assert Path(first["latest_checkpoint"]).exists()
    saved = torch.load(first["best_checkpoint"], map_location="cpu", weights_only=True)
    assert saved["model_config"]["use_cnn"] is use_cnn

    resumed = train_neural_seed(
        train,
        dev,
        tmp_path,
        seed=17,
        code_revision="test",
        budget_seconds=60,
        checkpoint_seconds=10,
        threads=1,
        max_steps=1,
        resume=True,
        use_cnn=use_cnn,
    )
    assert resumed["step"] == 2
    with pytest.raises(ValueError, match="dataset mismatch"):
        train_neural_seed(
            [(text.replace("A name", "Another name"), labels)],
            dev,
            tmp_path,
            seed=17,
            code_revision="test",
            budget_seconds=60,
            checkpoint_seconds=10,
            threads=1,
            max_steps=1,
            resume=True,
            use_cnn=use_cnn,
        )


def test_neural_overfit_gate_requires_eight_pages_and_records_a_bounded_run(tmp_path):
    from helpcat.training import run_neural_overfit_gate

    text = "usage: demo"
    pages = [(text, ["usage"]) for _ in range(8)]
    report = run_neural_overfit_gate(
        pages,
        tmp_path,
        code_revision="test",
        page_ids=[f"page-{index}" for index in range(8)],
        budget_seconds=30,
        threads=1,
        max_steps=1,
    )

    assert report["steps"] == 1
    assert report["line_count"] == 8
    assert report["passed"] == (report["line_accuracy"] >= 0.995)
    assert report["evaluation_complete"]
    assert (tmp_path / "overfit-gate.json").exists()


def test_neural_evaluation_stops_at_an_expired_deadline():
    from helpcat.training import _evaluate

    pages = [(["usage"], [{"start": 0, "end": 1}])]
    with pytest.raises(TimeoutError, match="deadline"):
        _evaluate(object(), pages, deadline=time.monotonic() - 1)


def test_checkpoint_schedule_starts_after_restored_elapsed_time():
    from helpcat.training import _next_checkpoint_after

    assert _next_checkpoint_after(0, 600) == 600
    assert _next_checkpoint_after(600, 600) == 1200
    assert _next_checkpoint_after(3000.6, 600) == 3600
