// Run the actual board transport against a loopback client and the Python service.
#include "web_link.h"
#include <chrono>
#include <cstdlib>
#include <string>

int main(int argc, char** argv) {
  if (argc != 2) return 2;
  PrinterWeb web([](const char* s) { puts(s); fflush(stdout); });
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
    bool ready = web.available();
    web.tick(ms, true, false, atoi(argv[1]));
    if (!ready && web.available()) { puts("LISTEN"); fflush(stdout); }
    usleep(300);
  }
}