# This MobilityDB code is provided under The PostgreSQL License.
# Copyright (c) 2020-2026, Université libre de Bruxelles and MobilityDB
# contributors
#
# Permission to use, copy, modify, and distribute this software and its
# documentation for any purpose, without fee, and without a written
# agreement is hereby granted, provided that the above copyright notice and
# this paragraph and the following two paragraphs appear in all copies.
#
# IN NO EVENT SHALL UNIVERSITE LIBRE DE BRUXELLES BE LIABLE TO ANY PARTY FOR
# DIRECT, INDIRECT, SPECIAL, INCIDENTAL, OR CONSEQUENTIAL DAMAGES, INCLUDING
# LOST PROFITS, ARISING OUT OF THE USE OF THIS SOFTWARE AND ITS DOCUMENTATION,
# EVEN IF UNIVERSITE LIBRE DE BRUXELLES HAS BEEN ADVISED OF THE POSSIBILITY
# OF SUCH DAMAGE.
#
# UNIVERSITE LIBRE DE BRUXELLES SPECIFICALLY DISCLAIMS ANY WARRANTIES,
# INCLUDING, BUT NOT LIMITED TO, THE IMPLIED WARRANTIES OF MERCHANTABILITY
# AND FITNESS FOR A PARTICULAR PURPOSE. THE SOFTWARE PROVIDED HEREUNDER IS ON
# AN "AS IS" BASIS, AND UNIVERSITE LIBRE DE BRUXELLES HAS NO OBLIGATIONS TO
# PROVIDE MAINTENANCE, SUPPORT, UPDATES, ENHANCEMENTS, OR MODIFICATIONS.

import json
import os.path
import re
import shutil
import subprocess
import sys

from build_pymeos_functions_modifiers import *
from objects import CatalogTypes, Conversion, base_name, conversion_map

# The licence banner every source file of the repository opens with: the root LICENSE as
# Python comments, as PyMEOS's tools/oo_codegen/classgen.py keeps it (LICENSE_BANNER).
# The three modules #build_pymeos_functions writes open with it, one empty line after,
# and the templates they start from leave it to this writer.
with open(os.path.join(os.path.dirname(__file__), "..", "LICENSE"), encoding="utf-8") as _license:
    LICENSE_BANNER = "".join(f"# {line}\n" if line else "#\n" for line in _license.read().splitlines())

# The wrappers project exactly the functions the CFFI cdef declares: build_header.py
# emits builder/meos.h from the same catalog, every non-vendored function but the
# macro-aliased internal accessors, so functions.py follows it rather than a list of
# headers. Catalog order is kept, which groups the wrappers by defining header.
_CDEF_FUNCTION = re.compile(r"^extern .*?\b(\w+)\(", re.MULTILINE)


def cdef_functions(header_path: str) -> set[str]:
    with open(header_path) as f:
        return set(_CDEF_FUNCTION.findall(f.read()))


class Parameter:
    def __init__(
        self,
        name: str,
        converted_name: str,
        ctype: str,
        ptype: str,
        cp_conversion: str | None,
        scalar: bool = False,
    ) -> None:
        super().__init__()
        self.name = name
        self.converted_name = converted_name
        self.ctype = ctype
        self.ptype = ptype
        self.cp_conversion = cp_conversion
        # Whether the type, without its pointers, is a bool, an integer or a floating
        # number (#CatalogTypes.is_scalar), which CFFI reads as the Python value
        self.scalar = scalar
        # A length taken from the array it counts is not a Python argument (#apply_input_arrays).
        self.derived = False
        # Whether MEOS reads a NULL element of the array (``nullableElements``).
        self.null_elements = False

    def is_interoperable(self):
        return self.scalar

    def get_ptype_without_pointers(self):
        if self.is_interoperable():
            return self.ptype.replace(" *'", "'").replace("**", "*")
        else:
            return self.ptype

    def __str__(self) -> str:
        return f"{self.name=}, {self.converted_name=}, {self.ctype=}, {self.ptype=}, {self.cp_conversion=}"


class ReturnType:
    def __init__(self, ctype: str, ptype: str, conversion: str | None) -> None:
        super().__init__()
        self.ctype = ctype
        self.return_type = ptype
        self.conversion = conversion


# List of MEOS functions that should not be defined in functions.py
skipped_functions = [
    "py_error_handler",
    "meos_initialize_timezone",
    "meos_initialize_error_handler",
    "meos_finalize_timezone",
]

function_notes = {}

function_modifiers = {
    "meos_initialize": meos_initialize_modifier,
    "meos_finalize": remove_error_check_modifier,
}

# Function-parameter facts the codegen needs sit in the IDL itself, under
# each function's ``shape`` key (populated from MEOS-API's meta/meos-meta.json
# at IDL-generation time).  The catalog has three flavours we consume:
#
#   shape.outputArrays  -> (function, param) is an extra Python return.
#   shape.outParams     -> the one parameter a void or bool function writes is
#                          its answer: returned, and for a bool returned when
#                          the bool is true and None otherwise (shape.noAnswer
#                          "false").
#   shape.nullable      -> (function, param) accepts None.
#   shape.namedOutputs  -> (function, param) is an out-param without the
#                          canonical result/value name.

# The parameter a void or bool function writes its answer through (its one
# shape.outParams parameter), populated by ``_load_shape_pairs``
result_parameters: set[tuple[str, str]] = set()

# Populated from IDL shape entries at parse time; see ``_load_shape_pairs``.
output_parameters: set[tuple[str, str]] = set()
nullable_parameters: set[tuple[str, str]] = set()
# The test telling a scalar result that answers nothing, from shape.noAnswerTest: (op, value)
no_answer_tests: dict[str, tuple[str, int]] = {}


