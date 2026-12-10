"""Evaluate the small expressions an agent writes to clean a key or read a date, without running the agent's code.

A probe on a Python step has to know what the agent's own expression does to a value: `r['Id'].strip().lstrip('#')`,
`row['business_id'].replace('businessid_', 'businessref_')`, `clean(x)` with `clean` defined a few lines above,
`int(s[:4])`. Executing the step again would mean running arbitrary agent code inside the harness. Instead the
expression is interpreted here over a whitelist: string methods, casts, slicing, concatenation, `re.sub` with
constant arguments, conditionals, and helper functions whose bodies use the same constructs. Anything else raises
`Unsupported`, and the probe is skipped.

    fn = compile_key("__v__.strip().lstrip('#')")       # the column access was replaced by __v__
    fn('#800Wt01 ')  ->  '800Wt01'
"""
from __future__ import annotations
import ast, re
from typing import Any, Callable, Dict, Optional

PLACEHOLDER = '__v__'
_STR_METHODS = {'strip', 'lstrip', 'rstrip', 'lower', 'upper', 'casefold', 'title', 'replace', 'split', 'rsplit', 'zfill',
                'removeprefix', 'removesuffix', 'startswith', 'endswith', 'isdigit', 'join', 'partition', 'rpartition', 'capitalize'}
_PASS_METHODS = {'copy', 'dropna', 'squeeze', 'item', 'tolist', 'to_list', 'unique'}       # pandas calls that leave a value as it is
_CASTS = {'str': str, 'int': int, 'float': float, 'len': len, 'bool': bool, 'repr': repr}
MAX_STEPS = 400


class Unsupported(Exception):
    """The expression uses something the evaluator does not interpret."""


class _Return(Exception):
    def __init__(self, value): self.value = value


