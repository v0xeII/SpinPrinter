// Forward only the printer's HTTP service. One unacknowledged packet per
// direction per client. No TCP operation waits for the network in the USB task.
#pragma once
#include <atomic>
#include <cstdlib>
#include <cerrno>
#include <cstdio>
#include <cstring>
#include <fcntl.h>
#include <unistd.h>
#include <sys/socket.h>
#include <netinet/in.h>
#include <arpa/inet.h>

class PrinterWeb {
  struct Client {
    int fd = -1;
    unsigned id = 0, tx = 0, rx = 0, touched = 0;
    bool waiting = false, answered = false;
    unsigned char buf[64];
    int pos = 0, end = 0;
    unsigned char* prefix = nullptr;
    size_t sent = 0, length = 0;
  };
  Client clients[3]{};
  unsigned next = 0, seen = 0, asked = 0, cursor = 0;
  // The AP front end consumes headers before deciding whether the Pi is needed.
  // Single producer (UI), single consumer (serial). Publish the fd last.
  std::atomic<int> incoming{-1};
  std::atomic<bool> full{false};
  unsigned char* prefix = nullptr;
  size_t prefixSize = 0;
  bool ap = false;
  int listener = -1;
  bool paired = false, tryListen = false;
  std::atomic<bool> ready{false};
  using Output = void (*)(const char*);
  Output output;

  static bool again() { return errno == EAGAIN || errno == EWOULDBLOCK || errno == EINTR; }
  static int digit(char c) {
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    return -1;
  }
  void signalPeer(const Client& c, unsigned seq) {
    char line[48];
    snprintf(line, sizeof line, "WEB %u %u -", c.id, seq);
    output(line);
  }
  void drop(Client& c, bool notify = true) {
    if (c.fd < 0) return;
    if (notify && c.tx) signalPeer(c, 0);
    free(c.prefix);
    close(c.fd);
    c = Client{};
    full.store(false);
  }
  void start(unsigned port) {
    sockaddr_in addr{};
    addr.sin_family = AF_INET;
    addr.sin_port = htons(port);
    #ifdef ARDUINO
    addr.sin_addr.s_addr = htonl(INADDR_ANY);
#else
    addr.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
#endif
    int fd = socket(AF_INET, SOCK_STREAM, 0);
    if (fd < 0) return;
    int yes = 1;
    setsockopt(fd, SOL_SOCKET, SO_REUSEADDR, &yes, sizeof yes);
    if (fcntl(fd, F_SETFL, O_NONBLOCK) < 0 || bind(fd, (sockaddr*)&addr, sizeof addr) || listen(fd, 3)) {
      close(fd);
      return;
    }
    listener = fd;
    ready.store(true);
  }

 public:
  explicit PrinterWeb(Output sendLine) : output(sendLine) {}
  bool available() const { return ready.load(); }

  bool forward(int fd, const char* data, size_t length) {
    // Never queue a fourth AP request behind a set of long-lived event
    // streams. The caller can return 503 while the browser is still waiting.
    if (!available() || incoming.load() != -1 || full.load() || length > 2200) return false;
    auto* p = static_cast<unsigned char*>(malloc(length));
    if (!p) return false;
    memcpy(p, data, length);
    prefix = p;
    prefixSize = length;
    incoming.store(fd);
    return true;
  }

  void receive(const char* line, unsigned now) {
    if (!strcmp(line, "WEB READY")) { paired = tryListen = true; seen = now; return; }
    unsigned id, seq;
    int offset = 0;
    if (sscanf(line, "WEB %u %u %n", &id, &seq, &offset) != 2 || !offset) return;
    for (auto& c : clients) {
      if (c.fd < 0 || c.id != id) continue;
      const char* data = line + offset;
      if (!seq) { drop(c, false); return; }
      if (!strcmp(data, "-")) {
        if (c.waiting && seq == c.tx) c.waiting = false;
        else drop(c);
        return;
      }
      size_t n = strlen(data);
      if (seq != c.rx + 1 || c.end || !n || n % 2 || n > sizeof(c.buf) * 2) { drop(c); return; }
      for (size_t j = 0; j < n; j += 2) {
        int a = digit(data[j]), b = digit(data[j + 1]);
        if (a < 0 || b < 0) { drop(c); return; }
        c.buf[j / 2] = (a << 4) | b;
      }
      c.rx = seq;
      c.end = n / 2;
      c.answered = true;
      c.touched = now;
      return;
    }
  }

