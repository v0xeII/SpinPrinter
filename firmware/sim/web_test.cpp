// Run the actual board transport against a loopback client and the Python service.
#include "web_link.h"
#include "board.h"
#include "setup_portal.h"
#include <chrono>
#include <cstdlib>
#include <string>

static PrinterWeb web([](const char* s) { puts(s); fflush(stdout); });
static uint32_t clockMs;
static const char* state = "idle";
uint32_t millis() { return clockMs; }

bool portal_forward(int fd, const char* data, size_t length) {
  return web.forward(fd, data, length);
}

bool portal_join(const char* ssid, int mode, const char* key) {
  if (mode != 1 || strcmp(ssid, "Studio + 1") || strcmp(key, "demo&pass")) return false;
  state = "joining";
  return true;
}

int main(int argc, char** argv) {
  if (argc < 2 || argc > 3) return 2;
  portal_board(board_compiled(), 20);
  bool ap = argc == 3, offline = ap && !strcmp(argv[2], "offline");
  bool announced = false;
  fcntl(0, F_SETFL, O_NONBLOCK);
  std::string input;
  auto zero = std::chrono::steady_clock::now();
  for (;;) {
    unsigned ms = 2000 + std::chrono::duration_cast<std::chrono::milliseconds>(
        std::chrono::steady_clock::now() - zero).count();
    char buf[2048];
    int n = read(0, buf, sizeof buf);
    if (!n) return 0;
    for (int i = 0; i < n; ++i) {
      if (buf[i] == '\n') { web.receive(input.c_str(), ms); input.clear(); }
      else input += buf[i];
    }
    clockMs = ms;
    web.tick(ms, !offline, false, ap ? 0 : atoi(argv[1]));
    if (ap) portal_tick(true, !strcmp(state, "idle"), "127.0.0.1", "TEST0123456789AB", web.available(), state, atoi(argv[1]));
    if (!announced && (offline || web.available())) {
      puts("LISTEN");
      fflush(stdout);
      announced = true;
    }
    usleep(300);
  }
}