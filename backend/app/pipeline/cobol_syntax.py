"""A parser for a documented SUBSET of COBOL: data items and PROCEDURE DIVISION control flow.

It builds a statement tree for rule extraction. It is not a compiler and validates nothing. Whatever
it cannot represent is recorded in `problems`; a program with a control-flow problem is "unreliable"
and no executable contract may be derived from it."""
from dataclasses import dataclass, field
import re

from app.projects.dependencies import _code, detect_format

MAX_DEPTH = 40
MAX_SENTENCE = 10_000  # characters of one data description entry
VERBS = frozenset("""ACCEPT ADD ALTER CALL CANCEL CLOSE COMPUTE CONTINUE DELETE DISPLAY DIVIDE EVALUATE EXIT GO
GOBACK IF INITIALIZE INSPECT MERGE MOVE MULTIPLY NEXT OPEN PERFORM READ RELEASE RETURN REWRITE SEARCH SET SORT
START STOP STRING SUBTRACT UNSTRING WRITE""".split())
_JUMPS = frozenset({"GO", "ALTER", "SEARCH", "SORT", "MERGE", "NEXT"})
_HANDLED = frozenset({"MOVE", "COMPUTE", "ADD", "SUBTRACT", "MULTIPLY", "DIVIDE", "ACCEPT", "DISPLAY", "UNSTRING",
                      "CONTINUE", "STOP", "GOBACK", "INITIALIZE", "SET"})
_FIGURATIVE = {"ZERO": "0", "ZEROS": "0", "ZEROES": "0", "SPACE": " ", "SPACES": " "}
_RELOPS = {"=", ">", "<", ">=", "<=", "<>"}
_TOKEN = re.compile(r"""("(?:[^"]|"")*"?|'(?:[^']|'')*'?)|(\*>.*)|(\d*\.\d+(?![A-Za-z0-9-]))"""
                    r"""|([A-Za-z0-9]+(?:[-_]+[A-Za-z0-9]+)*)|(>=|<=|<>|\*\*|[=<>+\-*/():])|(\.(?=\s|$))""")


@dataclass(frozen=True)
class Token:
    kind: str  # lit | num | word | op | period
    text: str
    line: int

    @property
    def upper(self) -> str:
        return self.text.upper() if self.kind in ("word", "op") else ""


@dataclass
class DataItem:
    name: str
    level: int
    line: int
    picture: str | None = None
    category: str = "group"  # numeric | edited | alphanumeric | group | condition | other
    signed: bool = False
    digits: int = 0
    decimals: int = 0
    values: tuple = ()
    parent: str | None = None
    redefines: bool = False
    occurs: bool = False


@dataclass
class Statement:
    verb: str
    line: int
    end_line: int
    text: str = ""
    condition: dict | None = None
    then: list = field(default_factory=list)
    otherwise: list = field(default_factory=list)
    whens: list = field(default_factory=list)     # [(condition | None for OTHER, [Statement], line)]
    target: str | None = None                      # PERFORM paragraph
    writes: list = field(default_factory=list)     # [(variable, expression | None)]
    operands: list = field(default_factory=list)
    rounding: str | None = None                    # None = truncation


@dataclass
class Program:
    items: dict
    paragraphs: list            # [(name, [Statement], line)]
    problems: list              # [(line, construct)]
    unreliable: list            # reasons that forbid contracts
    has_redefines: bool = False


MAX_PICTURE = 1_000


