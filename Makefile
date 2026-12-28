SHELL = /bin/sh
PYTHON ?= python3
ROOT ?= /
PREFIX ?= /usr/local

install:
		${PYTHON} -m pip install --prefix="${DESTDIR}${PREFIX}" --root="${DESTDIR}${ROOT}" .

		# Remove `protontricks-desktop-install`, since we already install
		# .desktop files properly
		rm "${DESTDIR}${PREFIX}/bin/protontricks-desktop-install"
