from enum import IntEnum

from _meos_cffi import lib as _lib

from .meostype import MeosType as MeosType


class MeosTemporalSubtype(IntEnum):
    ANY = _lib.ANYTEMPSUBTYPE
    INSTANT = _lib.TINSTANT
    SEQUENCE = _lib.TSEQUENCE
    SEQUENCE_SET = _lib.TSEQUENCESET


class MeosOperation(IntEnum):
    UNKNOWN_OP = _lib.UNKNOWN_OP
    EQ_OP = _lib.EQ_OP
    NE_OP = _lib.NE_OP
    LT_OP = _lib.LT_OP
    LE_OP = _lib.LE_OP
    GT_OP = _lib.GT_OP
    GE_OP = _lib.GE_OP
    ADJACENT_OP = _lib.ADJACENT_OP
    UNION_OP = _lib.UNION_OP
    MINUS_OP = _lib.MINUS_OP
    INTERSECT_OP = _lib.INTERSECT_OP
    OVERLAPS_OP = _lib.OVERLAPS_OP
    CONTAINS_OP = _lib.CONTAINS_OP
    CONTAINED_OP = _lib.CONTAINED_OP
    SAME_OP = _lib.SAME_OP
    LEFT_OP = _lib.LEFT_OP
    OVERLEFT_OP = _lib.OVERLEFT_OP
    RIGHT_OP = _lib.RIGHT_OP
    OVERRIGHT_OP = _lib.OVERRIGHT_OP
    BELOW_OP = _lib.BELOW_OP
    OVERBELOW_OP = _lib.OVERBELOW_OP
    ABOVE_OP = _lib.ABOVE_OP
    OVERABOVE_OP = _lib.OVERABOVE_OP
    FRONT_OP = _lib.FRONT_OP
    OVERFRONT_OP = _lib.OVERFRONT_OP
    BACK_OP = _lib.BACK_OP
    OVERBACK_OP = _lib.OVERBACK_OP
    BEFORE_OP = _lib.BEFORE_OP
    OVERBEFORE_OP = _lib.OVERBEFORE_OP
    AFTER_OP = _lib.AFTER_OP
    OVERAFTER_OP = _lib.OVERAFTER_OP
    EVEREQ_OP = _lib.EVEREQ_OP
    EVERNE_OP = _lib.EVERNE_OP
    EVERLT_OP = _lib.EVERLT_OP
    EVERLE_OP = _lib.EVERLE_OP
    EVERGT_OP = _lib.EVERGT_OP
    EVERGE_OP = _lib.EVERGE_OP
    ALWAYSEQ_OP = _lib.ALWAYSEQ_OP
    ALWAYSNE_OP = _lib.ALWAYSNE_OP
    ALWAYSLT_OP = _lib.ALWAYSLT_OP
    ALWAYSLE_OP = _lib.ALWAYSLE_OP
    ALWAYSGT_OP = _lib.ALWAYSGT_OP
    ALWAYSGE_OP = _lib.ALWAYSGE_OP


class InterpolationType(IntEnum):
    NONE = _lib.INTERP_NONE
    DISCRETE = _lib.DISCRETE
    STEP = _lib.STEP
    LINEAR = _lib.LINEAR


class SpatialRelation(IntEnum):
    INTERSECTS = _lib.INTERSECTS
    CONTAINS = _lib.CONTAINS
    TOUCHES = _lib.TOUCHES


class ErrorLevel(IntEnum):
    NOTICE = 18
    WARNING = 19
    ERROR = 21