def _load_shape_pairs(idl: dict) -> None:
    """Populate output_parameters / nullable_parameters from IDL shape data."""
    for entry in idl["functions"]:
        sh = entry.get("shape", {})
        name = entry["name"]
        # arrayReturn.lengthFrom={"kind":"param","name":...} marks the named
        # parameter as an output count when MEOS writes it through a pointer.  It
        # applies to both plain ``T *foo(..., int *count)`` returns and to the
        # split-family which additionally lists outputArrays parallel to the
        # primary return.  A count taken by value is the length of an input array
        # the return matches, as in ``stboxarr_round(boxarr, count, maxdd)``.
        length = sh.get("arrayReturn", {}).get("lengthFrom")
        ctypes = {p["name"]: p["canonical"] for p in entry["params"]}
        if length and length.get("kind") == "param" and ctypes.get(length["name"], "").rstrip().endswith("*"):
            output_parameters.add((name, length["name"]))
        for oa in sh.get("outputArrays", []):
            output_parameters.add((name, oa["param"]))
        # outParams lists every parameter the function writes through for its
        # caller (an output geometry array, an output box, a value_n result).
        # A pointer to a structure the public headers declare opaque, which the
        # catalog spells by its tag (``struct MeosArray *``), is the value itself,
        # made by MEOS and handed over for the call to fill, so it stays an argument,
        # as #method_for of MEOS.NET's tools/objectgen.py and #method of MEOS.js's
        # codegen/ObjectGenerator.ts read it.
        out_params = [p for p in sh.get("outParams", []) if not re.fullmatch(r"struct \w+ \*", ctypes[p])]
        for param in out_params:
            output_parameters.add((name, param))
        if len(out_params) == 1 and entry["returnType"]["c"] in ("void", "bool"):
            result_parameters.add((name, out_params[0]))
        for nm in sh.get("nullable", []):
            nullable_parameters.add((name, nm))
        test = sh.get("noAnswerTest")
        if test is not None:
            no_answer_tests[name] = (test["op"], test["value"])


# Checks if parameter in function is nullable
def is_nullable_parameter(function: str, parameter: str) -> bool:
    return (function, parameter) in nullable_parameters


# Checks if parameter in function is actually a result parameter
def is_result_parameter(function: str, parameter: Parameter) -> bool:
    return (function, parameter.name) in result_parameters


# Checks if parameter in function is actually an output parameter
def is_output_parameter(function: str, parameter: Parameter) -> bool:
    if parameter.name.endswith("_out"):
        return True
    # ``int *count`` is the canonical trailing-output pattern that returns
    # an array's length; auto-detect it on name + raw ctype.
    if parameter.name == "count" and parameter.ctype == "int *":
        return True
    return (function, parameter.name) in output_parameters


def check_modifiers(functions: list[str]) -> None:
    for func in function_modifiers:
        if func not in functions:
            print(f"Modifier defined for non-existent function {func}")
    for func, param in result_parameters:
        if func not in functions:
            print(f"Result parameter defined for non-existent function {func} ({param})")
    for func, param in output_parameters:
        if func not in functions:
            print(f"Output parameter defined for non-existent function {func} ({param})")
    for func, param in nullable_parameters:
        if func not in functions:
            print(f"Nullable Parameter defined for non-existent function {func} ({param})")


# Who releases a value is the catalog's (MEOS-API parser/ownership.py): ``release`` of a
# caller-owned result, the function releasing it whole, meos_free for a value of one
# allocation, and ``params[].ownership`` of an argument the call frees ("freed") or replaces
# by its result ("replaced"). A value written through a pointer states its own on that
# parameter (#written_release). An array, whose ``shape`` states its length, is released as
# #owned_arrays reads it. Any other result stating no release is not released
# (#unreleased_types reports them). A string or a
# byte buffer is copied and freed with meos_free already (_take_string, _take_bytes).
def result_release(entry: dict, declared: set[str]) -> str | None:
    """The function releasing the result of ``entry`` when Python collects it, or None"""
    release = entry.get("release")
    if entry.get("ownership") != "caller" or release is None:
        return None
    if " ".join(entry["returnType"]["canonical"].split()).replace(" ", "") in ("char*", "uint8_t*"):
        return None
    # A releaser the installed headers do not declare has no wrapper to call
    return release if release in declared else None


def written_release(entry: dict, declared: set[str]) -> str | None:
    """The function releasing the value ``entry`` writes through its result parameter
    (``params[].ownership`` caller and ``params[].release``: the geometry geoset_value_n
    answers), or None, the twin of #result_release"""
    for p in entry.get("params") or []:
        if (entry["name"], p["name"]) in result_parameters and p.get("ownership") == "caller":
            return p.get("release") if p.get("release") in declared else None
    return None


def owned_arrays(entry: dict, declared: set[str]) -> dict[str, tuple[str, bool, str | None]]:
    """The arrays ``entry`` hands its caller (``ownership`` caller), the one it answers under
    the name "" and each one it fills (``shape.outputArrays``) under its parameter, as
    #_emit_array_copy of MEOS.NET's tools/codegen.py releases both: the parameter holding the
    length, whether the elements are pointers, each released on its own, and the function
    releasing the array given its length (``releasedBy``), None for meos_free"""
    if entry.get("ownership") != "caller":
        return {}
    shape = entry.get("shape") or {}
    answered = shape.get("arrayReturn")
    arrays = {}
    if answered:
        release = (answered.get("releasedBy") or {}).get("function")
        if release is None or release in declared:
            pointers = entry["returnType"]["canonical"].count("*") > 1
            arrays[""] = (answered["lengthFrom"]["name"], pointers, release)
    canonical = {p["name"]: p["canonical"] for p in entry["params"]}
    for filled in shape.get("outputArrays") or []:
        length = (filled.get("lengthFrom") or answered["lengthFrom"])["name"]
        arrays[filled["param"]] = (length, canonical[filled["param"]].count("*") > 2, None)
    return arrays


def owned_array(value: str, length: str, pointers: bool, release: str | None) -> str:
    """The expression of an array of #owned_arrays held in ``value``, of ``length`` elements"""
    if pointers:
        return f"_own_elements({value}, {length})"
    if release is not None:
        return f"_own_counted({value}, {length}, _lib.{release})"
    return f"_own({value}, _lib.meos_free)"


def consumed_parameters(entry: dict) -> dict[str, str | None]:
    """The arguments the call frees or replaces by its result, which Python stops releasing,
    each with the bool argument on which the call takes it (``params[].ownershipWhen``), or
    None for one it always takes"""
    return {
        p["name"]: p.get("ownershipWhen")
        for p in entry.get("params") or []
        if p.get("ownership") in ("freed", "replaced")
    }


def borrowed_parameters(entry: dict) -> list[str]:
    """The arguments the result reads until it is released (``params[].ownership`` borrowed,
    the cursor of rtree_nn_cursor_open_span reads its tree), which Python keeps alive as long as the
    result (_keep), the twin of #consumed_parameters"""
    return [p["name"] for p in entry.get("params") or [] if p.get("ownership") == "borrowed"]


