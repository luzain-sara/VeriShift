"""Repository view over the static inventory: which program needs which, cycles, and an order for
modernizing them with callees first. Read from source text only. No CALL is executed, and a dynamic
or unresolved CALL means the graph may be missing edges, which the result says."""
from .dependencies import MAX_EDGES, cap_issues, inventory, resolve_module

# Every program is expanded to see whether it can be modernized, so the total is bounded too.
MAX_GRAPH_LINES = 2_000_000


def _components(nodes: list[str], edges: dict[str, set]) -> list[list[str]]:
    """Strongly connected components (Tarjan), each emitted after everything it depends on."""
    index, low, stack, on_stack, result = {}, {}, [], set(), []
    for root in nodes:
        if root in index:
            continue
        work = [(root, iter(sorted(edges.get(root, ()))))]
        index[root] = low[root] = len(index)
        stack.append(root)
        on_stack.add(root)
        while work:
            node, remaining = work[-1]
            child = next(remaining, None)
            if child is None:
                work.pop()
                if work:
                    low[work[-1][0]] = min(low[work[-1][0]], low[node])
                if low[node] == index[node]:
                    component = []
                    while not component or component[-1] != node:
                        component.append(stack.pop())
                        on_stack.discard(component[-1])
                    result.append(sorted(component))
            elif child not in index:
                index[child] = low[child] = len(index)
                stack.append(child)
                on_stack.add(child)
                work.append((child, iter(sorted(edges.get(child, ())))))
            elif child in on_stack:
                low[node] = min(low[node], index[child])
    return result


def _cycles(nodes: list[str], edges: dict[str, set]) -> list[list[str]]:
    return [c for c in _components(nodes, edges) if len(c) > 1 or c[0] in edges.get(c[0], ())]


def build_graph(files: dict[str, str]) -> dict:
    listing = inventory(files)
    copies: dict[str, set] = {}
    calls: dict[str, set] = {}
    for edge in listing["edges"]:
        if edge["status"] == "resolved":
            table = copies if edge["kind"] == "copy" else calls
            table.setdefault(edge["from"], set()).add(edge["to"][0])

    programs = [f["path"] for f in listing["files"] if f["kind"] == "program"]
    depends: dict[str, set] = {}
    copybooks: dict[str, list] = {}
    for program in programs:
        closure, pending = {program}, [program]
        while pending:
            for target in copies.get(pending.pop(), ()):
                if target not in closure:
                    closure.add(target)
                    pending.append(target)
        copybooks[program] = sorted(closure - {program})
        # A CALL written in a copybook belongs to every program that includes it.
        depends[program] = {t for path in closure for t in calls.get(path, ()) if t in programs and t != program}

    order, blocked, cache, lines, skipped = [], set(), {}, 0, 0
    for component in _components(programs, depends):
        members = set(component)
        entries = []
        for program in component:
            if lines >= MAX_GRAPH_LINES:  # not analyzed is never reported as supported
                supported, reasons = False, ["analysis_budget"]
                skipped += 1
            else:
                resolved = resolve_module(files, program, cache)
                lines += resolved["visited_lines"]
                supported, reasons = resolved["supported"], list(resolved["blocking_codes"])
            if len(component) > 1 and "call_cycle" not in reasons:
                reasons.append("call_cycle")
            waiting = sorted((depends[program] - members) & blocked)
            entries.append({"path": program, "supported": supported, "reasons": reasons,
                            "calls": sorted(depends[program]), "copybooks": copybooks[program],
                            "blocked_dependencies": waiting})
        if any(not e["supported"] or e["blocked_dependencies"] for e in entries):
            blocked |= members
        order.append({"step": len(order) + 1, "cycle": len(component) > 1, "programs": entries})

    unresolved = [i for i in listing["issues"]
                  if i["code"].startswith(("missing_", "ambiguous_", "dynamic_"))]
    return {"nodes": [{k: f[k] for k in ("path", "kind", "program_ids", "entry_point")} for f in listing["files"]],
            "edges": listing["edges"][:MAX_EDGES], "edges_total": len(listing["edges"]),
            "call_cycles": _cycles(programs, depends), "copy_cycles": _cycles(sorted(files), copies),
            "migration_order": order, "unresolved": cap_issues(unresolved), "unresolved_total": len(unresolved),
            "programs_not_analyzed": skipped, "order_complete": not unresolved and not skipped}
