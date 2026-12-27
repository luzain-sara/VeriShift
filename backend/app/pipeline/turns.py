"""Share one proposal budget between surviving mutants: one attempt each, round after round."""
from collections import Counter

from .contracts import BudgetExceeded


def rule_diverse(mutants) -> list:
    """Survivors, the first of every rule before any rule's second."""
    seen: Counter = Counter()
    ranked = []
    for index, mutant in enumerate(m for m in mutants if m.status == "survived"):
        key = tuple(sorted(mutant.rule_ids)) or (mutant.id,)
        ranked.append((seen[key], index, mutant))
        seen[key] += 1
    return [mutant for *_, mutant in sorted(ranked, key=lambda item: item[:2])]


def take_turns(mutants, work) -> list[str]:
    """`work(mutant)` is a generator that yields, after each attempt, whether the mutant is resolved.
    Returns the ids still unresolved and unfinished when the budget ran out (empty otherwise)."""
    queue = [[mutant.id, work(mutant), False] for mutant in rule_diverse(mutants)]
    while queue:
        for item in list(queue):
            try:
                item[2] = next(item[1])
            except StopIteration:
                queue.remove(item)
            except BudgetExceeded:
                return [name for name, _, resolved in queue if not resolved]
    return []