def _picture(text: str) -> tuple[str, bool, int, int]:
    # Uploaded source is untrusted: bound the expanded size before building it.
    repeat = r"(.)\((\d{1,4})\)"
    if len(text) > MAX_PICTURE or sum(int(n) for _, n in re.findall(repeat, text)) > MAX_PICTURE:
        return "other", False, 0, 0
    expanded = re.sub(repeat, lambda m: m.group(1) * int(m.group(2)), text.upper())
    if re.fullmatch(r"S?9*(V9*)?", expanded) and "9" in expanded:
        whole, _, fraction = expanded.lstrip("S").partition("V")
        return "numeric", expanded.startswith("S"), len(whole), len(fraction)
    if set(expanded) <= {"X", "A"}:
        return "alphanumeric", False, len(expanded), 0
    if expanded.count("+") > 1 or expanded.count("-") > 1:
        # Floating sign: the first symbol holds the sign, each further one a digit. Floating past the
        # decimal point, or mixed with other editing, is not modelled.
        floating = re.fullmatch(r"(([+-])(?:\2|,)*)(9*)(\.9*)?", expanded)  # linear: no backtracking
        if not floating or floating.group(1).count(floating.group(2)) < 2:
            return "other", False, 0, 0
        run, sign, nines, fraction = floating.groups()
        return "edited", True, run.count(sign) - 1 + len(nines), len((fraction or "")[1:])
    # An inserted 0 reads as a digit of the value, so such a picture is not treated as showing a number.
    if set(expanded) <= set("Z9.,+-$*B/CRD") and ("Z" in expanded or "." in expanded):
        whole, _, fraction = expanded.partition(".")
        return ("edited", any(c in expanded for c in "+-") or "CR" in expanded or "DB" in expanded,
                sum(c in "Z9*" for c in whole), sum(c in "Z9*" for c in fraction))
    return "other", False, 0, 0


def _data_items(lines: list[tuple[int, str]], problems: list) -> tuple[dict, bool]:
    literals: list[str] = []

    def hide(match):
        literals.append(match.group(0)[1:-1])
        return f"\x01{len(literals) - 1}\x01"

    items: dict[str, DataItem] = {}
    stack: list[DataItem] = []
    buffer, start, redefined = "", 0, False
    for number, code in lines:
        code = re.sub(r"\"[^\"]*\"|'[^']*'", hide, code).split("*>")[0]
        if not buffer.strip():
            start = number
        if not re.search(r"\.(?=\s|$)", code):
            if len(buffer) < MAX_SENTENCE:  # keeps a file without periods linear
                buffer += " " + code
            continue
        pieces = re.split(r"\.(?=\s|$)", buffer + " " + code)
        buffer = pieces.pop()
        for sentence in pieces:
            match = re.match(r"^\s*(\d{1,2})\s+(?:([A-Za-z0-9][A-Za-z0-9-]*))?(.*)$", sentence, re.DOTALL)
            if not match:
                continue
            level, name, body = int(match.group(1)), (match.group(2) or "FILLER").upper(), match.group(3)
            item = DataItem(name, level, start)
            upper = body.upper()
            item.redefines, item.occurs = "REDEFINES" in upper or level == 66, "OCCURS" in upper
            redefined |= item.redefines
            picture = re.search(r"\bPIC(?:TURE)?\s+(?:IS\s+)?(\S+)", body, re.IGNORECASE)
            if picture:
                item.picture = picture.group(1)
                item.category, item.signed, item.digits, item.decimals = _picture(item.picture)
            value = re.search(r"\bVALUES?\s+(?:(?:IS|ARE)\s+)?(.*)$", body, re.IGNORECASE | re.DOTALL)
            if value:
                found = []
                for word in value.group(1).replace(",", " ").split():
                    hidden = re.fullmatch("\x01(\\d+)\x01", word)
                    if hidden:
                        found.append(("lit", literals[int(hidden.group(1))]))
                    elif re.fullmatch(r"[+-]?\d*\.?\d+", word):
                        found.append(("num", word))
                    elif word.upper() in _FIGURATIVE:
                        found.append(("fig", word.upper()))
                    else:
                        problems.append((start, f"VALUE {word} of {name}"))
                        found = []
                        break
                item.values = tuple(found)
            if level == 88:
                item.category, item.parent = "condition", stack[-1].name if stack else None
            else:
                while stack and (level in (1, 77, 66) or stack[-1].level >= level):
                    stack.pop()
                item.parent = stack[-1].name if stack else None
                stack.append(item)
            if name != "FILLER":
                if name in items:
                    problems.append((start, f"duplicate data name {name}"))
                items[name] = item
    return items, redefined