def unreleased_types(idl: dict, declared: set[str]) -> dict[str, int]:
    """The result types the caller owns that no rule releases, with their count of functions"""
    result: dict[str, int] = {}
    for entry in idl["functions"]:
        if entry["name"] not in declared or entry.get("ownership") != "caller":
            continue
        canonical = " ".join(entry["returnType"]["canonical"].split())
        released = result_release(entry, declared) is not None or "" in owned_arrays(entry, declared)
        if canonical.replace(" ", "") not in ("char*", "uint8_t*") and not released:
            result[canonical] = result.get(canonical, 0) + 1
    return result


def subtype_casts(idl: dict) -> str:
    """A cast of a temporal value to each of its subtypes, as the catalog's subtype axis
    (`objectModel.axes.subtype`) states them: `as_<prefix>` reads a `Temporal *` as its
    `<class> *` (`as_tinstant`, a `TInstant *`). A subtype without its class or prefix stops
    the generation."""
    values = idl["objectModel"]["axes"]["subtype"]["values"]
    casts = []
    for value in values:
        if value["value"] == 0:
            continue
        cls, prefix = value.get("class"), value.get("prefix")
        if not cls or not prefix:
            raise SystemExit(f"the catalog states no class or prefix for the subtype {value['name']}")
        casts.append(
            f'def as_{prefix}(temporal: Annotated[_ffi.CData, "Temporal *"]) -> Annotated[_ffi.CData, "{cls} *"]:\n'
            f'    return _recast(temporal, "{cls} *")\n'
        )
    return "\n\n".join(casts)


def build_pymeos_functions(idl_path="builder/meos-idl.json", header_path="builder/meos.h"):
    with open(idl_path) as f:
        idl = json.load(f)
    _load_shape_pairs(idl)
    types = CatalogTypes(idl)

    file_path = os.path.dirname(__file__)
    template_path = os.path.join(file_path, "templates/functions.py")
    with open(template_path) as f:
        base = f.read()

    functions_path = os.path.join(file_path, "../pymeos_cffi/functions.py")
    init_path = os.path.join(file_path, "../pymeos_cffi/__init__.py")

    declared = cdef_functions(header_path)
    check_conversions(declared)
    with open(functions_path, "w+") as file:
        file.write(LICENSE_BANNER + "\n" + base + "\n\n" + CONVERSIONS + "\n\n" + subtype_casts(idl) + "\n\n")
        for entry in idl["functions"]:
            function = entry["name"]
            if function not in declared or function in skipped_functions:
                continue
            return_type = get_return_type(
                function, types.spell(entry["returnType"], f"the return of {function}"), types
            )
            params = get_params(function, entry["params"], types)
            if entry["api"] == "public":
                apply_input_arrays(function, params, entry.get("shape", {}).get("inputArrays", []), types)
            function_string = build_function_string(
                function,
                return_type,
                params,
                release=result_release(entry, declared),
                written=written_release(entry, declared),
                consumed=consumed_parameters(entry),
                kept=borrowed_parameters(entry),
                arrays=owned_arrays(entry, declared),
                types=types,
            )
            file.write(function_string)
            file.write("\n\n\n")

    functions = []
    with open(functions_path) as funcs:
        content = funcs.read()
        matches = list(re.finditer(r"def (\w+)\(", content))
        for fn in matches:
            function_name = fn.group(1)
            # A name with a leading underscore is a helper of the generated wrappers, such
            # as _check_error or _take_string, and stays out of the package's exports
            if function_name.startswith("_"):
                continue
            functions.append(function_name)
    with open(init_path, "w+") as init:
        init.write(LICENSE_BANNER + "\n" + init_module(idl, functions, project_version(file_path)))

    meostype_path = os.path.join(file_path, "../pymeos_cffi/meostype.py")
    with open(meostype_path, "w+") as file:
        file.write(LICENSE_BANNER + "\n" + meos_type_module(idl))

    enums_path = os.path.join(file_path, "../pymeos_cffi/enums.py")
    with open(enums_path, "w+") as file:
        file.write(LICENSE_BANNER + "\n" + enums_module(idl))

    errors_path = os.path.join(file_path, "../pymeos_cffi/errors.py")
    with open(errors_path, "w+") as file:
        file.write(LICENSE_BANNER + "\n" + errors_module(idl))

    version_path = os.path.join(file_path, "../pymeos_cffi/version.py")
    with open(version_path, "w+") as file:
        file.write(LICENSE_BANNER + "\n" + GENERATED_HEADER + version_module())

    format_generated([functions_path, init_path, meostype_path, enums_path, errors_path, version_path])
    check_modifiers(functions)
    for ctype, count in sorted(unreleased_types(idl, declared).items()):
        print(f"Not released: {count} result(s) of {ctype}", file=sys.stderr)


def meos_type_module(idl: dict) -> str:
    """The module of MeosType, one member for each value of the catalog's MeosType
    enum, named as MEOS names it and bound to the library's constant, as
    #build_pymeos_functions writes functions.py, each wrapper calling the library's symbol."""
    enum = next(e for e in idl["enums"] if e.get("name") == "MeosType")
    members = "".join(f"    {v['name']} = _lib.{v['name']}\n" for v in enum["values"])
    return (
        "# Code generated by builder/build_pymeos_functions.py from meos-idl.json. DO NOT EDIT.\n"
        "from enum import IntEnum\n\n"
        "from _meos_cffi import lib as _lib\n\n\n"
        f"class MeosType(IntEnum):\n{members}"
    )


GENERATED_HEADER = "# Code generated by builder/build_pymeos_functions.py from meos-idl.json. DO NOT EDIT.\n"


def emits_enum(enum: dict) -> bool:
    """Whether the enum belongs to the public surface: not vendored and declared outside the
    meos_internal headers, the emitsEnum rule of JMEOS's FunctionsGenerator."""
    return not enum.get("vendored") and not enum.get("file", "").startswith("meos_internal")


def enums_module(idl: dict) -> str:
    """The module of the public enums of the catalog (#emits_enum) but MeosType, which
    meostype.py holds: one IntEnum each, under the names MEOS gives the enum and its values,
    each value bound to the library's constant, as JMEOS writes one enum class each."""
    classes = []
    for enum in idl["enums"]:
        if not emits_enum(enum) or enum["name"] == "MeosType":
            continue
        members = "".join(f"    {v['name']} = _lib.{v['name']}\n" for v in enum["values"])
        classes.append(f"class {enum['name']}(IntEnum):\n{members}")
    return (
        GENERATED_HEADER + "from enum import IntEnum\n\n"
        "from _meos_cffi import lib as _lib\n\n"
        "from .meostype import MeosType as MeosType\n\n\n" + "\n\n".join(classes)
    )


