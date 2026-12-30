# Build the player with make. SDL2 and libdrm are detected independently.
# For cross builds, set CC and PKG_CONFIG for the target.
CC ?= cc
PKG_CONFIG ?= pkg-config
CFLAGS ?= -O2
# our own flags live apart from CFLAGS: Buildroot passes CFLAGS on the command line, which would
# silently drop anything added to it here (and with it HAVE_DRM)
SP_CFLAGS = -std=gnu11 -Wall -Wextra -Wno-unused-parameter
SP_LIBS = -llz4 -lpthread -lm

ifneq ($(NO_SDL),1)
ifneq ($(shell $(PKG_CONFIG) --exists sdl2 && echo y),)
SP_CFLAGS += -DHAVE_SDL $(shell $(PKG_CONFIG) --cflags sdl2)
SP_LIBS += $(shell $(PKG_CONFIG) --libs sdl2)
endif
endif
ifneq ($(NO_DRM),1)
ifneq ($(shell $(PKG_CONFIG) --exists libdrm && echo y),)
SP_CFLAGS += -DHAVE_DRM $(shell $(PKG_CONFIG) --cflags libdrm)
SP_LIBS += $(shell $(PKG_CONFIG) --libs libdrm)
endif
endif

SRC = player.c out_null.c out_sdl.c out_drm.c

player: $(SRC) out.h fit.h Makefile
	$(CC) $(CFLAGS) $(SP_CFLAGS) $(LDFLAGS) -o $@ $(SRC) $(SP_LIBS) $(LDLIBS)

install: player
	install -D -m 755 player $(DESTDIR)/usr/lib/spinprinter/player

angle_test: ../tests/angle_test.c player.c out.h fit.h Makefile
	$(CC) $(CFLAGS) $(SP_CFLAGS) $(LDFLAGS) -o $@ $< $(SP_LIBS) $(LDLIBS)

fit_test: ../tests/fit_test.c fit.h Makefile
	$(CC) $(CFLAGS) $(SP_CFLAGS) $(LDFLAGS) -o $@ $< $(LDLIBS)

failure_test: ../tests/player_failures.c player.c out.h fit.h Makefile
	$(CC) $(CFLAGS) $(SP_CFLAGS) $(LDFLAGS) -o $@ $< $(SP_LIBS) $(LDLIBS)

clean:
	rm -f player angle_test fit_test failure_test

.PHONY: install clean
