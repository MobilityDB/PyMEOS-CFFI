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

"""Post-install smoke test for the catalog-driven PyMEOS CFFI build.

Run after ``pip install`` of the freshly built wheel/sdist. The assertions are
shape-driven and evaluated before any MEOS runtime state is initialised so a
misbehaving wrapper cannot mask itself behind a crash inside ``meos_finalize``.
"""

import gc
import inspect
import logging
import os
import sys
import threading

import pymeos_cffi
import pymeos_cffi.functions as f
from pymeos_cffi import meos_finalize, meos_initialize, tstzspan_make

label = os.environ.get("PYMEOS_SMOKE_OS", "this platform")

assert callable(tstzspan_make), "tstzspan_make missing"
assert callable(f.tpoint_as_mvtgeom), "tpoint_as_mvtgeom missing"

# gsarr / timesarr are output parameters, not user-facing list args: they must
# NOT appear in the wrapper's parameter list.
sig = inspect.signature(f.tpoint_as_mvtgeom)
for forbidden in ("gsarr", "timesarr"):
    assert forbidden not in sig.parameters, f"tpoint_as_mvtgeom unexpectedly takes {forbidden} as input"

# meos_initialize.tz_str is nullable -> surfaces as a typed Optional. Verify the
# annotation rather than calling, since cycling finalize() can hit known MEOS
# global-state quirks unrelated to the codegen.
ms_sig = inspect.signature(meos_initialize)
tz_param = ms_sig.parameters.get("tz_str")
assert tz_param is not None, "meos_initialize lost tz_str arg"
assert "None" in str(tz_param.annotation), f"tz_str annotation does not allow None: {tz_param.annotation}"

# The cdef spells every callback by the signature the catalog's callbacks list
# states, and a name the catalog's typedefs list defines by that definition.
for name in ("error_handler_fn", "interrupt_handler_fn", "meos_malloc_fn", "meos_realloc_fn", "meos_free_fn"):
    assert f._ffi.typeof(name).kind == "function", f"{name} is {f._ffi.typeof(name).cname}, not a function pointer"
for name, definition in (("TimestampTz", "int64_t"), ("DateADT", "int32_t"), ("Datum", "uintptr_t")):
    assert f._ffi.typeof(name) is f._ffi.typeof(definition), f"{name} is {f._ffi.typeof(name).cname}, not {definition}"

# A function returning a byte array and its length through a size_t output
# parameter returns the bytes, whatever its name: an encoding, a sort key, an
# aggregate state.
for name in ("set_as_wkb", "temporal_sortkey", "npoint_as_wkb", "pose_as_wkb", "cbuffer_as_wkb"):
    ann = inspect.signature(getattr(f, name)).return_annotation
    assert ann in (bytes, "bytes"), f"{name} returns {ann}, not bytes"

# A function returning a string and its length through a size_t output parameter
# returns the string alone: the hexadecimal WKB and EWKB of every type.
for name in ("set_as_hexwkb", "temporal_as_hexwkb", "tspatial_as_hexewkb", "npoint_as_hexwkb", "pose_as_hexewkb"):
    ann = inspect.signature(getattr(f, name)).return_annotation
    assert "tuple" not in str(ann), f"{name} returns {ann}, not the string alone"

# Every string MEOS hands the caller comes with its size, written through a size_t
# output parameter: the wrapper takes no such argument and reads the string by its
# terminator.
for name in (
    "temporal_out",
    "set_out",
    "geo_as_text",
    "temporal_as_mfjson",
    "temporal_as_hexwkb",
    "date_out",
    "meos_version",
):
    fn = getattr(f, name)
    assert "size_out" not in inspect.signature(fn).parameters, f"{name} takes its size as an argument"
    assert "_take_string(result)" in inspect.getsource(fn), f"{name} does not free its string"

# A text MEOS hands the caller is read through text_to_cstring and then freed, with the
# string read from it: every function answering a text states the catalog's ownership caller.
for name in ("ttext_start_value", "text_upper", "textcat_text_text"):
    assert "_take_text(result)" in inspect.getsource(getattr(f, name)), f"{name} does not free its text"

