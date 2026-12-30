# PC tools for the printer display (they compile the real ../board/ui.cpp):
#   make virtual_esp   the screen in a window + a serial port for the controller (needs SDL2; without it: headless only)
#   make bench         measure actual 80-row strip draws and SPI payloads
#   make idle_test     compare panel contents with a forced redraw on every tick
#   make shots         screenshots of every screen (python ../../dev/make_shots.py ./shots ../screens)
CXX ?= c++
CC ?= cc
CXXFLAGS ?= -O2
CXXFLAGS += -std=c++17 -I../board -Wall -Wno-unused-function
FW = ../board/ui.cpp ../board/*.h

ifneq ($(shell pkg-config --exists sdl2 && echo y),)
SDL_CFLAGS = $(shell pkg-config --cflags sdl2)
SDL_LIBS = $(shell pkg-config --libs sdl2)
else
SDL_CFLAGS = -DNO_SDL
endif

all: virtual_esp

qr.o: ../board/qrcodegen.c
	$(CC) -O2 -c $< -o $@

virtual_esp: virtual_esp.cpp $(FW) qr.o
	$(CXX) $(CXXFLAGS) $(SDL_CFLAGS) virtual_esp.cpp ../board/ui.cpp qr.o -o $@ $(SDL_LIBS) -lpthread

sim: sim.cpp $(FW) qr.o
	$(CXX) $(CXXFLAGS) sim.cpp ../board/ui.cpp qr.o -o $@

bench: bench.cpp $(FW) qr.o
	$(CXX) $(CXXFLAGS) -DGFX_STATS bench.cpp ../board/ui.cpp qr.o -o $@

idle_test: bench
	@set -e; dir=$$(mktemp -d); trap 'rm -f "$$dir"/full "$$dir"/cached; rmdir "$$dir"' EXIT; \
	  ./bench --trace --full > "$$dir"/full; ./bench --trace > "$$dir"/cached; \
	  cmp "$$dir"/full "$$dir"/cached; echo "Retained and redrawn panel traces match."

clean:
	rm -f virtual_esp web_test station_test usb_test sim bench dial_test dirty_test step_clock_test sync_test setup_test spinny_stress shots qr.o

.PHONY: all clean pin_test idle_test link_test

pin_test: pin_test.cpp ../board/board.h ../board/config.h
	@set -e; out=$$(mktemp); trap 'rm -f "$$out"' EXIT; \
	for flags in "" "-DSPIN_RELEASE" "-DSPIN_RELEASE -DSPIN_RIBBON" "-DSPIN_RELEASE -DSPIN_STANDARD"; do \
	  $(CXX) $(CXXFLAGS) $$flags pin_test.cpp -o "$$out"; "$$out"; \
	done

web_test: web_test.cpp ../board/board.h ../board/config.h ../board/web_link.h ../board/setup_portal.cpp ../board/setup_portal.h ../board/web_page.h
	$(CXX) $(CXXFLAGS) web_test.cpp ../board/setup_portal.cpp -o $@

station_test: station_test.cpp ../board/station.cpp ../board/station.h ../board/wifi_menu.h ../board/setup_portal.h
	$(CXX) $(CXXFLAGS) station_test.cpp -o $@

usb_test: usb_test.cpp ../board/usb_tx.h
	$(CXX) $(CXXFLAGS) usb_test.cpp -o $@

link_test: web_test station_test usb_test
	./web_test --self-test
	./station_test
	./usb_test

dial_test: dial_test.cpp ../board/dial.h
	$(CXX) $(CXXFLAGS) dial_test.cpp -o $@

step_clock_test: step_clock_test.cpp ../board/step_clock.h
	$(CXX) $(CXXFLAGS) step_clock_test.cpp -o $@

sync_test: sync_test.cpp ../board/menu_motion.h ../board/panel_sync.h
	$(CXX) $(CXXFLAGS) sync_test.cpp -o $@

setup_test: setup_test.cpp $(FW) qr.o
	$(CXX) $(CXXFLAGS) setup_test.cpp ../board/ui.cpp qr.o -o $@

dirty_test: dirty_test.cpp $(FW) qr.o
	$(CXX) $(CXXFLAGS) dirty_test.cpp ../board/ui.cpp qr.o -o $@

spinny_stress: spinny_stress.cpp $(FW) qr.o
	$(CXX) $(CXXFLAGS) -DUI_PROBE spinny_stress.cpp ../board/ui.cpp qr.o -o $@

shots: shots.cpp $(FW) qr.o
	$(CXX) $(CXXFLAGS) shots.cpp ../board/ui.cpp qr.o -o $@
