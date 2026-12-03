"""Machine-checked dependency direction, SQL ownership, and one-way supervision."""

import ast
import re
import unittest
from graphlib import TopologicalSorter
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
MODULES = {p.stem: ast.parse(p.read_text(encoding="utf-8")) for p in SCRIPTS.glob("*.py")}


def dependencies(tree):
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            name = (node.module or "").removeprefix("scripts.")
            if name in MODULES:
                yield name
            elif not name or name == "scripts":
                yield from (alias.name for alias in node.names if alias.name in MODULES)
        if isinstance(node, ast.Import):
            yield from (alias.name.removeprefix("scripts.") for alias in node.names
                        if alias.name.removeprefix("scripts.") in MODULES)


OWNERS = {
    "research_memory": "projects runs hypotheses updates seen findings imports",
    "research_runtime": "ticks sessions resource_events effects",
    "research_trials": "executed_trials",
    "research_governance": "governance_events",
    "research_schema": "migrations",
}
WRITE = re.compile(r"\b(?:insert(?:\s+or\s+\w+)?\s+into|replace\s+into|update(?:\s+or\s+\w+)?|delete\s+from)\s+(research_\w+)", re.I)


class ArchitectureTests(unittest.TestCase):
    def test_module_graph_has_no_cycles_or_back_edges_into_cli(self):
        graph = {name: set(dependencies(tree)) for name, tree in MODULES.items()}
        tuple(TopologicalSorter(graph).static_order())
        facades = {"research_explore", "research_sources", "research_program"}
        for name, imports in graph.items():
            # The operator's paired evaluation intentionally supports frozen PR 4.
            if name != "research_evaluation":
                self.assertFalse(imports & facades, (name, imports & facades))
        for name in ("research_policy", "research_strategy", "research_synthesis", "research_evidence",
                     "research_investigation", "research_planning", "research_outcomes", "research_domain"):
            forbidden = {"research_runtime", "research_memory", "research_cloud", "research_retrieval",
                         "research_dashboard", "research_checkpoint", "research_program", "research_reports"}
            self.assertFalse(graph[name] & forbidden, (name, graph[name] & forbidden))
        self.assertFalse(graph["research_retrieval"] & {"research_cloud", "research_transport"})
        self.assertFalse(graph["research_cloud"] & {"research_retrieval", "collect_cv_papers"})
        self.assertFalse(graph["research_governance"] & {"research_program", "research_memory", "research_runtime"})
        self.assertFalse(graph["research_strategy"] & {"research_governance", "research_experiments"})

    def test_every_persistent_table_has_one_writer(self):
        owners = {"research_" + table: module for module, tables in OWNERS.items() for table in tables.split()}
        for module, tree in MODULES.items():
            for node in ast.walk(tree):
                if isinstance(node, ast.Constant) and isinstance(node.value, str):
                    for table in WRITE.findall(node.value):
                        self.assertEqual(owners.get(table.lower()), module, (table, module))
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in {
                        "execute", "executemany", "executescript"} and module.startswith("research_"):
                    if module in {"research_program", "research_evaluation", "research_retrieval"}:
                        self.assertIsInstance(node.args[0], ast.Constant, module)
                    if module not in {*OWNERS, "research_checkpoint", "research_program",
                                      "research_evaluation", "research_retrieval"}:
                        self.fail(f"{module} accessed SQLite outside a storage boundary")
        sql = "\n".join(p.read_text(encoding="utf-8") for p in (ROOT / "resources/migrations").glob("*.sql"))
        names = re.findall(r"CREATE TABLE (?:IF NOT EXISTS )?(research_\w+)", sql, re.I)
        self.assertEqual(set(names) | {"research_migrations"}, set(owners))
