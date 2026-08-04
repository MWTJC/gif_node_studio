from anime_gif_node_studio.engine import ExecutionGraph, NodeStatus


def test_run_to_executes_dirty_ancestors_in_topological_order():
    calls: list[str] = []
    graph = ExecutionGraph()
    graph.add_node("source", lambda _inputs, _params: calls.append("source") or "manifest")
    graph.add_node("format", lambda inputs, _params: calls.append("format") or inputs[0] + ":frames")
    graph.add_node("export", lambda inputs, _params: calls.append("export") or inputs[0] + ":gif")
    graph.connect("source", "format")
    graph.connect("format", "export")

    assert graph.run_to("export") == "manifest:frames:gif"
    assert calls == ["source", "format", "export"]
    calls.clear()
    graph.run_to("export")
    assert calls == []


def test_parameter_change_dirties_node_and_descendants_only():
    graph = ExecutionGraph()
    for name in ("a", "b", "c", "unrelated"):
        graph.add_node(name, lambda _i, _p, n=name: n)
    graph.connect("a", "b")
    graph.connect("b", "c")
    graph.run_to("c")
    graph.run_to("unrelated")

    graph.set_params("b", {"amount": 2})
    assert graph.status("a") is NodeStatus.CLEAN
    assert graph.status("b") is NodeStatus.DIRTY
    assert graph.status("c") is NodeStatus.DIRTY
    assert graph.status("unrelated") is NodeStatus.CLEAN


def test_cycle_is_rejected():
    graph = ExecutionGraph()
    graph.add_node("a", lambda _i, _p: None)
    graph.add_node("b", lambda _i, _p: None)
    graph.connect("a", "b")
    try:
        graph.connect("b", "a")
    except ValueError as exc:
        assert "cycle" in str(exc).lower()
    else:
        raise AssertionError("cycle should be rejected")
