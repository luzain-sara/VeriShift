"""Static dependency graph and migration order."""
from app.projects.graph import build_graph
from tests.test_pipeline_runtime import api, gemini  # noqa: F401  (fixtures)


def program(name: str, body: str = "") -> str:
    return f"IDENTIFICATION DIVISION.\nPROGRAM-ID. {name}.\nPROCEDURE DIVISION.\n{body}    STOP RUN.\n"


def steps(graph) -> list[list[str]]:
    return [[p["path"] for p in step["programs"]] for step in graph["migration_order"]]


def entry(graph, path: str) -> dict:
    return next(p for step in graph["migration_order"] for p in step["programs"] if p["path"] == path)


def test_callees_come_first_and_copybook_calls_belong_to_the_includer():
    graph = build_graph({"MAIN.cbl": program("MAIN", '    CALL "RATES".\n    CALL "ROUNDER".\n'),
                         "RATES.cbl": program("RATES", "    COPY SHARED.\n"),
                         "SHARED.cpy": '    CALL "ROUNDER".\n', "ROUNDER.cbl": program("ROUNDER")})
    assert steps(graph) == [["ROUNDER.cbl"], ["RATES.cbl"], ["MAIN.cbl"]]
    assert entry(graph, "RATES.cbl")["calls"] == ["ROUNDER.cbl"]
    assert entry(graph, "RATES.cbl")["copybooks"] == ["SHARED.cpy"]
    assert entry(graph, "ROUNDER.cbl")["supported"] is True
    assert entry(graph, "MAIN.cbl")["supported"] is True  # its CALLs can be linked
    assert entry(graph, "MAIN.cbl")["blocked_dependencies"] == []
    assert graph["call_cycles"] == [] and graph["copy_cycles"] == [] and graph["order_complete"] is True


def test_cycles_are_grouped_and_reported():
    graph = build_graph({"A.cbl": program("A", '    CALL "B".\n'), "B.cbl": program("B", '    CALL "A".\n'),
                         "C.cbl": program("C", '    CALL "A".\n'), "X.cpy": "    COPY Y.\n", "Y.cpy": "    COPY X.\n"})
    assert graph["call_cycles"] == [["A.cbl", "B.cbl"]] and graph["copy_cycles"] == [["X.cpy", "Y.cpy"]]
    assert steps(graph) == [["A.cbl", "B.cbl"], ["C.cbl"]] and graph["migration_order"][0]["cycle"] is True
    assert "call_cycle" in entry(graph, "A.cbl")["reasons"]


def test_unresolved_references_mark_the_order_incomplete():
    graph = build_graph({"A.cbl": program("A", '    CALL "NOWHERE".\n    CALL WS-NAME.\n    COPY GONE.\n')})
    assert {u["code"] for u in graph["unresolved"]} == {"missing_call", "dynamic_call", "missing_copybook"}
    assert graph["order_complete"] is False and entry(graph, "A.cbl")["supported"] is False


def test_a_long_chain_does_not_recurse():
    files = {f"P{i}.cbl": program(f"P{i}", f'    CALL "P{i + 1}".\n' if i < 199 else "") for i in range(200)}
    assert steps(build_graph(files))[0] == ["P199.cbl"]


def test_graph_route(api):
    project = api.post("/api/projects", json={"name": "g"}).json()["id"]
    assert api.get(f"/api/projects/{project}/graph").status_code == 404
    api.post(f"/api/projects/{project}/import",
             json={"files": [{"path": "A.cbl", "content": program("A")}]})
    body = api.get(f"/api/projects/{project}/graph").json()
    assert body["nodes"][0] == {"path": "A.cbl", "kind": "program", "program_ids": ["A"], "entry_point": True}
    assert steps(body) == [["A.cbl"]]