class _Eval:
    def __init__(self, helpers: Dict[str, ast.FunctionDef]):
        self.helpers = helpers; self.steps = 0

    def tick(self):
        self.steps += 1
        if self.steps > MAX_STEPS: raise Unsupported('too many steps')

    # ---- expressions
    def ev(self, n, env: Dict[str, Any], depth: int = 0) -> Any:
        self.tick()
        if isinstance(n, ast.Constant): return n.value
        if isinstance(n, ast.Name):
            if n.id in env: return env[n.id]
            if n.id in ('None', 'True', 'False'): return {'None': None, 'True': True, 'False': False}[n.id]
            raise Unsupported(f'name {n.id}')
        if isinstance(n, ast.JoinedStr):
            return ''.join(str(self.ev(v.value, env, depth)) if isinstance(v, ast.FormattedValue) else str(v.value) for v in n.values)
        if isinstance(n, ast.BoolOp):
            vals = [self.ev(v, env, depth) for v in n.values]
            if isinstance(n.op, ast.Or): return next((v for v in vals if v), vals[-1])
            return next((v for v in vals if not v), vals[-1])
        if isinstance(n, ast.UnaryOp):
            v = self.ev(n.operand, env, depth)
            if isinstance(n.op, ast.Not): return not v
            if isinstance(n.op, ast.USub) and isinstance(v, (int, float)): return -v
            raise Unsupported('unary')
        if isinstance(n, ast.IfExp):
            return self.ev(n.body if self.ev(n.test, env, depth) else n.orelse, env, depth)
        if isinstance(n, ast.Compare):
            left = self.ev(n.left, env, depth)
            for op, c in zip(n.ops, n.comparators):
                right = self.ev(c, env, depth)
                try:
                    ok = {ast.Eq: lambda: left == right, ast.NotEq: lambda: left != right, ast.Is: lambda: left is right,
                          ast.IsNot: lambda: left is not right, ast.In: lambda: left in right, ast.NotIn: lambda: left not in right,
                          ast.Lt: lambda: left < right, ast.LtE: lambda: left <= right, ast.Gt: lambda: left > right,
                          ast.GtE: lambda: left >= right}[type(op)]()
                except (TypeError, KeyError): raise Unsupported('compare')
                if not ok: return False
                left = right
            return True
        if isinstance(n, ast.BinOp):
            a, b = self.ev(n.left, env, depth), self.ev(n.right, env, depth)
            if isinstance(n.op, ast.Add) and type(a) is type(b) and isinstance(a, (str, int, float)): return a + b
            if isinstance(n.op, ast.Mod) and isinstance(a, str): return a % b
            raise Unsupported('binary operator')
        if isinstance(n, ast.Subscript):
            v = self.ev(n.value, env, depth)
            if isinstance(n.slice, ast.Slice):
                lo = self.ev(n.slice.lower, env, depth) if n.slice.lower is not None else None
                hi = self.ev(n.slice.upper, env, depth) if n.slice.upper is not None else None
                if isinstance(v, (str, list, tuple)) and n.slice.step is None: return v[lo:hi]
                raise Unsupported('slice')
            i = self.ev(n.slice, env, depth)
            if isinstance(v, (str, list, tuple)) and isinstance(i, int): return v[i]
            raise Unsupported('subscript')
        if isinstance(n, ast.Attribute):
            if n.attr in ('str', 'values'): return self.ev(n.value, env, depth)          # pandas accessors keep the value
            raise Unsupported(f'attribute {n.attr}')
        if isinstance(n, ast.Call): return self.call(n, env, depth)
        if isinstance(n, (ast.Tuple, ast.List)): return [self.ev(e, env, depth) for e in n.elts]
        raise Unsupported(type(n).__name__)

    def call(self, n: ast.Call, env, depth) -> Any:
        f = n.func
        if n.keywords and not (isinstance(f, ast.Attribute) and f.attr in ('astype', 'fillna', 'map', 'apply', 'replace')): raise Unsupported('keyword arguments')
        if isinstance(f, ast.Name):
            args = [self.ev(a, env, depth) for a in n.args]
            if f.id in _CASTS:
                if not args: raise Unsupported('cast')
                if f.id in ('int', 'float') and args[0] is None: raise Unsupported('cast of None')
                return _CASTS[f.id](*args[:1])
            if f.id in self.helpers: return self.helper(self.helpers[f.id], args, depth)
            raise Unsupported(f'function {f.id}')
        if not isinstance(f, ast.Attribute): raise Unsupported('call')
        if isinstance(f.value, ast.Name) and f.value.id == 're' and f.attr == 'sub' and len(n.args) == 3:
            pat, rep, s = (self.ev(a, env, depth) for a in n.args)
            if not (isinstance(pat, str) and isinstance(rep, str) and isinstance(s, str)) or len(s) > 2000: raise Unsupported('re.sub')
            return re.sub(pat, rep, s)
        recv = self.ev(f.value, env, depth)
        if f.attr in ('map', 'apply') and n.args:                                         # series.map(clean) acts on each value
            fn = n.args[0]
            if isinstance(fn, ast.Name) and fn.id in self.helpers: return self.helper(self.helpers[fn.id], [recv], depth)
            if isinstance(fn, ast.Name) and fn.id in _CASTS: return _CASTS[fn.id](recv)
            if isinstance(fn, ast.Lambda) and len(fn.args.args) == 1: return self.ev(fn.body, dict(env, **{fn.args.args[0].arg: recv}), depth)
            raise Unsupported('map target')
        if f.attr == 'astype' and n.args:
            t = n.args[0]; name = t.id if isinstance(t, ast.Name) else t.value if isinstance(t, ast.Constant) else None
            if name in ('str', 'string', 'object'): return str(recv)
            if name in ('int', 'int64', 'Int64'): return int(recv)
            if name in ('float', 'float64'): return float(recv)
            raise Unsupported('astype')
        if f.attr == 'fillna' and n.args: return recv if recv is not None else self.ev(n.args[0], env, depth)
        if f.attr in _PASS_METHODS: return recv
        if f.attr in _STR_METHODS:
            if not isinstance(recv, str): raise TypeError('string method on a non-string value')      # this value drops out, as in the agent's run
            args = [self.ev(a, env, depth) for a in n.args]
            return getattr(recv, f.attr)(*args)
        raise Unsupported(f'method {f.attr} on {type(recv).__name__}')

    # ---- helper functions: assignments, conditionals and returns
    def helper(self, fn: ast.FunctionDef, args, depth) -> Any:
        if depth >= 3 or len(fn.args.args) < len(args) or fn.args.vararg or fn.args.kwarg: raise Unsupported('helper signature')
        env = {a.arg: v for a, v in zip(fn.args.args, args)}
        defaults = fn.args.defaults
        for a, d in zip(fn.args.args[len(fn.args.args) - len(defaults):], defaults):
            if a.arg not in env: env[a.arg] = self.ev(d, {}, depth)
        if len(env) != len(fn.args.args): raise Unsupported('helper arguments')
        try: self.block(fn.body, env, depth + 1)
        except _Return as r: return r.value
        return None

    def block(self, body, env, depth):
        for st in body:
            self.tick()
            if isinstance(st, ast.Return): raise _Return(self.ev(st.value, env, depth) if st.value is not None else None)
            if isinstance(st, ast.Assign) and len(st.targets) == 1 and isinstance(st.targets[0], ast.Name): env[st.targets[0].id] = self.ev(st.value, env, depth)
            elif isinstance(st, ast.AugAssign) and isinstance(st.target, ast.Name) and isinstance(st.op, ast.Add):
                env[st.target.id] = env[st.target.id] + self.ev(st.value, env, depth)
            elif isinstance(st, ast.If): self.block(st.body if self.ev(st.test, env, depth) else st.orelse, env, depth)
            elif isinstance(st, ast.Expr) and isinstance(st.value, ast.Constant): continue          # a docstring
            elif isinstance(st, ast.Pass): continue
            else: raise Unsupported(type(st).__name__)


def helper_defs(code_or_tree) -> Dict[str, ast.FunctionDef]:
    """Top-level function definitions of a code block, by name."""
    tree = code_or_tree if isinstance(code_or_tree, ast.AST) else ast.parse(code_or_tree)
    return {n.name: n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)}


def compile_key(expr_src: str, helper_srcs: Optional[Dict[str, str]] = None) -> Callable[[Any], Any]:
    """A function value -> key for an expression written over the placeholder `__v__`. The returned function gives
    None when the expression fails on a value (the agent's code would have raised or skipped it), and raises
    `Unsupported` on the first value if the expression itself cannot be interpreted."""
    try:
        tree = ast.parse(expr_src, mode='eval').body
        helpers = {}
        for name, src in (helper_srcs or {}).items():
            fn = ast.parse(src).body[0]
            if isinstance(fn, ast.FunctionDef): helpers[name] = fn
    except SyntaxError as e: raise Unsupported(f'syntax: {e}')

    def key(value: Any) -> Any:
        try: return _Eval(helpers).ev(tree, {PLACEHOLDER: value})
        except Unsupported: raise
        except Exception: return None               # .strip() on a number, int('abc'): this value drops out
    return key