# Live initialisation check: the standard happy-path cycle works, and a WKB
# encoding comes back as bytes and its hexadecimal form as their string.
meos_initialize("UTC")
wkb = f.set_as_wkb(f.intset_in("{1, 2, 3}"), 4)
assert isinstance(wkb, bytes) and len(wkb) > 0, f"set_as_wkb returned {type(wkb)}"
hexwkb = f.set_as_hexwkb(f.intset_in("{1, 2, 3}"), 4)
assert isinstance(hexwkb, str) and bytes.fromhex(hexwkb) == wkb, f"set_as_hexwkb returned {hexwkb!r}"
# A string MEOS hands the caller is freed once copied, and one MEOS keeps is only
# copied: the subtype name reads the same on every call.
temp = f.tfloat_in("[1.5@2001-01-01, 2.5@2001-01-02]")
text = "[1.5@2001-01-01 00:00:00+00, 2.5@2001-01-02 00:00:00+00]"
assert f.temporal_out(temp, 15) == f.temporal_out(temp, 15) == text
assert f.temporal_subtype(temp) == f.temporal_subtype(temp) == "Sequence"
# A text MEOS answers reads back whole, freed once read.
assert f.ttext_start_value(f.ttext_in('["Zürich"@2001-01-01, "b"@2001-01-02]')) == "Zürich"
assert f.textcat_text_text(f.text_upper("ab"), "cd") == "ABcd"
# A value holding a character UTF-8 writes in two bytes reads back whole.
ttext = '{"Zürich"@2001-01-01 00:00:00+00, "Liège"@2001-01-02 00:00:00+00}'
assert f.temporal_out(f.ttext_in(ttext), 0) == ttext, f"temporal_out returned {f.temporal_out(f.ttext_in(ttext), 0)!r}"
# An array MEOS takes NULL for is optional, and its count is 0 when it is None:
# the creation options of a raster writer, absent or listed. GTiff is the writer
# every GDAL MEOS links carries, the one GDAL's build keeps with no optional driver.
rast = f.raster_add_band(f.raster_make_empty(2, 2, 0, 2, 1, -1, 0, 0, 3857), 1, "8BUI", 7, 0, False)
assert f.raster_as_tiff(rast, None, 3857)[:2] in (b"II", b"MM"), "raster_as_tiff without options"
assert f.raster_as_tiff(rast, ["TILED=NO"], 3857)[:2] in (b"II", b"MM"), "raster_as_tiff with options"
# Each code of the catalog's error contract has its class, directly under MeosException, and
# an error MEOS reports raises the class of its code: text MEOS cannot read is a text input error.
classes = pymeos_cffi.errors.MeosException.__subclasses__()
assert len({c.code for c in classes}) == len(classes) == 37, f"{len(classes)} error classes"
# Each class bears the name the catalog gives the error of its code, which every binding gives it.
assert pymeos_cffi.MeosGeoJSONOutputException.code == pymeos_cffi.errorCode.MEOS_ERR_GEOJSON_OUTPUT
try:
    f.tfloat_in("not a temporal float")
    raise AssertionError("tfloat_in read text that is no temporal float")
except pymeos_cffi.MeosTextInputException as e:
    assert e.code == pymeos_cffi.errorCode.MEOS_ERR_TEXT_INPUT, f"text input error of code {e.code}"
