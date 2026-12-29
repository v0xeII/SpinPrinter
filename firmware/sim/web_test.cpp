// Run the actual board transport against a loopback client and the Python service.
#include "web_link.h"
#include "board.h"
#include "setup_portal.h"
#include <cassert>
#include <chrono>
#include <cstdlib>
#include <string>
#include <vector>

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

static void checkSplitPost() {
  sockaddr_in addr{};
  addr.sin_family = AF_INET;
  addr.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
  socklen_t len = sizeof addr;
  int fd = socket(AF_INET, SOCK_STREAM, 0);
  assert(fd >= 0 && !bind(fd, (sockaddr*)&addr, len));
  assert(!getsockname(fd, (sockaddr*)&addr, &len));
  close(fd);
  auto poll = [&](bool on = true) {
    portal_tick(on, true, "127.0.0.1", "TEST0123456789AB", false, "idle", ntohs(addr.sin_port));
  };
  poll();
  fd = socket(AF_INET, SOCK_STREAM, 0);
  assert(fd >= 0 && !connect(fd, (sockaddr*)&addr, len));
  std::string headers = "POST /api/wifi HTTP/1.1\r\nHost: 127.0.0.1:" + std::to_string(ntohs(addr.sin_port)) +
                        "\r\nContent-Type: application/json\r\nContent-Length: 2\r\n\r\n";
  assert(send(fd, headers.data(), headers.size(), 0) == (ssize_t)headers.size());
  poll();
  char reply[512]{};
  assert(recv(fd, reply, sizeof reply, MSG_DONTWAIT) < 0 && errno == EAGAIN);
  assert(send(fd, "{}", 2, 0) == 2);
  for (int i = 0; i < 100; ++i) {
    poll();
    if (recv(fd, reply, sizeof reply - 1, MSG_DONTWAIT) > 0) break;
    usleep(1000);
  }
  assert(!strncmp(reply, "HTTP/1.1 400 ", 13));
  close(fd);
  poll(false);
}

static void checkReconnect() {
  static std::vector<std::string> lines;
  PrinterWeb link([](const char* line) { lines.emplace_back(line); });
  auto tick = [&](unsigned now) {
    for (int i = 0; i < 3; ++i) link.tick(now, true, true, 0);
  };
  tick(1000);
  link.receive("WEB READY", 1000);
  tick(1000);
  assert(link.available());
  int sockets[4][2];
  for (auto& pair : sockets) assert(!socketpair(AF_UNIX, SOCK_STREAM, 0, pair));
  auto forward = [&](int i, const std::string& data) {
    return link.forward(sockets[i][0], data.data(), data.size());
  };
  assert(forward(0, std::string(51, 'x')));
  tick(1010);
  assert(lines.back().size() == strlen("WEB 1 1 ") + 2 * 48);  // printing packet budget
  link.receive("WEB 1 1 -", 1020);
  tick(1020);
  assert(lines.back() == "WEB 1 2 787878");
  assert(forward(1, "b"));
  tick(1030);
  link.receive("WEB 2 1 -", 1030);  // slow request, no reply yet
  assert(forward(2, "c"));
  tick(1040);
  link.receive("WEB 3 1 -", 1040);
  link.receive("WEB 3 1 6f6b", 1040);
  tick(1050);
  char buf[10];
  auto read = [&](int i) { return recv(sockets[i][1], buf, sizeof buf, MSG_DONTWAIT); };
  assert(read(2) == 2 && !memcmp(buf, "ok", 2));
  assert(!forward(3, "d"));  // no outstanding fourth request
  for (unsigned t = 2500; t <= 17500; t += 1500) {
    link.receive("WEB READY", t);
    tick(t);
    if (t == 7000) assert(read(0) < 0);
    if (t == 8500) {
      assert(read(0) == 0 && read(2) < 0);  // missing ACK, other streams survive
      assert(forward(3, "d"));
      tick(t);
      assert(lines.back() == "WEB 4 1 64");
    }
  }
  assert(read(2) == 0 && read(1) < 0);  // missing heartbeat vs slow first response
  tick(22000);
  assert(!link.available() && read(1) == 0);
  link.receive("WEB READY", 22100);
  tick(22100);
  assert(link.available());
  link.tick(22200, false, false, 0);
  assert(!link.available());
  for (auto& pair : sockets) close(pair[1]);
}

int main(int argc, char** argv) {
  if (argc < 2 || argc > 3) return 2;
  if (!strcmp(argv[1], "--self-test")) {
    checkSplitPost();
    checkReconnect();
    return 0;
  }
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