def enum_names(idl: dict) -> list[str]:
    """The names of the enums #enums_module and meostype.py write."""
    return [e["name"] for e in idl["enums"] if emits_enum(e)]


def error_contract(idl: dict) -> tuple[str, list[dict]]:
    """The base of the MEOS exceptions and the codes MEOS raises with, as the catalog's error
    contract states them (``objectModel.errors``: ``base``, and the name, value, meaning and
    ``exception`` of each code but the success code, the name every binding gives the error of
    that code). A catalog stating no base, no codes, or a code without its exception stops the
    generation."""
    errors = idl.get("objectModel", {}).get("errors", {})
    base, codes = errors.get("base"), errors.get("codes")
    if not base or not codes:
        raise ValueError("the catalog states no objectModel.errors base and codes")
    raised = [c for c in codes if c["value"] != 0]
    unnamed = [c["name"] for c in raised if not c.get("exception")]
    if unnamed:
        raise ValueError(f"the catalog names no exception for {unnamed}")
    return base, raised


def exception_names(idl: dict) -> list[str]:
    """The exception classes #errors_module writes: the base, then the exception of each code
    the catalog names."""
    base, raised = error_contract(idl)
    return [base] + [c["exception"] for c in raised]


def errors_module(idl: dict) -> str:
    """The module of the MEOS exceptions, as JMEOS's writeErrorTaxonomy and MEOS.NET's
    run_errors write them: the base, and one class directly under it for each code of
    the catalog's error contract, raised by #report_meos_exception for an error MEOS reports
    with that code."""
    base, raised = error_contract(idl)
    classes = [
        f'class {code["exception"]}({base}):\n    """{code["meaning"]} ({code["name"]})"""\n\n'
        f"    code = _lib.{code['name']}\n"
        for code in raised
    ]
    return (
        GENERATED_HEADER + "import logging\n\n"
        "from _meos_cffi import lib as _lib\n\n"
        "from .enums import errorLevel\n\n"
        'logger = logging.getLogger("pymeos_cffi")\n\n\n'
        f"class {base}(Exception):\n"
        '    """An error MEOS reports, with the code of its errorCode enum and its message"""\n\n'
        "    def __init__(self, code: int, message: str):\n"
        "        super().__init__(message)\n"
        "        self.message = message\n"
        "        self.code = code\n\n"
        "    def __str__(self):\n"
        '        return f"{self.__class__.__name__} ({self.code}): {self.message}"\n\n\n'
        + "\n\n".join(classes)
        + "\n\n# The class of each code, which each class states as its own ``code``\n"
        + f"_exception_map = {{cls.code: cls for cls in {base}.__subclasses__()}}\n\n\n"
        "def report_meos_exception(level: int, code: int, message: str):\n"
        '    """Log an error MEOS reports at its level, and raise the exception of its code for\n'
        '    an error, as the error handler of each binding does"""\n'
        f"    exception = _exception_map.get(code, {base})(code, message)\n"
        "    if level in (errorLevel.MEOS_INFO, errorLevel.MEOS_NOTICE):\n"
        '        logger.info("MEOS NOTICE: ", exc_info=exception)\n'
        "    elif level == errorLevel.MEOS_WARNING:\n"
        '        logger.warning("MEOS WARNING: ", exc_info=exception)\n'
        "    elif level == errorLevel.MEOS_ERROR:\n"
        '        logger.error("MEOS ERROR: ", exc_info=exception)\n'
        "        raise exception\n"
        "    else:\n"
        '        logger.error(f"Error raised with unknown level {level}: {exception}")\n'
        "        raise exception\n"
    )


# The name of this binding, from which #binding_version_names and #version_module derive the names
# of its version pair
BINDING = "PyMEOS-CFFI"


def binding_version_names() -> tuple[str, str]:
    """The names of the version pair of this binding, from #BINDING lower-cased, each run of
    characters a Python name cannot hold read as one underscore: `pymeos_cffi_version` and
    `pymeos_cffi_full_version`, in the C naming of the generated functions."""
    lower = re.sub(r"[^a-z0-9]+", "_", BINDING.lower()).strip("_")
    return f"{lower}_version", f"{lower}_full_version"


def version_module() -> str:
    """The version pair of this binding under its own name, beside the version pair of the MEOS it
    links (#meos_version and #meos_full_version, generated from the catalog), as binding_version of
    MobilityDuck's tools/codegen_duck_udfs.py writes mobilityduckVersion: its names from
    #binding_version_names, the text it answers from #BINDING, and the version the one
    pyproject.toml states, which #init_module writes as `__version__`."""
    version, full = binding_version_names()
    return f'''"""The version of {BINDING}, under its own name.

Each binding answers its own version under its own name, and the version of the MEOS library
it links under MEOS's name: #meos_version and #meos_full_version. {BINDING} has no other
version routine; these two stand beside #meos_full_version, which the full version calls.
"""

from .functions import meos_full_version


def {version}() -> str:
    """Return the version of {BINDING}, its name first, as #meos_version
    answers MEOS's."""
    from . import __version__

    return f"{BINDING} {{__version__}}"


def {full}() -> str:
    """Return the version of {BINDING} followed by the string of
    #meos_full_version: the MEOS library it links and MEOS's dependencies."""
    return f"{{{version}()}}, {{meos_full_version()}}"
'''


# The MEOS functions the value conversions of #CONVERSIONS call: a catalog lacking any one of
# them stops the generation, naming it, as the conversions of JMEOS's MeosConvert stop it.
CONVERSION_FUNCTIONS = [
    "timestamptz_to_unix_us",
    "unix_us_to_timestamptz",
    "timestamp_to_unix_us",
    "unix_us_to_timestamp",
    "timestamp_to_timestamptz",
    "unix_days_to_date",
    "date_to_unix_days",
    "time_from_parts",
    "time_to_parts",
    "timetz_from_parts",
    "timetz_to_parts",
    "interval_from_parts",
    "interval_to_parts",
    "geom_in",
    "geog_in",
]

