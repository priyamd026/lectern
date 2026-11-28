"""Verify Boolean-algebra answers with code, not with the AI.

Finds statements like "F(A,B,C) = Σm(1,2,4,5,7)" (optionally "+ d(3)") together with an answer such as
"F = A'BC' + B'C + AB' + AC", evaluates the answer for every input combination and reports a mismatch.
"""
import itertools
import re

SIGMA = re.compile(r"F\s*\(\s*([A-Za-z](?:\s*,\s*[A-Za-z])*)\s*\)\s*=\s*(?:Σ|∑|sum|\\sum)\s*m?\s*\(([\d,\s]+)\)"
                   r"(?:\s*\+\s*(?:Σ|∑)?\s*d\s*\(([\d,\s]+)\))?", re.I)
PRIME = "'’′"


class ParseError(ValueError):
    pass


def _tokens(expr: str):
    expr = expr.replace("¬", "~").replace("̄", "")
    i = 0
    while i < len(expr):
        c = expr[i]
        if c.isspace():
            i += 1
        elif c.isalpha():
            yield ("var", c.upper())
            i += 1
        elif c in "01":
            yield ("const", c == "1")
            i += 1
        elif c in "+|∨":
            yield ("or", c)
            i += 1
        elif c in "·.*&∧⋅":
            yield ("and", c)
            i += 1
        elif c in PRIME:
            yield ("not", c)
            i += 1
        elif c in "~!":
            yield ("prefixnot", c)
            i += 1
        elif c in "()":
            yield (c, c)
            i += 1
        else:
            raise ParseError(f"unexpected {c!r}")


def parse(expr: str):
    """Return a function env -> bool for a sum-of-products style Boolean expression."""
    toks = list(_tokens(expr))
    pos = 0

    def peek():
        return toks[pos][0] if pos < len(toks) else None

    def take():
        nonlocal pos
        pos += 1
        return toks[pos - 1]

    def atom():
        k = peek()
        if k == "prefixnot":
            take()
            f = atom()
            return lambda env: not f(env)
        if k == "var":
            name = take()[1]
            f = lambda env, n=name: env[n]
        elif k == "const":
            val = take()[1]
            f = lambda env, v=val: v
        elif k == "(":
            take()
            f = orexpr()
            if peek() != ")":
                raise ParseError("missing )")
            take()
        else:
            raise ParseError("expected a variable")
        while peek() == "not":  # A'  (A+B)'
            take()
            f = (lambda g: lambda env: not g(env))(f)
        return f

    def andexpr():
        parts = [atom()]
        while peek() in ("and", "var", "const", "(", "prefixnot"):
            if peek() == "and":
                take()
            parts.append(atom())
        return lambda env: all(p(env) for p in parts)

    def orexpr():
        parts = [andexpr()]
        while peek() == "or":
            take()
            parts.append(andexpr())
        return lambda env: any(p(env) for p in parts)

    f = orexpr()
    if pos != len(toks):
        raise ParseError("trailing input")
    return f


def minterms_of(expr: str, variables: list[str]) -> set[int]:
    f = parse(expr)
    out = set()
    for i, bits in enumerate(itertools.product([False, True], repeat=len(variables))):
        if f(dict(zip(variables, bits))):
            out.add(i)
    return out


def _answer_expr(answer: str) -> str | None:
    # take the right-hand side of "F = ..." (or the whole thing), stop at words/explanations
    m = re.search(r"(?:F|Y|f)\s*(?:\([^)]*\))?\s*=\s*(.+)", answer)
    expr = (m.group(1) if m else answer).strip()
    expr = re.split(r"\s+(?:which|where|with|using|so|i\.e\.|\(|—|-{1,2}\s)", expr)[0]
    expr = expr.strip(" .;,")
    return expr if re.fullmatch(r"[A-Za-z01'’′·.*+()&~!\s]+", expr) else None


def check_text(problem: str, answer: str) -> str | None:
    """Return a description of the error, or None if the answer is right (or can't be checked)."""
    m = SIGMA.search(problem)
    if not m:
        return None
    variables = [v.strip().upper() for v in m.group(1).split(",")]
    want = {int(x) for x in re.findall(r"\d+", m.group(2))}
    dont = {int(x) for x in re.findall(r"\d+", m.group(3) or "")}
    expr = _answer_expr(answer)
    if not expr:
        return None
    try:
        got = minterms_of(expr, variables)
    except (ParseError, KeyError, IndexError):
        return None
    if got - dont == want - dont and want <= got | dont:
        return None
    extra, missing = sorted(got - want - dont), sorted(want - got)
    parts = []
    if extra:
        parts.append(f"it is also 1 for minterm(s) {extra}, which are not in the function")
    if missing:
        parts.append(f"it is 0 for minterm(s) {missing}, which should be 1")
    return f"The answer '{expr}' is wrong for F({','.join(variables)}) = Σm{tuple(sorted(want))}: " + " and ".join(parts) + "."


def check_study(study: dict) -> list[str]:
    """Check every Boolean answer in a study pack. Returns a list of problems found."""
    problems = []
    we = study["notes"].get("worked_example")
    if we:
        err = check_text(we["problem"] + " " + " ".join(we["steps"]), we["answer"])
        if err:
            problems.append(f"Worked example: {err}")
    for i, q in enumerate(study["quiz"], 1):
        err = check_text(q["question"], q["options"][q["answer"]])
        if err:
            problems.append(f"Quiz question {i}: {err}")
    return problems
