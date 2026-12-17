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

"""The version of PyMEOS-CFFI, under its own name.

Each binding answers its own version under its own name, and the version of
the MEOS library it links under MEOS's name: #meos_version and
#meos_full_version, generated in functions.py from the catalog. The package
has no other version routine; these two stand beside #meos_full_version,
which the full version calls.
"""

from .functions import meos_full_version

__all__ = ["pymeos_cffi_version", "pymeos_cffi_full_version"]


def pymeos_cffi_version() -> str:
    """Return the version of PyMEOS-CFFI, its name first, as #meos_version
    answers MEOS's."""
    from . import __version__

    return f"PyMEOS-CFFI {__version__}"


def pymeos_cffi_full_version() -> str:
    """Return the version of PyMEOS-CFFI followed by the string of
    #meos_full_version: the MEOS library it links and MEOS's dependencies."""
    return f"{pymeos_cffi_version()}, {meos_full_version()}"
