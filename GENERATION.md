# PyMEOS-CFFI generation

PyMEOS-CFFI is a projection of the MEOS-API catalog (`meos-idl.json`), derived from MobilityDB, onto
CFFI: the low-level layer of the Python binding, on which PyMEOS builds its object layer. This
document states the rule every MobilityDB binding follows, as MobilityDB's
[`doc/contributing/generation/BINDINGS.md`](https://github.com/MobilityDB/MobilityDB/blob/master/doc/contributing/generation/BINDINGS.md)
writes it, and how PyMEOS-CFFI meets each part of it.

## The generators

- `builder/build_header.py` writes the cdef `builder/meos.h` from the catalog alone.
- `builder/build_pymeos_functions.py` writes `pymeos_cffi/functions.py`, `pymeos_cffi/__init__.py`,
  `pymeos_cffi/meostype.py`, `pymeos_cffi/enums.py`, `pymeos_cffi/errors.py` and
  `pymeos_cffi/version.py`, which ruff formats, and `builder/build_pymeos.py` builds the extension.
  - `enums.py` holds one `IntEnum` for each catalog enum that is not vendored and not declared in a
    `meos_internal` header, under the names MEOS gives the enum and its values
    (`interpType.INTERP_NONE`), as JMEOS writes its enums; `meostype.py` holds `MeosType`.
  - `errors.py` holds the base the catalog's error contract names (`objectModel.errors.base`,
    `MeosException`) and, directly under it, one class for each of its codes under the name the
    catalog gives it (`exception`: `MEOS_ERR_MFJSON_INPUT` is `MeosMFJSONInputException`,
    `MEOS_ERR_GEOJSON_OUTPUT` is `MeosGeoJSONOutputException`), the name every binding gives that
    error; `report_meos_exception` raises the class of the code MEOS reports.
  - `functions.py` carries the conversions between Python values and MEOS values
    (`datetime_to_timestamptz`, `interval_to_timedelta`, `geometry_to_gserialized`, ...), each
    through the MEOS function that states the value's parts, as JMEOS's `MeosConvert` converts them.
    A catalog lacking any function a conversion calls stops the generation, naming it. It also
    carries a cast of a temporal value to each subtype the catalog's subtype axis states
    (`objectModel.axes.subtype`): `as_tinstant`, `as_tsequence` and `as_tsequenceset` read a
    `Temporal *` as a `TInstant *`, `TSequence *` and `TSequenceSet *`.
    `None` given for any pointer argument is the NULL: MEOS answers its error for an argument it
    needs, and reads one whose NULL has a meaning (`shape.nullable`), which the type of the
    parameter states with `| None`.
  - `__init__.py` holds the version `pyproject.toml` states and the exports of every module it writes.
- `tools/refresh-from-master.sh` derives the catalog and libmeos through MEOS-API's
  `refresh-binding.sh` (`tools/refresh.conf`), regenerates the modules, builds the extension
  and runs `builder/smoke_test.py`. `builder/meos-idl.json` is derived by MEOS-API's `provision-meos`
  action from the MobilityDB line the package version names: the `stable-X.Y` branch of its `X.Y`
  when that branch exists, master otherwise, as `pr_build.yml`, `meos-surface-refresh.yml` and
  `tools/refresh.conf` resolve it; the same action builds libmeos from that commit with every family
  (`-DALL=ON`). `.github/workflows/meos-surface-refresh.yml` derives the surface daily and opens a
  pull request when the committed modules drift from it.

## The rule, part by part

1. **A binding binds every catalog function of an enabled family.** `builder/build_header.py` writes
   the cdef from the catalog alone: every non-vendored function, the macro-aliased internal accessors
   aside, whose name a function-like macro of `meos_internal.h` takes. It reads no symbol of libmeos
   and no header of its install to choose them.
2. **A binding has two layers.** The cdef and `pymeos_cffi/functions.py` are the low-level layer and
   bind every function, the internal ones included; PyMEOS is the object layer.
3. **A function is declared from its catalog signature.** The cdef spells each slot from the catalog
   (`builder/objects.py`, `CatalogTypes`), and `builder/build_pymeos.py` includes each declaring
   header by the catalog's `include` path under the install include directory
   (`pointcloud/pgsql_compat.h`), so no list of headers or include directories is kept.
4. **A binding generates from the catalog of the MEOS it builds against.** The catalog and libmeos
   are derived from one MobilityDB commit by `provision-meos`.
5. **A binding's object layer is generated from the catalog's object model.** PyMEOS's, by its own
   generator.

## What is written by hand

The head of `functions.py`, `builder/templates/functions.py`: the MEOS error handler and the
ownership helpers of the generated wrappers (`_own`, `_own_elements`, which releases each value of
an array of pointers on its own, `_own_counted`, which releases an array by the function the catalog
names for it, `_keep`, `_disown`, `_take_string`, `_take_text`, which reads a text MEOS answers and
frees it with the string read from it), which no catalog field states. And the builder's own sources: `builder/objects.py`,
`builder/build_pymeos_functions_modifiers.py` and `builder/smoke_test.py`.
