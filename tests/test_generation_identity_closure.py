"""A frozen generator binds its transitive helpers, with scoring repair isolated."""
import ast
from pathlib import Path

import pytest

from agentreview.research_v2 import shared_experiment


SOURCE_PATH = Path(shared_experiment.__file__)


def source_tree():
    tree = ast.parse(SOURCE_PATH.read_text(encoding="utf-8"))
    backend = next(node for node in tree.body
                   if isinstance(node, ast.ClassDef) and node.name == "APISharedBackend")
    return tree, backend


def method(backend, name):
    return next(node for node in backend.body
                if isinstance(node, ast.FunctionDef) and node.name == name)


def identity_for_source(monkeypatch, source):
    original = Path.read_text

    def read_text(path, *args, **kwargs):
        if path == SOURCE_PATH:
            return source
        return original(path, *args, **kwargs)

    with monkeypatch.context() as scoped:
        scoped.setattr(Path, "read_text", read_text)
        return shared_experiment.generation_identity()


@pytest.mark.parametrize("name", [
    "__init__", "output_tokens", "_authorize_human_snapshots", "_human_build",
    "client", "embedding", "_generate_paper", "_assess_pipeline",
    "_prepare_human_final_matching",
])
def test_generator_changes_include_transitive_host_helpers(monkeypatch, name):
    before = shared_experiment.generation_identity()
    tree, backend = source_tree()
    method(backend, name).body.insert(0, ast.parse(
        'raise RuntimeError("offline generator behavior change")').body[0])
    after = identity_for_source(monkeypatch, ast.unparse(ast.fix_missing_locations(tree)))
    assert after != before


def test_new_transitive_generator_helpers_are_bound_automatically(monkeypatch):
    tree, backend = source_tree()
    helper = ast.parse("def _new_generation_helper(self):\n    return 2048\n").body[0]
    backend.body.append(helper)
    method(backend, "output_tokens").body = ast.parse(
        "return self._new_generation_helper()").body
    before = identity_for_source(monkeypatch, ast.unparse(ast.fix_missing_locations(tree)))
    helper.body = ast.parse("return 1").body
    after = identity_for_source(monkeypatch, ast.unparse(ast.fix_missing_locations(tree)))
    assert after != before


def test_generator_import_binding_is_bound(monkeypatch):
    before = shared_experiment.generation_identity()
    tree, _ = source_tree()
    imported = next(node for node in tree.body if isinstance(node, ast.ImportFrom)
                    and node.module == "review")
    imported.module = "different_generator"
    after = identity_for_source(monkeypatch, ast.unparse(ast.fix_missing_locations(tree)))
    assert after != before


@pytest.mark.parametrize("name", [
    "validate", "reflection_client", "propose", "freeze", "write_report_input",
])
def test_non_generation_repairs_preserve_frozen_generator(monkeypatch, name):
    before = shared_experiment.generation_identity()
    tree, backend = source_tree()
    method(backend, name).body.insert(0, ast.parse(
        'raise RuntimeError("offline non-generation behavior change")').body[0])
    after = identity_for_source(monkeypatch, ast.unparse(ast.fix_missing_locations(tree)))
    assert after == before


def test_assess_scoring_repair_preserves_frozen_generator(monkeypatch):
    before = shared_experiment.generation_identity()
    tree, backend = source_tree()
    method(backend, "assess").body.append(ast.parse(
        'raise RuntimeError("offline scoring behavior change")').body[0])
    after = identity_for_source(monkeypatch, ast.unparse(ast.fix_missing_locations(tree)))
    assert after == before


def test_generator_binds_global_input_hash_verification(monkeypatch):
    before = shared_experiment.generation_identity()
    tree, _ = source_tree()
    bound = next(node for node in tree.body
                 if isinstance(node, ast.FunctionDef) and node.name == "bound")
    # This is the actual unsafe behavior: accept a frozen input path without
    # comparing its file hash with the externally bound expected hash.
    bound.body = ast.parse('return Path(value["path"]).resolve()').body
    after = identity_for_source(monkeypatch, ast.unparse(ast.fix_missing_locations(tree)))
    assert after != before


def test_new_transitive_global_helpers_are_bound_automatically(monkeypatch):
    tree, _ = source_tree()
    bound = next(node for node in tree.body
                 if isinstance(node, ast.FunctionDef) and node.name == "bound")
    helper = ast.parse("def _new_input_helper(value):\n    return value['path']\n").body[0]
    tree.body.append(helper)
    bound.body = ast.parse("return Path(_new_input_helper(value)).resolve()").body
    before = identity_for_source(monkeypatch, ast.unparse(ast.fix_missing_locations(tree)))
    helper.body = ast.parse("raise ValueError('changed input behavior')").body
    after = identity_for_source(monkeypatch, ast.unparse(ast.fix_missing_locations(tree)))
    assert after != before


def test_generator_binds_referenced_class_configuration(monkeypatch):
    before = shared_experiment.generation_identity()
    tree, backend = source_tree()
    human = next(node for node in backend.body if isinstance(node, ast.Assign)
                 and any(isinstance(target, ast.Name) and target.id == "human" for target in node.targets))
    human.value = ast.Constant(False)
    after = identity_for_source(monkeypatch, ast.unparse(ast.fix_missing_locations(tree)))
    assert after != before


@pytest.mark.parametrize("name", ["runtime_identity", "generation_identity"])
def test_identity_metadata_implementation_is_separate_from_generator(monkeypatch, name):
    before = shared_experiment.generation_identity()
    tree, _ = source_tree()
    function = next(node for node in tree.body
                    if isinstance(node, ast.FunctionDef) and node.name == name)
    function.body.insert(0, ast.parse(
        'raise RuntimeError("offline identity metadata change")').body[0])
    after = identity_for_source(monkeypatch, ast.unparse(ast.fix_missing_locations(tree)))
    assert after == before