class _Parser:
    def __init__(self, tokens: list[Token], items: dict, problems: list, unreliable: list):
        self.tokens, self.items, self.problems, self.unreliable = tokens, items, problems, unreliable
        self.pos, self.depth = 0, 0

    # ---------- token helpers ----------
    def peek(self, offset: int = 0) -> Token | None:
        index = self.pos + offset
        return self.tokens[index] if index < len(self.tokens) else None

    def word(self, offset: int = 0) -> str:
        token = self.peek(offset)
        return token.upper if token else ""

    def take(self, *words: str) -> bool:
        if self.word() in words:
            self.pos += 1
            return True
        return False

    def last_line(self) -> int:
        return self.tokens[min(self.pos, len(self.tokens)) - 1].line

    def fail(self, line: int, construct: str) -> None:
        self.problems.append((line, construct))
        self.unreliable.append(f"line {line}: {construct}")

    def at_end(self) -> bool:
        token = self.peek()
        return token is None or token.kind == "period"

    # ---------- expressions and conditions ----------
    def unknown(self, why: str) -> dict:
        return {"unknown": why}

    def expression(self) -> dict:
        node = self.term()
        while self.word() in ("+", "-"):
            operation = self.word()
            self.pos += 1
            node = {"op": operation, "left": node, "right": self.term()}
        return node

    def term(self) -> dict:
        node = self.factor()
        while self.word() in ("*", "/", "**"):
            operation = self.word()
            self.pos += 1
            node = {"op": operation, "left": node, "right": self.factor()}
        return node

    def factor(self) -> dict:
        token = self.peek()
        if token is None or token.kind == "period" or (token.upper in VERBS):
            return self.unknown("missing operand")
        self.pos += 1
        if token.kind == "num":
            return {"num": token.text}
        if token.kind == "lit":
            return {"lit": token.text}
        if token.upper in ("-", "+"):
            inner = self.factor()
            if token.upper == "+":
                return inner
            return {"num": "-" + inner["num"]} if "num" in inner else {"op": "negate", "right": inner}
        if token.upper == "(":
            self.depth += 1
            node = self.expression() if self.depth < MAX_DEPTH else self.unknown("nesting too deep")
            self.depth -= 1
            return node if self.take(")") else self.unknown("unbalanced parentheses")
        if token.upper == "FUNCTION":
            name = self.word()
            self.pos += 1
            arguments = []
            if self.take("("):
                while not self.at_end() and self.word() != ")":
                    before = self.pos
                    arguments.append(self.expression())
                    if self.pos == before:
                        self.pos += 1
                self.take(")")
            return {"fn": name, "args": arguments}
        if token.upper in _FIGURATIVE:
            return {"num": "0"} if _FIGURATIVE[token.upper] == "0" else {"fig": "SPACES"}
        if token.kind != "word":
            return self.unknown(f"unexpected {token.text}")
        if self.word() == "(":
            depth = 0
            while not self.at_end():
                depth += {"(": 1, ")": -1}.get(self.word(), 0)
                self.pos += 1
                if depth == 0:
                    break
            return self.unknown(f"subscript or reference modification of {token.upper}")
        if self.word() in ("OF", "IN"):
            self.pos += 2
            return self.unknown(f"qualified name {token.upper}")
        return {"var": token.upper}

    def condition(self) -> dict:
        self.depth += 1
        if self.depth >= MAX_DEPTH:
            self.depth -= 1
            self.pos += 1
            return self.unknown("nesting too deep")
        node = self.conjunction()
        while self.take("OR"):
            if node.get("op") != "or":
                node = {"op": "or", "args": [node]}
            node["args"].append(self.conjunction())
        self.depth -= 1
        return node

    def conjunction(self) -> dict:
        node = self.negation()
        while self.take("AND"):
            if node.get("op") != "and":
                node = {"op": "and", "args": [node]}
            node["args"].append(self.negation())
        return node

    def negation(self) -> dict:
        if self.take("NOT"):
            return {"op": "not", "args": [self.negation()]}
        if self.word() == "(":
            saved = self.pos
            self.pos += 1
            inner = self.condition()
            if self.take(")") and self.word() not in _RELOPS | {"+", "-", "*", "/", "IS", "GREATER", "LESS", "EQUAL"}:
                return inner
            self.pos = saved  # it was a parenthesised arithmetic operand
        return self.relation()

    def relation(self) -> dict:
        if self.word() in _RELOPS | {"GREATER", "LESS", "EQUAL"}:
            self.relational_operator()
            self.expression()
            return self.unknown("abbreviated combined relation")
        left = self.expression()
        self.take("IS")
        negated = self.take("NOT")
        operation = self.relational_operator()
        if operation is None:
            if self.word() in ("NUMERIC", "ALPHABETIC"):
                kind = self.word()
                self.pos += 1
                node = {"op": "class", "left": left, "right": {"lit": kind}}
            elif self.word() in ("POSITIVE", "NEGATIVE", "ZERO"):
                operation = {"POSITIVE": ">", "NEGATIVE": "<", "ZERO": "="}[self.word()]
                self.pos += 1
                node = {"op": operation, "left": left, "right": {"num": "0"}}
            else:
                node = self.condition_name(left)
        else:
            node = {"op": operation, "left": left, "right": self.expression()}
        return {"op": "not", "args": [node]} if negated else node

    def relational_operator(self) -> str | None:
        if self.word() in _RELOPS:
            operation = self.word()
            self.pos += 1
            return operation
        for head, base in (("GREATER", ">"), ("LESS", "<"), ("EQUAL", "=")):
            if self.take(head):
                self.take("THAN", "TO")
                if base != "=" and self.word() == "OR" and self.word(1) == "EQUAL":
                    self.pos += 2
                    self.take("TO")
                    return base + "="
                return base
        return None

    def condition_name(self, node: dict) -> dict:
        item = self.items.get(node.get("var", ""))
        if item is None or item.category != "condition" or not item.parent or not item.values:
            return self.unknown("not a relation or a known condition name")
        options = [{"op": "=", "left": {"var": item.parent},
                    "right": {"lit": v} if k == "lit" else {"num": "0" if k == "fig" else v}} for k, v in item.values]
        return options[0] if len(options) == 1 else {"op": "or", "args": options}

    # ---------- statements ----------
    def block(self, stops: frozenset | set) -> list[Statement]:
        statements = []
        self.depth += 1
        while not self.at_end() and self.word() not in stops:
            if self.depth >= MAX_DEPTH:
                self.fail(self.peek().line, "nesting too deep")
                self.pos = len(self.tokens)
                break
            statements.append(self.statement())
        self.depth -= 1
        return statements

    def text_from(self, start: int) -> str:
        return " ".join(f'"{t.text}"' if t.kind == "lit" else t.text for t in self.tokens[start:self.pos])

    def statement(self) -> Statement:
        start, token = self.pos, self.peek()
        verb = token.upper
        self.pos += 1
        if verb == "IF":
            node = Statement("IF", token.line, token.line, condition=self.condition())
            node.text = self.text_from(start)
            self.take("THEN")
            node.then = self.block({"ELSE", "END-IF"})
            if self.take("ELSE"):
                node.otherwise = self.block({"END-IF"})
            self.take("END-IF")
        elif verb == "EVALUATE":
            node = self.evaluate_statement(start, token.line)
        elif verb == "PERFORM":
            node = self.perform(start, token.line)
        elif verb.startswith("END-") and verb[4:] in VERBS and self.unreliable:
            node = Statement("CONTINUE", token.line, token.line)  # closes a clause already reported
        elif verb not in VERBS:
            self.fail(token.line, f"unrecognized text {token.text}")
            while not self.at_end() and self.word() not in VERBS:
                self.pos += 1
            node = Statement("UNKNOWN", token.line, self.last_line(), text=self.text_from(start))
        else:
            node = self.simple(verb, start, token.line)
        node.end_line = self.last_line()
        return node

    def evaluate_statement(self, start: int, line: int) -> Statement:
        node = Statement("EVALUATE", line, line)
        boolean = self.word() in ("TRUE", "FALSE")
        subject = None
        if boolean:
            truth = self.word() == "TRUE"
            self.pos += 1
        else:
            subject = self.expression()
        if self.word() == "ALSO":
            self.fail(line, "EVALUATE ALSO")
            while not self.at_end() and self.word() != "END-EVALUATE":
                self.pos += 1
            self.take("END-EVALUATE")
            node.text = self.text_from(start)
            return node
        node.text = self.text_from(start)
        while self.word() == "WHEN":
            conditions, when_line, other = [], self.peek().line, False
            while self.take("WHEN"):
                if self.take("OTHER"):
                    other = True
                    continue
                if boolean:
                    condition = self.condition()
                    conditions.append(condition if truth else {"op": "not", "args": [condition]})
                    continue
                negated = self.take("NOT")
                if self.take("ANY"):
                    conditions.append(self.unknown("WHEN ANY"))
                    continue
                low = self.expression()
                if self.take("THRU", "THROUGH"):
                    condition = {"op": "and", "args": [{"op": ">=", "left": subject, "right": low},
                                                       {"op": "<=", "left": subject, "right": self.expression()}]}
                else:
                    condition = {"op": "=", "left": subject, "right": low}
                conditions.append({"op": "not", "args": [condition]} if negated else condition)
            body = self.block({"WHEN", "END-EVALUATE"})
            merged = None if other or not conditions else conditions[0] if len(conditions) == 1 \
                else {"op": "or", "args": conditions}
            node.whens.append((merged, body, when_line))
        if not self.take("END-EVALUATE") and not self.at_end():
            self.fail(line, "EVALUATE without END-EVALUATE")
        return node

    def perform(self, start: int, line: int) -> Statement:
        node = Statement("PERFORM", line, line)
        token = self.peek()
        if (token and token.kind == "word" and token.upper not in VERBS
                and token.upper not in ("UNTIL", "VARYING", "WITH", "TEST") and self.word(1) != "TIMES"):
            node.target = token.upper
            self.pos += 1
            if self.take("THRU", "THROUGH"):
                self.fail(line, "PERFORM THRU")
                self.pos += 1
            if self.take("UNTIL"):
                node.condition = self.condition()
            elif self.word(1) == "TIMES" or self.word() == "VARYING":
                self.fail(line, "PERFORM TIMES or VARYING")
                while not self.at_end() and self.word() not in VERBS:
                    self.pos += 1
            node.text = self.text_from(start)
            return node
        if self.take("UNTIL"):
            node.condition = self.condition()
        else:
            self.fail(line, "PERFORM VARYING, TIMES or WITH TEST")
            while not self.at_end() and self.word() not in VERBS:
                self.pos += 1
        node.text = self.text_from(start)
        node.then = self.block({"END-PERFORM"})
        self.take("END-PERFORM")
        return node

    def simple(self, verb: str, start: int, line: int) -> Statement:
        ends = VERBS | {"ELSE", "WHEN"}
        while not self.at_end() and self.word() not in ends and not self.word().startswith("END-"):
            self.pos += 1
        operands = self.tokens[start + 1:self.pos]
        words = [t.upper for t in operands]
        if self.word() == "END-" + verb:
            self.pos += 1
        node = Statement(verb, line, line, text=self.text_from(start), operands=operands)
        if any(w in ("SIZE", "OVERFLOW", "EXCEPTION", "INVALID") for w in words) or "AT" in words[:4]:
            self.fail(line, f"{verb} with an error or end clause")
        if verb in _JUMPS:
            self.fail(line, f"{verb} changes control flow")
        elif verb == "EXIT":
            self.fail(line, "EXIT")
        elif verb not in _HANDLED:
            self.problems.append((line, verb))
        self.writes(node, words, start)
        return node

    def writes(self, node: Statement, words: list[str], start: int) -> None:
        """Every variable the statement may change. Unsupported verbs are assumed to change all."""
        verb, operands = node.verb, node.operands

        def names(tokens):
            return [t.upper for t in tokens if t.kind == "word" and t.upper in self.items]

        def index(word):
            return words.index(word) if word in words else None

        def sub(begin):
            parser = _Parser(operands[begin:], self.items, self.problems, self.unreliable)
            return parser, parser.expression()

        if verb == "MOVE" and index("TO") is not None:
            split = index("TO")
            _, source = sub(0)
            node.writes = [(n, source if words[0] not in ("CORRESPONDING", "CORR") else None)
                           for n in names(operands[split + 1:])]
        elif verb == "COMPUTE" and index("=") is not None:
            split = index("=")
            parser, value = sub(split + 1)
            expression = value if parser.at_end() else {"unknown": "unparsed expression"}
            node.writes = [(n, expression) for n in names(operands[:split]) if n not in ("ROUNDED", "MODE")]
            if "ROUNDED" in words[:split]:
                mode = [w for w in words[index("ROUNDED") + 1:split] if w not in ("MODE", "IS")]
                node.rounding = mode[0] if mode else "NEAREST-AWAY-FROM-ZERO"
        elif verb in ("ADD", "SUBTRACT", "MULTIPLY", "DIVIDE"):
            giving = index("GIVING")
            if giving is not None:
                targets = names(operands[giving + 1:])
            else:
                split = next((index(w) for w in ("TO", "FROM", "BY", "INTO") if index(w) is not None), None)
                targets = names(operands[split + 1:]) if split is not None else names(operands)
            node.writes = [(n, None) for n in targets]
        elif verb == "UNSTRING" and index("INTO") is not None:
            node.writes = [(n, None) for n in names(operands[index("INTO") + 1:])]
        elif verb in ("ACCEPT", "INITIALIZE"):
            node.writes = [(n, None) for n in names(operands)]
        elif verb == "SET":
            split = index("TO")
            node.writes = [(n, None) for n in names(operands[:split] if split is not None else operands)]
            for name, _ in list(node.writes):
                item = self.items[name]
                if item.category == "condition" and item.parent:
                    node.writes.append((item.parent, None))
        elif verb not in ("DISPLAY", "CONTINUE", "STOP", "GOBACK"):
            node.writes = [(n, None) for n in names(operands)]


