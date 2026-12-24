"""Rule 9 on real messages from Python and mock, and on messages as other libraries write them: each new kind of name is found, and ordinary failures are not."""
import sys
import traceback
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import rule9  # noqa: E402

OLD = """
from dataclasses import dataclass
from typing import ClassVar, NamedTuple
import far
def f(a): return a
def k(a, *, z=0): return a
class C:
    def __init__(self, a): self.a = a
    def m(self): return 1
class Two:
    def m(self, a): return 1
class Err(Exception): pass
class Nothing: pass
@dataclass
class D: a: int
@dataclass
class Child(D): b: int = 0
@dataclass
class Far(far.Base): b: int = 0
class Pair(NamedTuple): a: int
@dataclass
class Const:
    LIMIT: ClassVar[int] = 3
    a: int = 0
def outer(a):
    def f(a): return a
    return f(1, 2)
def twin(a): return a
class K:
    def get(self): return 1
def get(a): return a
class Sub:
    def __init_subclass__(cls): pass
"""
NEW = """
from dataclasses import dataclass
from typing import ClassVar, NamedTuple
import far
def f(a, new_param=None, told_param=None, *, _hidden=None): return a
def k(a, new_param=1, *, z=0): return a
class C:
    def __init__(self, a, new_param=None): self.a = a
    def m(self): return 1
class Two:
    def m(self, a, _hidden=None): return 1
class Err(Exception):
    def __init__(self, new_param): pass
class Nothing:
    def __init__(self, new_param): pass
@dataclass
class D:
    a: int
    new_param: int = 0
@dataclass
class Child(D):
    b: int = 0
    new_second: int = 0
@dataclass
class Far(far.Base):
    b: int = 0
    new_param: int = 0
class Pair(NamedTuple):
    a: int
    new_param: int = 0
@dataclass
class Const:
    LIMIT: ClassVar[int] = 3
    a: int = 0
    new_param: int = 0
def outer(a):
    def f(a, new_param=1): return a
    return f(1, 2)
def twin(a, new_param=1): return a
class K:
    def get(self): return 1
def get(a, new_param=1): return a
class Sub:
    def __init_subclass__(cls, new_param=1): pass
def told_first(a, told_param=None, *, _hidden=None): return a
"""
far = types.ModuleType("far")
sys.modules["far"] = far
exec("from dataclasses import dataclass\n@dataclass\nclass Base:\n    x: int = 0\n    y: int = 0\n", far.__dict__)
lib = types.ModuleType("lib")
sys.modules["lib"] = lib
exec(OLD + "def told_first(a): return a\n", lib.__dict__)
P, A, F, M = ({"new_param": "parameter"}, {"new_name": "attribute"}, {"new_name": "function or class"}, {"new_mod": "module"})
CASES = [  # code that is run for its real error
    ("import lib.new_mod", M), ("from lib import new_name", F), ("import lib; lib.new_name()", A), ("import lib; lib.C(1).new_name()", A), ("import lib; lib.C.new_name", A),
    ("import lib; lib.f(1, new_param=2)", P), ("import lib; lib.C(1, new_param=2)", P), ("import lib; lib.f(1, 2)", P), ("import lib; lib.C(1, 2)", P), ("import lib; lib.k(1, 2, z=3)", P),
    ("import lib; raise lib.Err(new_param=2)", P), ("import lib; lib.Nothing(2)", P), ("import lib; lib.Nothing(new_param=2)", P), ("import lib; lib.D(1, 2)", P), ("import lib; lib.D(1, new_param=2)", P),
    ("from unittest import mock\nwith mock.patch('lib.new_name'): pass", A), ("new_name()", F), ("import runpy; runpy.run_module('lib.new_mod')", M), ("open('/work/lib/new_mod.py')", M),
    ("import lib; lib.Far(1, 2, 3, 4)", P), ("import lib; lib.Pair(1, 2)", P), ("import lib; lib.Const(1, 2)", P), ("import lib; lib.outer(1)", P), ("import lib; lib.twin(1, 2)", P), ("import lib; lib.get(1, 2)", P),
    ("import lib; lib.K().get(2)", {}), ("import lib\nclass X(lib.Sub, new_param=2): pass", P), ("import lib; lib.Child(1, 2, 3)", P),
    ("import lib; assert lib.f(1) == 2, 'new_name'", {}), ("import lib; lib.told_name()", {}), ("import lib; lib.old_name()", {}), ("import lib; lib.typo_not_in_pr()", {}),
    ("raise ValueError('new_name is wrong')", {}), ("{}['new_name']", {}), ("import lib; lib.told_first(1, 2)", {}), ("import lib; lib.C(1).m(2)", {}), ("import lib; lib.told_first(1, told_param=2)", {}),
]
SAID = [  # messages as they appear in a report
    ("E       fixture 'new_name' not found", F), ("AttributeError: module upath has no attribute new_name", A), ("AttributeError: No huggingface_hub attribute new_name", A),
    ("TypeError: FastMCP() got unexpected keyword argument(s): 'new_param'", P), ("E   ValueError: Got unexpected field names: ['new_param']", P), ("AttributeError: mock.new_name", A),
    ("E   pydantic_core._pydantic_core.ValidationError: 1 validation error for M\nE   new_param\nE     Extra inputs are not permitted [type=extra_forbidden, input_value=1]", P),
    ('E   ValueError: "M" object has no field "new_name"', A), ("E   assert False\nE    +  where False = hasattr(<module 'lib'>, 'new_name')", A), ("AttributeError: type object 'C' has no attribute '_C__new_name'", {"__new_name": "attribute"}),
    ("E   AssertionError: assert 'new_name' in 'thing not found'", {}), ("E   Failed: DID NOT RAISE <class 'TypeError'>", {}),
]
by_pr = {"new_mod", "new_name", "__new_name", "new_param", "new_second", "told_name", "old_name", "told_param", "_hidden"}
unknown = by_pr - {"told_name", "old_name", "told_param"}
OTHER = "def twin(z): return z\n"  # the same name in another changed file
new_parameters = rule9.added_parameters([OLD + "def told_first(a): return a\n", OTHER], [NEW, "def twin(z, other=1): return z\n"])
bad = 0
for what, want in CASES + SAID:
    text = what
    if (what, want) in CASES:
        try:
            exec(what, {"__name__": "x"})
            text = "no error"
        except BaseException:
            text = traceback.format_exc()
    got, _ = rule9.missing(text, what, by_pr, unknown, new_parameters)
    bad += got != want
    if got != want:
        print("BAD", repr(what), got, "wanted", want, "|", text.splitlines()[-1])
for issue, name in ((r"please use fresh\_name here", "fresh_name"), (r'{"a": "x\nother_name"}', "other_name")):
    bad += name not in rule9.all_words(issue)
bad += rule9.words(rule9.read("wide_name".encode("utf-16"))) != {"wide_name"}
# a comment in the test's source is not a message
bad += "new_name" in rule9.split({"text": "    # used to say: module 'lib' has no attribute 'new_name'\n>   assert 1 == 2\nE   assert 1 == 2\n\nt.py:3: AssertionError", "printed": ""})[0]
n = len(CASES) + len(SAID) + 4
print(n - bad, "of", n, "right")
sys.exit(bool(bad))