# The conversions between Python values and MEOS values functions.py carries, each through the
# MEOS function that states the value's parts (#CONVERSION_FUNCTIONS), as JMEOS's MeosConvert
# and MEOS.NET's MEOSConvert.g.cs convert them. The modules they read, datetime and shapely, are
# imported by the head of functions.py, builder/templates/functions.py.
CONVERSIONS = '''# The casts of the time types. Each is a generated wrapper of a MEOS conversion (MobilityDB
# doc/specs/meos-bindings-algebra.md, section 5) and a constructor of the host type: MEOS raises
# for a value it cannot state, the constructor for one the host type cannot state. A wrapper of a
# conversion with out-parameters answers (found, *outs) (#interval_to_parts, #time_to_parts).

_UNIX_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
_UNIX_EPOCH_NAIVE = datetime(1970, 1, 1)
_UNIX_EPOCH_ORDINAL = date(1970, 1, 1).toordinal()
_MICROSECOND = timedelta(microseconds=1)


def datetime_to_timestamptz(dt: datetime) -> Annotated[int, "TimestampTz"]:
    """An aware datetime as its instant; a naive one read in the time zone of MEOS"""
    if dt.utcoffset() is None:
        return timestamp_to_timestamptz(datetime_to_timestamp(dt))
    return unix_us_to_timestamptz((dt - _UNIX_EPOCH) // _MICROSECOND)


def timestamptz_to_datetime(ts: Annotated[int, "TimestampTz"]) -> datetime:
    return _UNIX_EPOCH + timedelta(microseconds=timestamptz_to_unix_us(ts))


def datetime_to_timestamp(dt: datetime) -> Annotated[int, "Timestamp"]:
    return unix_us_to_timestamp((dt - _UNIX_EPOCH_NAIVE) // _MICROSECOND)


def timestamp_to_datetime(ts: Annotated[int, "Timestamp"]) -> datetime:
    return _UNIX_EPOCH_NAIVE + timedelta(microseconds=timestamp_to_unix_us(ts))


def date_to_date_adt(dt: date) -> Annotated[int, "DateADT"]:
    return unix_days_to_date(dt.toordinal() - _UNIX_EPOCH_ORDINAL)


def date_adt_to_date(ts: Annotated[int, "DateADT"]) -> date:
    return date.fromordinal(date_to_unix_days(ts) + _UNIX_EPOCH_ORDINAL)


def timedelta_to_interval(td: timedelta) -> Annotated[_ffi.CData, "Interval *"]:
    return interval_from_parts(0, td.days, td.seconds * 1_000_000 + td.microseconds)


def interval_to_timedelta(interval: Annotated[_ffi.CData, "const Interval *"]) -> timedelta:
    """A month has no fixed length, so an interval with months has no timedelta"""
    _, months, days, us = interval_to_parts(interval)
    if months != 0:
        raise ValueError(f"An interval of {months} month(s) has no fixed duration")
    return timedelta(days=days, microseconds=us)


def time_to_time_adt(t: time) -> Annotated[int, "TimeADT"]:
    if t.tzinfo is not None:
        raise ValueError(f"A time has no time zone: {t}")
    return time_from_parts((datetime.combine(date.min, t) - datetime.min) // _MICROSECOND)


def time_adt_to_time(t: Annotated[int, "TimeADT"]) -> time:
    """24:00:00 raises the ValueError of time, which ends its day before it"""
    _, us = time_to_parts(t)
    seconds, microsecond = divmod(us, 1_000_000)
    return time(seconds // 3600, seconds // 60 % 60, seconds % 60, microsecond)


def timetz_to_timetz_adt(t: time) -> Annotated[_ffi.CData, "TimeTzADT *"]:
    """The offset in whole seconds east of UTC, as MEOS holds it"""
    us = (datetime.combine(date.min, t.replace(tzinfo=None)) - datetime.min) // _MICROSECOND
    return timetz_from_parts(us, t.utcoffset() // timedelta(seconds=1))


def timetz_adt_to_timetz(t: Annotated[_ffi.CData, "const TimeTzADT *"]) -> time:
    _, us, offset = timetz_to_parts(t)
    seconds, microsecond = divmod(us, 1_000_000)
    return time(
        seconds // 3600, seconds // 60 % 60, seconds % 60, microsecond, tzinfo=timezone(timedelta(seconds=offset))
    )


def geo_to_gserialized(geom: BaseGeometry, geodetic: bool) -> Annotated[_ffi.CData, "GSERIALIZED *"]:
    if geodetic:
        return geography_to_gserialized(geom)
    else:
        return geometry_to_gserialized(geom)


def geometry_to_gserialized(geom: BaseGeometry) -> Annotated[_ffi.CData, "GSERIALIZED *"]:
    text = wkt.dumps(geom)
    if get_srid(geom) > 0:
        text = f"SRID={get_srid(geom)};{text}"
    gs = geom_in(text, -1)
    return gs


def geography_to_gserialized(geom: BaseGeometry) -> Annotated[_ffi.CData, "GSERIALIZED *"]:
    text = wkt.dumps(geom)
    if get_srid(geom) > 0:
        text = f"SRID={get_srid(geom)};{text}"
    gs = geog_in(text, -1)
    return gs
'''


def check_conversions(declared: set[str]) -> None:
    """Stop the generation when functions.py binds no MEOS function a conversion calls."""
    missing = [f for f in CONVERSION_FUNCTIONS if f not in declared]
    if missing:
        raise ValueError(f"the catalog binds no {missing}, which the value conversions call")


def project_version(builder_dir: str) -> str:
    """The version of the project, as the ``version`` key of the ``[project]`` table of
    pyproject.toml states it: the one place it is kept. Read off that table's lines, since the
    generator also runs on Python 3.10, which has no tomllib; a table stating it other than
    once stops the generation."""
    with open(os.path.join(builder_dir, "../pyproject.toml")) as f:
        table = re.split(r"^\[", f.read().split("\n[project]\n", 1)[1], maxsplit=1, flags=re.M)[0]
    found = re.findall(r"^version = ['\"]([^'\"]+)['\"]$", table, flags=re.M)
    if len(found) != 1:
        raise ValueError(f"the [project] table of pyproject.toml states {len(found)} versions")
    return found[0]


def init_module(idl: dict, functions: list[str], version: str) -> str:
    """The package module: the version pyproject.toml states, and the exports of the modules
    the generator writes, the exceptions, the enums, the version routines and the functions."""
    exported = exception_names(idl) + enum_names(idl) + list(binding_version_names()) + functions
    names = "".join(f'    "{n}",\n' for n in exported)
    return (
        GENERATED_HEADER + "from .enums import *\n"
        "from .errors import *\n"
        "from .functions import *\n"
        "from .version import *\n\n"
        f'__version__ = "{version}"\n'
        f"__all__ = [\n{names}]\n"
    )


