# PyMEOS-CFFI generation

PyMEOS-CFFI is the low-level layer of the Python binding: a projection of the MEOS-API catalog
`meos-idl.json` onto CFFI, as every MobilityDB binding is a projection of that catalog. The rule
every binding follows is stated in MobilityDB's
[generation plan](https://github.com/MobilityDB/MobilityDB/blob/master/doc/contributing/generation/BINDINGS.md);
this document states how PyMEOS-CFFI follows each part of it. PyMEOS builds its object layer on
this one.

## The catalog

`builder/meos-idl.json` is derived by MEOS-API's `provision-meos` action from the MobilityDB line
the package version names: the `stable-X.Y` branch of its `X.Y` when that branch exists, master
otherwise, as `pr_build.yml`, `meos-surface-refresh.yml` and `tools/refresh.conf` resolve it. The
same action builds libmeos from that commit with every family (`-DALL=ON`).
`.github/workflows/meos-surface-refresh.yml` derives the surface daily and opens a pull request when
the committed `pymeos_cffi/functions.py` and `pymeos_cffi/__init__.py` drift from it.

## The rule

1. **Every catalog function of an enabled family is bound.** `builder/build_header.py` writes the cdef
   `builder/meos.h` from the catalog alone: every non-vendored function, the macro-aliased internal
   accessors aside, whose name a function-like macro of `meos_internal.h` takes. It reads no symbol of
   libmeos and no header of its install to choose them.
2. **Two layers.** The cdef and `pymeos_cffi/functions.py` are the low-level layer and bind every
   function, the internal ones included; PyMEOS is the object layer.
3. **A function is declared from its catalog signature.** The cdef spells each slot from the catalog
   (`builder/objects.py`, `CatalogTypes`), and `builder/build_pymeos.py` includes each declaring header
   by the catalog's `include` path under the install include directory (`pointcloud/pgsql_compat.h`),
   so no list of headers or include directories is kept.
4. **The catalog of the MEOS the binding builds against.** The catalog and libmeos are derived from one
   MobilityDB commit by `provision-meos`.
5. **The object layer from the object model.** PyMEOS's, by its own generator.

## Regenerating by hand

```console
tools/refresh-from-master.sh
```

It derives the catalog and libmeos through MEOS-API's `refresh-binding.sh` (`tools/refresh.conf`),
writes `builder/meos.h`, regenerates `pymeos_cffi/functions.py` and `pymeos_cffi/__init__.py`
(`builder/build_pymeos_functions.py`), formats them with ruff, builds the extension and runs
`builder/smoke_test.py`.
