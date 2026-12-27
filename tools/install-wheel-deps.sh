#!/usr/bin/env bash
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

# install-wheel-deps.sh — install the all-families MEOS a wheel bundles, with every library it
# links: on Linux into the manylinux_2_28 container cibuildwheel builds the wheels in, on macOS
# into the conda-forge environment that is active, on Windows into MEOS_PREFIX from a UCRT64 shell
# of MSYS2, whose C runtime is the one of the Python of python.org.
#
# usage: MOBILITYDB_SHA=<commit> MEOS_API_SHA=<commit> tools/install-wheel-deps.sh
#
#   MOBILITYDB_SHA  the MobilityDB commit MEOS is built from, the one of the catalog
#   MEOS_API_SHA    the MEOS-API commit whose build-gdal.sh builds GDAL
#
# PROJ and netCDF are built here from their release sources, pinned by their SHA-256, without
# curl: MEOS reads no remote data, and the packages of both link curl, with which a wheel would
# bundle OpenSSL and Kerberos. On macOS HDF5 is built here as well, since the one of conda-forge
# links curl and the libraries of Amazon S3. GDAL is the one build-gdal.sh builds, without GEOS,
# and H3 the release MobilityDB names, built by its install-h3.sh.
set -euo pipefail

: "${MOBILITYDB_SHA:?the MobilityDB commit to build MEOS from}"
: "${MEOS_API_SHA:?the MEOS-API commit whose build-gdal.sh builds GDAL}"

if [ "$(uname -s)" = Darwin ]; then
  prefix="${CONDA_PREFIX:?the conda-forge environment to install into}"
  work="$RUNNER_TEMP/wheel-deps"
  jobs=$(sysctl -n hw.ncpu)
  h3=(-DH3_LIBRARY="$prefix/lib/libh3.dylib" -DH3_INCLUDE_DIR="$prefix/include/h3")
elif [ "${MSYSTEM:-}" = UCRT64 ]; then
  prefix=$(cygpath -m "${MEOS_PREFIX:?the folder to install into}")
  work=$(cygpath -m "$RUNNER_TEMP/wheel-deps")
  jobs=$(nproc)
  h3=(-DH3_LIBRARY="$prefix/lib/libh3.dll.a" -DH3_INCLUDE_DIR="$prefix/include/h3")
else
  prefix=/usr/local
  work=/opt/wheel-deps
  jobs=$(nproc)
  h3=()
  dnf install -y -q epel-release dnf-plugins-core
  dnf config-manager --set-enabled powertools
  dnf install -y -q json-c-devel sqlite sqlite-devel hdf5-devel zlib-devel libxml2-devel
fi
mkdir -p "$work"

# usage: build_release <name> <url> <sha256> [cmake arguments]
build_release() {
  local name=$1 url=$2 sha=$3
  shift 3
  curl -fsSL --retry 3 -o "$work/$name.tar.gz" "$url"
  # sha256sum on Linux and Windows, shasum on macOS: the same check, by whichever the runner has
  if command -v sha256sum >/dev/null; then
    echo "$sha  $work/$name.tar.gz" | sha256sum -c -
  else
    echo "$sha  $work/$name.tar.gz" | shasum -a 256 -c -
  fi
  mkdir -p "$work/$name"
  # Read as the standard input: tar takes the drive of a Windows path for the name of a host
  tar xz -C "$work/$name" --strip-components=1 < "$work/$name.tar.gz"
  cmake -S "$work/$name" -B "$work/$name-build" -DCMAKE_BUILD_TYPE=Release \
    -DCMAKE_INSTALL_PREFIX="$prefix" -DBUILD_SHARED_LIBS=ON -DBUILD_TESTING=OFF \
    -DCMAKE_PREFIX_PATH="$prefix" "$@"
  cmake --build "$work/$name-build" -j "$jobs"
  cmake --install "$work/$name-build"
}
if [ "$(uname -s)" = Darwin ]; then
  build_release hdf5 https://github.com/HDFGroup/hdf5/archive/refs/tags/hdf5_1.14.6.tar.gz \
    09ee1c671a87401a5201c06106650f62badeea5a3b3941e9b1e2e1e08317357f \
    -DBUILD_STATIC_LIBS=OFF -DHDF5_BUILD_HL_LIB=ON -DHDF5_BUILD_CPP_LIB=OFF \
    -DHDF5_BUILD_TOOLS=OFF -DHDF5_BUILD_EXAMPLES=OFF -DHDF5_ENABLE_Z_LIB_SUPPORT=ON \
    -DHDF5_ENABLE_SZIP_SUPPORT=OFF
fi
build_release proj https://download.osgeo.org/proj/proj-9.6.2.tar.gz \
  53d0cafaee3bb2390264a38668ed31d90787de05e71378ad7a8f35bb34c575d1 \
  -DENABLE_CURL=OFF -DENABLE_TIFF=OFF -DBUILD_APPS=OFF
build_release netcdf https://github.com/Unidata/netcdf-c/archive/refs/tags/v4.10.1.tar.gz \
  33c27231c478c3b35da7c7758fbdd02da1fe407abcb16ddfe195f69d164f930d \
  -DNETCDF_ENABLE_REMOTE_FUNCTIONALITY=OFF -DNETCDF_ENABLE_DAP=OFF \
  -DNETCDF_ENABLE_BYTERANGE=OFF -DNETCDF_ENABLE_NCZARR=OFF -DNETCDF_ENABLE_PLUGINS=OFF \
  -DNETCDF_ENABLE_LIBXML2=OFF -DNETCDF_ENABLE_TESTS=OFF -DNETCDF_BUILD_UTILITIES=OFF
if [ "$(uname -s)" = Linux ]; then
  ldconfig
fi

curl -fsSL --retry 3 -o "$work/build-gdal.sh" \
  "https://raw.githubusercontent.com/MobilityDB/MEOS-API/$MEOS_API_SHA/.github/actions/provision-meos/build-gdal.sh"
CMAKE_PREFIX_PATH="$prefix" bash "$work/build-gdal.sh" "$prefix"

git init -q "$work/mobilitydb"
git -C "$work/mobilitydb" fetch -q --depth 1 https://github.com/MobilityDB/MobilityDB "$MOBILITYDB_SHA"
git -C "$work/mobilitydb" checkout -q FETCH_HEAD
bash "$work/mobilitydb/.github/scripts/install-h3.sh" "$prefix"

# The empty array is expanded only when it holds a value, which the bash 3.2 of macOS requires
cmake -S "$work/mobilitydb" -B "$work/build" -DMEOS=ON -DALL=ON -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_PREFIX_PATH="$prefix" -DCMAKE_INSTALL_PREFIX="$prefix" ${h3[@]+"${h3[@]}"}
cmake --build "$work/build" -j "$jobs"
cmake --install "$work/build"
if [ "$(uname -s)" = Linux ]; then
  ldconfig
  if ldd "$prefix/lib64/libmeos.so" | grep -E 'libcurl|libssl|libgeos'; then
    echo "::error::libmeos loads a library the wheel must not bundle"
    exit 1
  fi
elif [ "${MSYSTEM:-}" = UCRT64 ]; then
  # MEOS installs its library in lib, and the libraries it links install theirs in bin
  loaded=$(PATH="$(cygpath -u "$prefix")/bin:$PATH" ldd "$prefix/lib/libmeos.dll")
  if grep -i -E 'libcurl|libssl|libgeos|not found' <<< "$loaded"; then
    echo "::error::libmeos loads a library the wheel must not bundle, or misses one"
    exit 1
  fi
fi