def format_generated(paths: list[str]) -> None:
    """Format the generated surface with ruff, the formatter the lint workflow checks, so
    a regeneration -- by hand, by tools/refresh.conf or by the scheduled refresh -- is
    ruff-clean as written: the generated signatures run past the line length until ruff
    folds them. A failure of the tool raises, since an unformatted surface fails the
    lint workflow."""
    ruff = shutil.which("ruff")
    command = [ruff] if ruff else [sys.executable, "-m", "ruff"]
    subprocess.check_call(command + ["format", "--quiet", *paths])


def apply_input_arrays(function: str, params: list[Parameter], input_arrays: list[dict], types: CatalogTypes) -> None:
    """Turn each array the catalog's ``shape.inputArrays`` names into one Python list.

    MEOS takes an array as a pointer plus the parameter its ``lengthFrom`` names; Python
    takes the list, whose length is the count. Arrays sharing one count are read in
    parallel, so each must be as long as the first of them, as the array readers of
    MEOS.NET's tools/objectgen.py state. An array of ``uint8_t`` is ``bytes``. Each
    element converts as #get_param_conversion converts a scalar argument of its type,
    a pointer element is cast to it, and a struct element is the struct itself, as
    PyMEOS passes ``span._inner[0]``. An array whose elements may be NULL, the values of a
    JSON object for one, takes None for each such element. CFFI builds the C array from the list for the call, of
    the element type the cdef declares. Only a public function's arrays are lists: an
    internal one such as ``tsequence_make_free`` frees the array it is given, which
    must then be MEOS's own and not one CFFI builds for the call."""
    by_name = {p.name: p for p in params}
    first_of_count: dict[str, str] = {}
    # The count of an array MEOS takes NULL for is 0 when the caller passes None,
    # as the NULL pointer the array then crosses as states no element.
    count_of: dict[str, str] = {}
    for array in input_arrays:
        param = by_name.get(array["param"])
        length = by_name.get(array["lengthFrom"]["name"])
        if param is None or length is None:
            continue
        name = param.name
        element = types.spell(array["element"], f"the elements of {name} of {function}")
        nullable = param.ptype.endswith("| None")
        first = first_of_count.setdefault(length.name, name)
        count = count_of.setdefault(
            length.name, f"(len({name}) if {name} is not None else 0)" if nullable else f"len({name})"
        )

        if element == "uint8_t":
            ptype = "bytes"
            value = f"_ffi.new('uint8_t []', {name})"
        else:
            conversion = conversion_map.get(element) or scalar_conversion(element, types)
            if element.endswith("*") and (conversion is None or conversion.p_to_c is None):
                item_type = f"Annotated[_ffi.CData, '{element}']"
                item = f"_ffi.cast('{element}', x)"
            elif "*" not in element and types.kind(base_name(element)) == "struct":
                item_type = f"Annotated[_ffi.CData, '{element}']"
                item = None
            elif conversion is not None:
                item_type = conversion.p_type
                # An integer element is the Python int as it is: CFFI converts each one,
                # checking its range, as it builds the C array of the element type, so a
                # cast per element only doubles the work (dateset_make 5.0 times slower
                # at 1000 dates); a char is no integer to CFFI and keeps its conversion
                integer = types.kind(base_name(element)) == "int" and base_name(element) != "char"
                item = conversion.p_to_c("x") if conversion.p_to_c and not integer else None
            else:
                item_type = f"Annotated[int, '{element}']"
                item = None
            if param.null_elements:
                item_type += " | None"
                item = f"({item or 'x'} if x is not None else _ffi.NULL)"
            ptype = f"list[{item_type}]"
            value = f"[{item} for x in {name}]" if item else name

        checks = []
        if name != first:
            guard = f"{name} is not None and " if nullable else ""
            checks.append(
                f"if {guard}len({name}) != {count}:\n"
                f"        raise ValueError('{name} and {first} must have the same length')"
            )
        if nullable:
            ptype += " | None"
            value += f" if {name} is not None else _ffi.NULL"
        param.ptype = ptype
        param.converted_name = f"{name}_converted"
        param.cp_conversion = "\n    ".join([*checks, f"{name}_converted = {value}"])

        length.derived = True
        length.converted_name = count
        length.cp_conversion = None


def get_params(function: str, params: list[dict], types: CatalogTypes) -> list[Parameter]:
    found = []
    for entry in params:
        param = get_param(function, entry, types)
        if param is not None:
            param.null_elements = entry.get("nullableElements", False)
            found.append(param)
    return found


# Creates a Parameter object from a meos-idl.json parameter entry
def get_param(function: str, entry: dict, types: CatalogTypes) -> Parameter | None:
    param_name = entry["name"]
    param_type = types.spell(entry, f"parameter {param_name} of {function}")
    scalar = types.is_scalar(param_type)

    # Check if the parameter name is a reserved word and change it if necessary
    reserved_words = {"str": "string", "is": "iset", "from": "from_"}
    if param_name in reserved_words:
        param_name = reserved_words[param_name]

    # Return None to remove the parameter if it's void
    if param_name == "void":
        return None

    # Get the type conversion
    conversion = get_param_conversion(param_type, types, function)

    # Check if parameter is nullable, which its type states
    nullable = is_nullable_parameter(function, param_name)
    p_type = f"{conversion.p_type} | None" if nullable else conversion.p_type

    # None given for any pointer is the NULL: MEOS answers its error for an argument it
    # needs, and reads one whose NULL has a meaning
    takes_null = nullable or "*" in param_type

    # If no conversion is needed from Python to C, use the parameter name also as converted name
    if conversion.p_to_c is None:
        if takes_null:
            return Parameter(
                param_name,
                f"{param_name}_converted",
                param_type,
                p_type,
                f"{param_name}_converted = {param_name} if {param_name} is not None else _ffi.NULL",
                scalar,
            )
        return Parameter(param_name, param_name, param_type, p_type, None, scalar)

    # If a conversion is needed, create a new name and add the conversion
    if takes_null:
        return Parameter(
            param_name,
            f"{param_name}_converted",
            param_type,
            p_type,
            f"{param_name}_converted = {conversion.p_to_c(param_name)} if {param_name} is not None else _ffi.NULL",
            scalar,
        )
    return Parameter(
        param_name,
        f"{param_name}_converted",
        param_type,
        p_type,
        f"{param_name}_converted = {conversion.p_to_c(param_name)}",
        scalar,
    )