  void tick(unsigned now, bool connected, bool printing, unsigned port = 80) {
    // A zero port means that the AP owns the listener, even without a Pi.
    bool switched = ap != (port == 0);
    ap = port == 0;
    if (!connected || now - seen > 4000) paired = false;
    if (connected && now - asked >= 1500) {
      asked = now;
      output("WEB?");
    }
    if (!paired || switched || !ap) {
      int fd = incoming.load();
      if (fd >= 0) { close(fd); free(prefix); incoming.store(-1); }
    }
    if (!paired || switched) {
      ready.store(false);
      for (auto& c : clients) drop(c);
      if (listener >= 0) { close(listener); listener = -1; }
      return;
    }
    if (ap) ready.store(true);
    else if (listener < 0) {
      if (tryListen) start(port);
      tryListen = false;
      return;
    }
    // At most one data packet in between checks for POS, ZERO and STOP.
    auto& c = clients[cursor++ % 3];
    if (c.fd < 0) {
      if (ap) {
        int fd = incoming.load();
        if (fd < 0) return;
        c.fd = fd;
        c.prefix = prefix;
        c.length = prefixSize;
        full.store(clients[0].fd >= 0 && clients[1].fd >= 0 && clients[2].fd >= 0);
        incoming.store(-1);
      } else {
        int fd = accept(listener, nullptr, nullptr);
        if (fd < 0) return;
        if (fcntl(fd, F_SETFL, O_NONBLOCK) < 0) { close(fd); return; }
        c.fd = fd;
      }
      c.id = ++next;
      c.touched = now;
    }
    // The Pi may restart between two WEB? polls. Bound lost ACKs and stale
    // sockets (panel events have a 5 s heartbeat), but allow slow requests
    // such as indexing a USB drive to finish before sending their first byte.
    unsigned timeout = !c.tx ? 3000u : c.waiting ? 6000u : c.answered ? 15000u : 90000u;
    if (now - c.touched > timeout) { drop(c); return; }
    if (c.end) {
      int n = send(c.fd, c.buf + c.pos, c.end - c.pos, MSG_DONTWAIT);
      if (n <= 0) { if (!n || !again()) drop(c); return; }
      c.pos += n;
      if (c.pos == c.end) {
        c.pos = c.end = 0;
        signalPeer(c, c.rx);
      }
    }
    if (c.waiting) return;
    unsigned char block[384];
    const size_t limit = printing ? 48 : sizeof block;
    int n;
    if (c.prefix) {
      n = (int)(c.length - c.sent < limit ? c.length - c.sent : limit);
      memcpy(block, c.prefix + c.sent, n);
      c.sent += n;
      if (c.sent == c.length) { free(c.prefix); c.prefix = nullptr; }
    } else n = recv(c.fd, block, limit, MSG_DONTWAIT);
    if (n <= 0) { if (!n || !again()) drop(c); return; }
    char line[sizeof(block) * 2 + 40];
    int i = snprintf(line, sizeof line, "WEB %u %u ", c.id, ++c.tx);
    const char* digits = "0123456789abcdef";
    for (int j = 0; j < n; ++j) {
      line[i++] = digits[block[j] >> 4];
      line[i++] = digits[block[j] & 15];
    }
    line[i] = 0;
    c.touched = now;
    c.waiting = true;
    c.answered = false;
    output(line);
  }
};
