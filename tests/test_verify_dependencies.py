import unittest
from logic_studio_mcp.verify.model import Case
from logic_studio_mcp.verify.registry import expand_with_dependencies, order_cases
from logic_studio_mcp.verify.runner import _failure_cause_bucket


class TestVerifyDependencies(unittest.TestCase):
    def test_topological_order_places_dependencies_first(self) -> None:
        c_dep = Case(tool="dep", run=lambda ctx: None, order=80)
        c_child = Case(tool="child", run=lambda ctx: None, order=10, depends_on=("dep",))
        c_grand = Case(tool="grand", run=lambda ctx: None, order=5, depends_on=("child",))
        ordered = [c.tool for c in order_cases([c_grand, c_child, c_dep])]
        self.assertEqual(ordered, ["dep", "child", "grand"])

    def test_cycle_rejected(self) -> None:
        a = Case(tool="a", run=lambda ctx: None, depends_on=("b",))
        b = Case(tool="b", run=lambda ctx: None, depends_on=("a",))
        with self.assertRaises(ValueError):
            order_cases([a, b])

    def test_expand_subset_includes_transitive_prerequisites(self) -> None:
        cases = {
            "insert_plugin": Case(tool="insert_plugin", run=lambda ctx: None),
            "open_plugin": Case(tool="open_plugin", run=lambda ctx: None, depends_on=("insert_plugin",)),
            "close_plugin_windows": Case(tool="close_plugin_windows", run=lambda ctx: None, depends_on=("open_plugin",)),
        }
        exp = expand_with_dependencies(["close_plugin_windows"], cases)
        self.assertEqual(exp, ["insert_plugin", "open_plugin", "close_plugin_windows"])

    def test_blocked_never_counts_toward_circuit_breaker(self) -> None:
        self.assertIsNone(_failure_cause_bucket({"status": "blocked", "reason": "blocked by insert_plugin"}))


if __name__ == "__main__":
    unittest.main()