# The enums are the catalog's, under the names MEOS gives them.
assert pymeos_cffi.interpType.LINEAR == 3 and pymeos_cffi.tempSubtype.TSEQUENCE == 2
# The binding answers its own version under its own name and the MEOS it links
# under MEOS's name.
assert pymeos_cffi.pymeos_cffi_version() == f"PyMEOS-CFFI {pymeos_cffi.__version__}"
assert f.meos_version().startswith("MEOS "), f"meos_version returned {f.meos_version()!r}"
assert pymeos_cffi.pymeos_cffi_full_version() == (f"{pymeos_cffi.pymeos_cffi_version()}, {f.meos_full_version()}"), (
    f"pymeos_cffi_full_version returned {pymeos_cffi.pymeos_cffi_full_version()!r}"
)
# A value the caller owns is released when Python collects it, as the catalog's release
# states: by its type's releaser, or by meos_free when it is one allocation; an argument a
# call frees or replaces is handed over first, so no value is released twice.
assert "_own(result, _lib.meos_free)" in inspect.getsource(f.tfloat_in), "tfloat_in does not release its result"
# A pose is one allocation the installed headers declare opaque; a skip list holds pointers,
# released whole by skiplist_free, the release the catalog states for it
assert "_own(result, _lib.meos_free)" in inspect.getsource(f.pose_make_2d), "a pose is not released"
assert "_own(result, _lib.skiplist_free)" in inspect.getsource(f.temporal_tcount_transfn), (
    "a skip list is not released by skiplist_free"
)
assert "_own(result, _lib.rtree_free)" in inspect.getsource(f.rtree_create_stbox), (
    "an RTree is not released by rtree_free"
)
# An array the caller owns is released too: its block once nothing reads it, the values an array
# of pointers holds each on its own, and an array holding allocations by the function the
# catalog states for it (shape.arrayReturn.releasedBy)
assert "_own(result, _lib.meos_free), count[0]" in inspect.getsource(f.spanset_spans), "an array is not released"
assert "_own_elements(result, count[0])" in inspect.getsource(f.temporal_instants), "its instants are not released"
assert "_own_counted(result, count[0], _lib.pixel_arr_free)" in inspect.getsource(f.raster_pixel_as_points), (
    "an array of pixels is not released by pixel_arr_free"
)
assert "_own(times[0], _lib.meos_free)" in inspect.getsource(f.tpoint_coords), "a filled array is not released"
_insts, _n = f.temporal_instants(f.tint_in("[1@2001-01-01, 2@2001-01-02, 3@2001-01-03]"))
_last = _insts[-1]
del _insts
gc.collect()
assert (_n, f.tint_start_value(f._ffi.cast("Temporal *", _last))) == (3, 3), "an instant went with its array"
_rows, _n = f.raster_pixel_as_points(rast, 1, True)
assert (_n, _rows[3].value) == (4, 7), "the pixels of a raster"
del _rows, _last
gc.collect()
# A value MEOS writes through a pointer is the caller's as an answered one is
# (params[].ownership), so it is released once nothing reads it, and outlives the value it is
# read from and the list it is answered in
for name in ("geoset_value_n", "ttext_value_n", "tpose_value_at_timestamptz", "tpoint_tfloat_to_geomeas"):
    assert "return [_own(out_result[0], _lib.meos_free)]" in inspect.getsource(getattr(f, name)), (
        f"{name} does not release the value it writes"
    )
_text = f.ttext_value_n(f.ttext_in('["Zürich"@2001-01-01, "b"@2001-01-02]'), 1)[0]
_point = f.geoset_value_n(f.geomset_in('{"Point(1 1)", "Point(2 2)"}'), 2)[0]
gc.collect()
assert f.text_to_cstring(_text) == "Zürich", "a text went with the value it was read from"
assert f.geo_as_text(_point, 0) == "POINT(2 2)", "a point went with the set it was read from"
assert f.geoset_value_n(f.geomset_in('{"Point(1 1)"}'), 2) is None, "a set answers a value it does not hold"
del _text, _point
gc.collect()
assert "_disown(state)" in inspect.getsource(f.spanset_union_finalfn), "the final function's state is released twice"
# An append takes the value it appends to only with expand true (params[].ownershipWhen), so
# with expand false the value stays the caller's, usable and released by Python
assert "    if expand:\n        _disown(temp)\n" in inspect.getsource(f.temporal_append_tinstant), (
    "an append with expand false hands over the value it leaves to its caller"
)
_seq = f.tint_in("[1@2001-01-01, 2@2001-01-02]")
_appended = f.temporal_append_tinstant(_seq, f.tint_in("3@2001-01-03"), pymeos_cffi.interpType.STEP, 0.0, None, False)
assert (f.temporal_num_instants(_seq), f.temporal_num_instants(_appended)) == (2, 3), "an append changes its argument"
del _seq, _appended
gc.collect()
# A cursor reads the tree it walks until it is closed (params[].ownership borrowed), so its
# result keeps the tree alive, and a tree dropped by the caller still answers the cursor
assert "_keep(_own(result, _lib.rtree_nn_cursor_close), rtree)" in inspect.getsource(f.rtree_nn_cursor_open_span), (
    "a cursor does not keep its tree"
)
_tree = f.rtree_create_intspan()
for _i in range(3):
    f.rtree_insert_span(_tree, f.intspan_in(f"[{_i}, {_i + 1})"), _i + 1)