def scalar_conversion(spelling: str, types: CatalogTypes) -> Conversion | None:
    """The conversion of a scalar the catalog resolves to an integer or a floating
    number: a Python int, cast to its C type unless it is a plain int, or a Python float"""
    if "*" in spelling or "[" in spelling:
        return None
    name = base_name(spelling)
    kind = types.kind(name)
    if kind == "int":
        return Conversion(name, "int", None if name == "int" else (lambda p_obj: f"_ffi.cast('{name}', {p_obj})"), None)
    if kind == "float":
        return Conversion(name, "float", None, None)
    return None


def converts_with(conversion: Conversion | None, function: str) -> bool:
    """Whether a conversion calls the function, as the conversion of text * calls
    cstring_to_text and text_to_cstring: within that function the conversion does not
    apply, since it would call the function itself, so the function crosses the type as
    the pointer the cdef declares"""
    if conversion is None:
        return False
    calls = [convert("x") for convert in (conversion.p_to_c, conversion.c_to_p) if convert]
    return any(call.startswith(f"{function}(") for call in calls)


# Returns a conversion for a type
def get_param_conversion(param_type: str, types: CatalogTypes, function: str | None = None) -> Conversion:
    # Check if the type is known
    if param_type in conversion_map and not converts_with(conversion_map[param_type], function or ""):
        return conversion_map[param_type]
    conversion = scalar_conversion(param_type, types)
    if conversion is not None:
        return conversion
    # Otherwise, create a new conversion

    # If it's a double pointer, cast as an array
    if param_type.endswith("**"):
        return Conversion(
            param_type,
            f"Annotated[list, '{param_type}']",
            lambda name: f"[_ffi.cast('{param_type[:-1]}', x) for x in {name}]",
            lambda name: name,
        )

    # Otherwise, cast normally
    else:
        return Conversion(
            param_type,
            f"Annotated[_ffi.CData, '{param_type}']",
            lambda name: f"_ffi.cast('{param_type}', {name})",
            lambda name: name,
        )


# Creates a ReturnType object from the function return type
def get_return_type(function: str, inner_return_type: str, types: CatalogTypes, value: str = "result") -> ReturnType:
    # The answer is read from `value`: the result of the call, or the out-parameter a
    # result parameter writes (#build_function_string), read as an answer of its type is
    # Check if a conversion is known
    conversion = conversion_map.get(inner_return_type) or scalar_conversion(inner_return_type, types)
    if converts_with(conversion, function):
        return ReturnType(inner_return_type, "_ffi.CData", None)
    # A pointer a conversion has no reader for crosses untouched, as an answer
    # without a conversion does: the Python type of its parameters is not its own
    if conversion is not None and conversion.c_to_p is None and conversion.c_type.endswith("*"):
        return ReturnType(inner_return_type, "_ffi.CData", None)
    if conversion is not None:
        return ReturnType(
            conversion.c_type,
            conversion.p_type,
            conversion.c_to_p(value) if conversion.c_to_p else None,
        )
    # Otherwise, don't transform anything
    return ReturnType(inner_return_type, "_ffi.CData", None)


