"""Share one proposal budget between surviving mutants: one attempt each, round after round."""
from collections import Counter

from .contracts import Budget, BudgetExceeded


def _needed_afterwards(mutants, total: int, added: int) -> int:
    """The pipeline verifies a strengthened suite in full and scores its new cases against the mutants
    still alive."""
    return 2 * total + sum(mutant.status != "killed" for mutant in mutants) * added


def keep_for_reverification(budget: Budget, mutants, cases: int, added: int) -> None:
    """Call before trying one more input: the search must not spend what the follow-up needs."""
    attempt = 3  # COBOL, candidate and mutant
    needed = attempt + _needed_afterwards(mutants, cases + added + 1, added + 1)  # as if it is accepted
    if budget.used.get("executions", 0) + needed > budget.max_executions:
        raise BudgetExceeded("executions are held back for re-verification")


def room_for_own_check(budget: Budget, mutants, total: int, added: int) -> bool:
    """Whether the search can check its own suite and still leave the follow-up enough."""
    used = budget.used.get("executions", 0)
    return used + 2 * total + _needed_afterwards(mutants, total, added) <= budget.max_executions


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