# A search fills the array it is given, which index_result_create makes for the ids
_found = f.index_result_create()
_overlaps = f.indexsearchop_from_string("overlaps")
assert f.rtree_search_span(_tree, _overlaps, f.intspan_in("[0, 2)"), _found) == 2, "a search misses a span"
assert sorted(f.index_result_id(_found, _i) for _i in range(2)) == [1, 2], "a search answers other ids"
f.meos_array_destroy(_found)
_cursor = f.rtree_nn_cursor_open_span(_tree, f.intspan_in("[0, 1)"))
del _tree
gc.collect()
assert f.rtree_nn_cursor_next(_cursor)[1] == 1, "the cursor lost the tree it walks"
del _cursor
gc.collect()
# A value seen as its subtype keeps its release, so it outlives the value it was cast from
inst = f.as_tinstant(f.tfloat_in("1.5@2001-01-01"))
gc.collect()
assert f.temporal_out(inst, 1) == "1.5@2001-01-01 00:00:00+00", "the cast lost the instant"
# A state the final function frees is not released again when Python collects it
state = f.spanset_union_transfn(None, f.intspanset_in("{[1, 3]}"))
union = f.spanset_union_finalfn(state)
del state
gc.collect()
assert f.spanset_out(union, 0) == "{[1, 4)}", f"spanset_union_finalfn returned {f.spanset_out(union, 0)!r}"
# A None among the values of a JSON object is the NULL element MEOS writes as the JSON null
_object = f.jsonb_make_two_arg(["a", "b"], ["1", None])
assert f.jsonb_out(_object) == '{"a": "1", "b": null}', f"jsonb_make_two_arg returned {f.jsonb_out(_object)}"
# A None given for an argument is the NULL: MEOS answers its error for one it needs, and
# temporal_merge reads the other argument
_value = f.tint_in("1@2001-01-01")
for _call in (lambda: f.temporal_num_instants(None), lambda: f.temporal_eq(_value, None), lambda: f.tint_in(None)):
    try:
        _call()
    except pymeos_cffi.MeosInvalidArgException as e:
        assert "Null pointer not allowed" in str(e), f"a None argument answers {e}"
    else:
        raise AssertionError("a None argument is accepted")
assert f.temporal_eq(f.temporal_merge(_value, None), _value), "temporal_merge of a value and None is not the value"
# A struct's pointer field to a scalar is declared, so a caller fills it: the name and
# the interpretation of each dimension of a point cloud schema, without which
# meos_pc_schema_register_dims refuses the schema.
_names = [f._ffi.new("char[]", n) for n in (b"X", b"Y", b"Z", b"double")]
dims = f._ffi.new("PCDimensionSpec[3]")
for i in range(3):
    dims[i].name, dims[i].interpretation = _names[i], _names[3]
    dims[i].position, dims[i].scale, dims[i].offset, dims[i].active = i + 1, 1.0, 0.0, True
assert f.meos_pc_schema_register_dims(1, 4326, "none", dims), "the schema was not registered"
assert f.pcpoint_get_x(f.pcpoint_make(1, [1.0, 2.0, 3.0])) == 1.0, "the point lost its X"
# The coordinates and the timestamps of the instants of a temporal point come back as arrays
_trip = f.tgeompoint_in("SRID=4326;[Point(4.35 50.85)@2025-01-01, Point(4.36 50.86)@2025-01-02]")
_x, _y, _z, _times, _count = f.tpoint_coords(_trip)
assert _count == 2 and _z is None, f"tpoint_coords counts {_count} instants"
assert f._ffi.unpack(_x, 2) == [4.35, 4.36] and f._ffi.unpack(_y, 2) == [50.85, 50.86], "tpoint_coords moved a point"
assert _times[1] - _times[0] == 86400000000, "tpoint_coords moved an instant"
# A transformation reads the PROJ database and the table of reference systems, which a wheel bundles
_lambert = f.tspatial_as_text(f.tspatial_transform(_trip, 3812), 0)
assert _lambert.startswith("[POINT("), f"tspatial_transform returned {_lambert}"


# An error reaches the thread whose call raised it, and no other
def _count_raised(text, raised):
    for _ in range(20000):
        try:
            f.floatspan_in(text)
        except pymeos_cffi.MeosException:
            raised[text] += 1


_raised = {"[1, 2]": 0, "nonsense": 0}
_threads = [threading.Thread(target=_count_raised, args=(text, _raised)) for text in _raised]
_interval = sys.getswitchinterval()
sys.setswitchinterval(1e-5)
logging.disable(logging.CRITICAL)
for _thread in _threads:
    _thread.start()
for _thread in _threads:
    _thread.join()
logging.disable(logging.NOTSET)
sys.setswitchinterval(_interval)
assert _raised == {"[1, 2]": 0, "nonsense": 20000}, f"calls that raised, by the text they pass: {_raised}"
meos_finalize()
print(f"PyMEOS CFFI build + shape smoke test OK on {label}")
