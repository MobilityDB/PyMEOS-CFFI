import contextlib
import logging
import os
import weakref
from datetime import date, datetime, time, timedelta, timezone
from typing import Annotated, Any

import _meos_cffi
from shapely import get_srid, wkt
from shapely.geometry.base import BaseGeometry

from .enums import interpType
from .errors import report_meos_exception

_ffi = _meos_cffi.ffi
_lib = _meos_cffi.lib

_error: int | None = None
_error_level: int | None = None
_error_message: str | None = None

logger = logging.getLogger("pymeos_cffi")


def _check_error() -> None:
    global _error, _error_level, _error_message
    if _error is not None:
        error = _error
        error_level = _error_level
        error_message = _error_message
        _error = None
        _error_level = None
        _error_message = None
        report_meos_exception(error_level, error, error_message)


@_ffi.def_extern()
def py_error_handler(error_level, error_code, error_msg):
    global _error, _error_level, _error_message
    _error = error_code
    _error_level = error_level
    _error_message = _ffi.string(error_msg).decode("utf-8")
    logger.debug(f"ERROR Handler called: Level: {_error} | Code: {_error_level} | Message: {_error_message}")


def _read_string(ptr: Annotated[_ffi.CData, "const char *"]) -> str | None:
    return _ffi.string(ptr).decode("utf-8") if ptr != _ffi.NULL else None


def _take_string(ptr: Annotated[_ffi.CData, "char *"]) -> str | None:
    """The string MEOS hands the caller, copied and then freed, as #_read_string reads it"""
    if ptr == _ffi.NULL:
        return None
    result = _ffi.string(ptr).decode("utf-8")
    _lib.free(ptr)
    return result


def _take_bytes(ptr: Annotated[_ffi.CData, "uint8_t *"], size: int) -> bytes | None:
    """The byte buffer MEOS hands the caller, copied and then freed, as #_take_string takes a string"""
    if ptr == _ffi.NULL:
        return None
    result = bytes(_ffi.buffer(ptr, size))
    _lib.free(ptr)
    return result


def _own(ptr: "_ffi.CData", release: "Any") -> "_ffi.CData | None":
    """A value the caller owns, released by ``release`` when Python collects it, as the
    catalog's ownership and releasedBy state (MEOS-API parser/ownership.py)"""
    return _ffi.gc(ptr, release) if ptr != _ffi.NULL else None


def _keep(value: "_ffi.CData | None", *kept: "Any") -> "_ffi.CData | None":
    """The result of a call that reads ``kept`` until it is released (``params[].ownership``
    borrowed, the cursor rtree_nn_cursor_open answers reads its tree): a finalizer of the
    result holds them, so Python releases none of them before the result, as #_own releases
    the result itself"""
    if value is not None and kept:
        weakref.finalize(value, _release_kept, kept)
    return value


def _release_kept(kept: tuple) -> None:
    """Drops the values a result held (#_keep) once the result is collected"""


def _disown(value: "Any") -> None:
    """Hand a value to a call that frees it or replaces it by its result: Python no longer
    releases it. A value Python never owned, a pointer a borrowed result or another
    library gave, has nothing to hand over."""
    if isinstance(value, _ffi.CData):
        with contextlib.suppress(TypeError):
            _ffi.gc(value, None)


def create_pointer(object: "Any", type: str) -> Annotated[_ffi.CData, "Any *"]:
    return _ffi.new(f"{type} *", object)


def get_address(value: "Any") -> Annotated[_ffi.CData, "Any *"]:
    return _ffi.addressof(value)


def _recast(value: "_ffi.CData", ctype: str) -> "_ffi.CData":
    """The value seen as ``ctype``, owning its release when the value did: a cast keeps no
    reference to the value it reads, so the value Python releases moves to the cast"""
    cast = _ffi.cast(ctype, value)
    try:
        _ffi.gc(value, None)
    except TypeError:
        return cast
    return _ffi.gc(cast, _lib.free)


def as_tinstant(temporal: Annotated[_ffi.CData, "Temporal *"]) -> Annotated[_ffi.CData, "TInstant *"]:
    return _recast(temporal, "TInstant *")


def as_tsequence(temporal: Annotated[_ffi.CData, "Temporal *"]) -> Annotated[_ffi.CData, "TSequence *"]:
    return _recast(temporal, "TSequence *")


def as_tsequenceset(temporal: Annotated[_ffi.CData, "Temporal *"]) -> Annotated[_ffi.CData, "TSequenceSet *"]:
    return _recast(temporal, "TSequenceSet *")


# -----------------------------------------------------------------------------
# ----------------------End of manually-defined functions----------------------
# -----------------------------------------------------------------------------