def parse(source: str, source_format: str | None = None) -> Program:
    source_format = source_format or detect_format(source)[0]
    coded = [(n, _code(line, source_format)) for n, line in enumerate(source.splitlines(), 1)]
    problems: list = []
    unreliable: list = []
    if sum(bool(re.match(r"\s*PROGRAM-ID\b", code, re.I)) for _, code in coded) > 1:
        # Data names and control flow belong to one program each; merging them would invent behaviour.
        reason = "several programs in one source: rules and data flow are not analyzed across them"
        return Program({}, [], [(1, reason)], [reason])
    data_at = next((i for i, (_, c) in enumerate(coded) if re.match(r"\s*DATA\s+DIVISION", c, re.I)), None)
    proc_at = next((i for i, (_, c) in enumerate(coded) if re.match(r"\s*PROCEDURE\s+DIVISION", c, re.I)), None)
    if proc_at is None:
        return Program({}, [], [(1, "no PROCEDURE DIVISION")], ["no PROCEDURE DIVISION"])
    items, redefined = _data_items(coded[data_at + 1:proc_at] if data_at is not None else [], problems)
    tokens = []
    for number, code in coded[proc_at:]:
        for lit, comment, decimal, name, operator, period in _TOKEN.findall(code):
            if comment:
                break
            if lit:
                tokens.append(Token("lit", lit[1:-1] if len(lit) > 1 else "", number))
            elif decimal:
                tokens.append(Token("num", decimal, number))
            elif name:
                tokens.append(Token("num" if name.isdigit() else "word", name, number))
            elif operator:
                tokens.append(Token("op", operator, number))
            elif period:
                tokens.append(Token("period", ".", number))
    header = next((i for i, t in enumerate(tokens) if t.kind == "period"), len(tokens) - 1)
    if any(t.upper == "USING" for t in tokens[:header]):
        unreliable.append("PROCEDURE DIVISION USING: inputs arrive from a caller")
    body = tokens[header + 1:]

    sections: list = [["", [], tokens[0].line if tokens else 1]]
    for i, token in enumerate(body):
        starts_sentence = i == 0 or body[i - 1].kind == "period"
        following = body[i + 1] if i + 1 < len(body) else None
        if (starts_sentence and token.kind == "word" and token.upper not in VERBS
                and not token.upper.startswith("END-") and following is not None
                and (following.kind == "period" or following.upper == "SECTION")):
            sections.append([token.upper, [], token.line])
            if following.upper == "SECTION":
                unreliable.append(f"line {token.line}: SECTION headers change what PERFORM runs")
            continue
        sections[-1][1].append(token)

    paragraphs = []
    for name, content, line in sections:
        # Drop the period that closed a header, and the word SECTION.
        begin = 0
        while begin < len(content) and (content[begin].kind == "period" or content[begin].upper == "SECTION"):
            begin += 1
        content = content[begin:]
        parser = _Parser(content, items, problems, unreliable)
        statements = []
        while parser.pos < len(content):
            statements.extend(parser.block(frozenset()))
            token = parser.peek()
            if token is not None:
                if token.kind != "period":
                    parser.fail(token.line, f"unexpected {token.text}")
                parser.pos += 1
        if statements or name:
            paragraphs.append((name, statements, line))
    return Program(items, paragraphs, list(dict.fromkeys(problems)), list(dict.fromkeys(unreliable)), redefined)