def build_function_string(
    function_name: str,
    return_type: ReturnType,
    parameters: list[Parameter],
    release: str | None = None,
    written: str | None = None,
    consumed: dict[str, str | None] | None = None,
    kept: list[str] | None = None,
    arrays: dict[str, tuple[str, bool, str | None]] | None = None,
    types: CatalogTypes | None = None,
) -> str:
    # Check if there is a result param, i.e., output parameters that are the actual
    # product of the function, instead of whatever the function returns (typically
    # void or bool/int indicating the success or failure of the function)
    result_param = None
    if len(parameters) > 1 and is_result_parameter(function_name, parameters[-1]):
        # Remove it from the list of parameters
        result_param = parameters.pop(-1)

    # Check if there are output parameters. Unlike result parameters, these are just
    # normal parameters that provide extra information or actual results that are meant
    # to go along with whatever the function returns
    out_params = []
    if len(parameters) > 1:
        out_params = [p for p in parameters if is_output_parameter(function_name, p)]
    else:
        # A function's only parameter is an output when the catalog lists it in
        # shape.outParams, as the size of meos_version(size_t *size_out) is
        out_params = [p for p in parameters if (function_name, p.name) in output_parameters]
    # An output named as the local the C function's return is held in (``result``) is
    # held under its own name, so the return does not overwrite it
    for p in out_params:
        if p.name == "result":
            p.name = "result_out"

    # The expression of each array the caller owns, its length read where MEOS writes it or
    # from the argument MEOS reads it of
    lengths = {p.name: f"{p.name}[0]" if p in out_params else p.converted_name for p in parameters}
    owned = {
        name: owned_array(f"{name}[0]" if name else "result", lengths[length], pointers, by)
        for name, (length, pointers, by) in (arrays or {}).items()
    }

    # Create wrapper function parameter list
    params = ", ".join(f"{p.name}: {p.ptype}" for p in parameters if p not in out_params and not p.derived)

    # Create necessary conversions for the parameters
    param_conversions = "\n    ".join(
        p.cp_conversion for p in parameters if p.cp_conversion is not None and p not in out_params
    )

    # Create CFFI function parameter list
    inner_params = ", ".join(pc.name if pc in out_params else pc.converted_name for pc in parameters)

    # Add result conversion if necessary
    result_manipulation = None
    if return_type.conversion is not None:
        result_manipulation = f"    result = {return_type.conversion}\n"

    # Initialize the function return type to the python type unless it needs no
    # conversion (where the C type gives extra information while being interoperable),
    # or the function is void
    function_return_type = f"Annotated[{return_type.return_type}, '{return_type.ctype}']"
    # function_return_type = (
    #     return_type.return_type
    #     if return_type.conversion is not None or return_type.return_type == "None"
    #     else f"'{return_type.ctype}'"
    # )
    # If there is a result param
    if result_param is not None:
        # Create the CFFI object to hold it
        param_conversions += f"\n    out_result = _ffi.new('{result_param.ctype}')"
        # Add it to the CFFI call param list
        inner_params += ", out_result"

        # If result is interoperable, remove pointer, otherwise, keep pointer
        returning_object = "out_result"
        read = None
        if result_param.is_interoperable():
            returning_object += "[0]"
            if types is not None:
                # The value written is read as an answer of its type is (#get_return_type):
                # a double is a float, a DateADT a date
                pointee = re.sub(r"\s*\*\s*$", "", result_param.ctype)
                read = get_return_type(function_name, pointee, types, returning_object)

        if read is not None:
            value = read.conversion or returning_object
            optional = return_type.return_type == "bool"
            # A bool the C function returns says whether it wrote the value: None when not
            result_manipulation = (result_manipulation or "") + (
                f"    if result:\n        return {value}\n    return None" if optional else f"    return {value}"
            )
            function_return_type = f"Annotated[{read.return_type}, '{read.ctype}']" + (" | None" if optional else "")
        # If original C function returned bool, use it to return it when result is True,
        # or return None otherwise.
        elif return_type.return_type == "bool" and written is not None:
            # A value the caller owns is released when Python collects it; it is read at [0],
            # as the pointer MEOS writes it through is
            result_manipulation = (result_manipulation or "") + (
                f"    if result:\n        return [_own(out_result[0], _lib.{written})]\n    return None"
            )
        elif return_type.return_type == "bool":
            boll_guard = (
                "    if result:\n"
                f"        return {returning_object} if {returning_object} != "
                "_ffi.NULL else None\n"
                "    return None"
            )
            result_manipulation = (result_manipulation or "") + boll_guard
        # Otherwise, just return it normally
        else:
            result_manipulation = (
                result_manipulation or ""
            ) + f"    return {returning_object} if {returning_object}!= _ffi.NULL else None\n"
        # Set the return type as the Python type, removing the pointer modifier if
        # necessary, unless the value is read as an answer of its type
        if read is None:
            function_return_type = result_param.get_ptype_without_pointers() + (
                " | None" if return_type.return_type == "bool" else ""
            )
    # Otherwise, return the result normally (if needed)
    elif return_type.return_type != "None":
        # The arguments the result reads until it is released are kept alive with it
        held = [name for name in kept or [] if any(p.name == name for p in parameters)]
        if release is not None and return_type.conversion is None and held:
            result_manipulation = (result_manipulation or "") + (
                f"    return _keep(_own(result, _lib.{release}), {', '.join(held)})"
            )
        elif release is not None and return_type.conversion is None:
            result_manipulation = (result_manipulation or "") + f"    return _own(result, _lib.{release})"
        elif "" in owned and return_type.conversion is None:
            result_manipulation = (result_manipulation or "") + f"    return {owned['']}"
        elif return_type.ctype.rstrip().endswith("*"):
            result_manipulation = (result_manipulation or "") + "    return result if result != _ffi.NULL else None"
        else:
            # A scalar answers nothing when the catalog's test holds on it (shape.noAnswerTest), and
            # is a value otherwise: a pointer's NULL is never a scalar's answer
            test = no_answer_tests.get(function_name)
            guard = f"    if result {test[0]} {test[1]}:\n        return None\n" if test else ""
            result_manipulation = guard + (result_manipulation or "") + "    return result"
            if test:
                function_return_type += " | None"

    # For each output param, create the CFFI object to hold it
    for out_param in out_params:
        param_conversions += f"\n    {out_param.name} = _ffi.new('{out_param.ctype}')"
    # A byte buffer MEOS returns with its length written through a size_t pointer (a WKB,
    # a sort key, a serialized aggregate state, raster pixels) is one Python bytes object,
    # the output twin of a uint8_t input array taken as bytes (#apply_input_arrays).
    if (
        result_param is None
        and return_type.ctype.replace(" ", "") == "uint8_t*"
        and len(out_params) == 1
        and out_params[0].ctype.replace(" ", "") == "size_t*"
    ):
        size = out_params[0].name
        function_return_type = "bytes"
        result_manipulation = f"    return _take_bytes(result, {size}[0])"
        out_params = []
    # A string MEOS returns with its size written through a size_t pointer (every
    # public char * return) is the string alone, as GoMEOS's tools/objectgen.py and
    # MEOS.NET's method_for drop the size. #_take_string reads it by its terminator:
    # over cffi, reading it for that size gains nothing on AIS trajectories and costs
    # a short string more (MobilityDB's doc/contributing/io/IMPLEMENTATION-PLAN.md).
    elif (
        result_param is None
        and return_type.ctype.replace(" ", "") == "char*"
        and len(out_params) == 1
        and out_params[0].ctype.replace(" ", "") == "size_t*"
    ):
        out_params = []
    out_types = [p.get_ptype_without_pointers() for p in out_params]
    out_values = [owned.get(p.name, f"{p.name}[0]") for p in out_params]

    if out_params and result_manipulation is None:
        # A void function answers only through its output params, so they alone
        # are returned
        function_return_type = out_types[0] if len(out_types) == 1 else f"tuple[{', '.join(out_types)}]"
        result_manipulation = "    return " + ", ".join(out_values)
    elif out_params:
        # Otherwise they go along with the result, removing the pointer modifier
        # from their types if necessary
        function_return_type = f"tuple[{', '.join([function_return_type] + out_types)}]"
        result_manipulation += "".join(f", {value}" for value in out_values)

    # An argument the call frees or replaces is handed over before the call, one it takes
    # only where a bool argument is true where it is
    wrapped = {p.name for p in parameters if p not in out_params and not p.derived}
    for name, when in (consumed or {}).items():
        if name in wrapped:
            param_conversions += f"\n    if {when}:\n        _disown({name})" if when else f"\n    _disown({name})"

    # Add padding to param conversions; a function converting no input starts them
    # with the line of its first output
    param_conversions = param_conversions.removeprefix("\n    ")
    if len(param_conversions) > 0:
        param_conversions = f"    {param_conversions}\n"

    # Add TO DO note if the function is listed in the function_notes dictionary
    note = ""
    if function_name in function_notes:
        note = f"#TODO {function_notes[function_name]}\n"

    # Create common part of function string (note, name, parameters, return type and
    # parameter conversions).
    base = f"{note}def {function_name}({params}) -> {function_return_type}:\n{param_conversions}"
    # Most codegen paths don't need the C-level return value: void returns
    # discard it outright, and result_param wrappers route the value back
    # through out_result with the only consumer being the bool-guard.  Drop
    # the assignment in those cases so ruff does not flag ``result`` as
    # unused.
    keep_result_assign = return_type.return_type != "None" and (
        result_param is None or return_type.return_type == "bool"
    )
    if keep_result_assign:
        function_string = f"{base}    result = _lib.{function_name}({inner_params})"
    else:
        function_string = f"{base}    _lib.{function_name}({inner_params})"

    # Add error handling
    function_string += "\n    _check_error()"

    # Add whatever manipulation the result needs (maybe empty)
    if result_manipulation is not None:
        function_string += f"\n{result_manipulation}"

    # Check if there is function modifiers to modify specific elements of the function
    if function_name in function_modifiers:
        function_string = function_modifiers[function_name](function_string)

    return function_string


if __name__ == "__main__":
    build_pymeos_functions(*sys.argv[1:])
