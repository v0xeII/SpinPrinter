// Same home page as the Pi. Keep Wi-Fi requests local and hand the other API
// sockets to the normal serial transport, including the live status stream.
#include "setup_portal.h"
#include "board.h"
#include "web_page.h"
#ifdef ARDUINO
#include <Arduino.h>
#else
uint32_t millis();
#endif
#include <arpa/inet.h>
#include <cerrno>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fcntl.h>
#include <netinet/in.h>
#include <strings.h>
#include <sys/socket.h>
#include <unistd.h>

namespace {
int listener = -1, client = -1;
uint32_t opened, retry;
char host[24], address[16];
char pinList[96];
int buzzerPin = -1;
char buf[2048 + 32];  // reserve room for Connection: close
size_t used, body, length;
const unsigned char* content;
size_t headerLeft, contentLeft, headerPos;
bool post;

void wipe() {
  volatile char* p = buf;
  for (size_t i = 0; i < used; ++i) p[i] = 0;
  used = 0;
}

void done() {
  if (client >= 0) close(client);
  client = -1;
  wipe();
  body = length = headerLeft = contentLeft = headerPos = 0;
  post = false;
}

bool transient() { return errno == EAGAIN || errno == EWOULDBLOCK || errno == EINTR; }

bool start(const char* ip, unsigned port) {
  sockaddr_in addr{};
  addr.sin_family = AF_INET;
  addr.sin_port = htons(port);
  if (inet_pton(AF_INET, ip, &addr.sin_addr) != 1 || !addr.sin_addr.s_addr) return false;
  int fd = socket(AF_INET, SOCK_STREAM, 0);
  if (fd < 0) return false;
  int yes = 1;
  setsockopt(fd, SOL_SOCKET, SO_REUSEADDR, &yes, sizeof yes);
  if (fcntl(fd, F_SETFL, O_NONBLOCK) < 0 || bind(fd, (sockaddr*)&addr, sizeof addr) || listen(fd, 4)) {
    close(fd);
    return false;
  }
  listener = fd;
  snprintf(address, sizeof address, "%s", ip);
  if (port == 80) snprintf(host, sizeof host, "%s", ip);
  else snprintf(host, sizeof host, "%s:%u", ip, port);
  return true;
}

void reply(const char* status, const char* result, const char* token = nullptr, bool web = false, bool busy = false) {
  wipe();
  char* json = buf + 512;
  if (!result) {
    content = webPage;
    contentLeft = sizeof webPage;
  } else {
    if (!strcmp(result, "pins")) {
      snprintf(json, 256, "{\"pins\":[%s],\"buzzer\":%d}", pinList, buzzerPin);
    } else if (token) {
      snprintf(json, 256, "{\"ap\":true,\"token\":\"%s\",\"web\":%s,\"busy\":%s,\"state\":\"%s\"}",
               token, web ? "true" : "false", busy ? "true" : "false", result);
    } else snprintf(json, 256, "{\"state\":\"%s\"}", result);
    content = reinterpret_cast<unsigned char*>(json);
    contentLeft = strlen(json);
    used = 512 + contentLeft;
  }
  headerLeft = snprintf(buf, 512, "HTTP/1.1 %s\r\nContent-Type: %s\r\n"
                        "Content-Length: %u\r\nConnection: close\r\nCache-Control: no-store\r\n"
                        "Referrer-Policy: same-origin\r\nX-Frame-Options: DENY\r\n"
                        "X-Content-Type-Options: nosniff\r\n\r\n", status,
                        result ? "application/json" : "text/html; charset=utf-8\r\nContent-Encoding: gzip",
                        (unsigned)contentLeft);
}

int hex(char c) {
  if (c >= '0' && c <= '9') return c - '0';
  if (c >= 'A' && c <= 'F') return c - 'A' + 10;
  if (c >= 'a' && c <= 'f') return c - 'a' + 10;
  return -1;
}

// Decode in place. Split keys before decoding so escaped '&', '=' and '+' remain data.
bool decode(char* s) {
  char* out = s;
  while (*s) {
    unsigned char c = *s++;
    if (c == '+') c = ' ';
    else if (c == '%') {
      int a = hex(*s++);
      if (a < 0) return false;
      int b = hex(*s++);
      if (b < 0) return false;
      c = a * 16 + b;
    }
    if (c < 32 || c == 127) return false;
    *out++ = c;
  }
  *out = 0;
  return true;
}

void submit(bool idle, const char* token) {
  char* fields[4]{};
  for (char* s = buf + body; s;) {
    char* next = strchr(s, '&');
    if (next) *next++ = 0;
    const char* names = "nkmt";
    const char* field = strchr(names, *s);
    if (!*s || !field || s[1] != '=' || fields[field - names] || !decode(s + 2))
      return reply("400 Bad Request", "invalid");
    fields[field - names] = s + 2;
    s = next;
  }
  const char *name = fields[0], *key = fields[1], *mode = fields[2];
  if (!fields[3] || strcmp(fields[3], token))
    return reply("403 Forbidden", "unauthorized");
  if (!name || !*name || strlen(name) > 32 || !key || !mode || strlen(mode) != 1)
    return reply("400 Bad Request", "invalid");
  size_t n = strlen(key);
  bool valid = (*mode == '0' && n == 0) || (*mode == '3' && n >= 1 && n <= 63) ||
               (*mode == '1' && ((n >= 8 && n <= 63) || (n == 64 && strspn(key, "0123456789abcdefABCDEF") == n)));
  if (!valid) return reply("400 Bad Request", "invalid");
  if (!idle || !portal_join(name, *mode - '0', key)) return reply("409 Conflict", "busy");
  reply("202 Accepted", "joining");
}

// Only accept local form submissions. The Wi-Fi token never enters the Pi's
// HTTP handler, logs or serial protocol. Header and form limits are independent.
bool headers() {
  char* end = strstr(buf, "\r\n");
  *end = 0;
  bool local = false, typed = false, origin = false;
  for (char* s = end + 2; *s != '\r'; s = end + 2) {
    end = strstr(s, "\r\n");
    if (!end) return false;
    *end = 0;
    char* value = strchr(s, ':');
    if (!value || strcspn(s, " \t\r\n") < size_t(value - s)) return false;
    *value++ = 0;
    value += strspn(value, " \t");
    if (strpbrk(value, "\r\n")) return false;
    if (!strcasecmp(s, "Host")) {
      if (local || strcmp(value, host)) return false;
      local = true;
    } else if (!strcasecmp(s, "Origin")) {
      if (origin || strncmp(value, "http://", 7) || strcmp(value + 7, host)) return false;
      origin = true;
    } else if (!strcasecmp(s, "Transfer-Encoding")) return false;
    else if (!strcasecmp(s, "Content-Type")) {
      char* params = strchr(value, ';');
      if (params) *params = 0;
      if (typed || strcasecmp(value, "application/x-www-form-urlencoded")) return false;
      typed = true;
    } else if (!strcasecmp(s, "Content-Length")) {
      if (length || !*value) return false;
      for (; *value; ++value) {
        if (*value < '0' || *value > '9') return false;
        length = 10 * length + *value - '0';
        if (length > 384) return false;
      }
      if (!length || body + length > 2048) return false;
    }
  }
  return end + 4 == buf + body && local && (post ? typed && length : !length);
}

void forward(bool web) {
  if (!web) return reply("503 Service Unavailable", "offline");
  // A reused Pi socket would bypass the board's Wi-Fi handler on the next
  // request. Require a fresh connection after this response, even on old Pis.
  char* row = strstr(buf, "\r\n") + 2;
  while (row < buf + body - 2) {
    char* next = strstr(row, "\r\n");
    if (!next) return done();
    next += 2;
    if (!strncasecmp(row, "Connection:", 11)) {
      size_t removed = next - row;
      memmove(row, next, buf + used + 1 - next);
      used -= removed;
      body -= removed;
    } else row = next;
  }
  const char connection[] = "Connection: close\r\n";
  size_t n = sizeof connection - 1;
  memmove(row + n, row, buf + used - row);
  memcpy(row, connection, n);
  used += n;
  if (!portal_forward(client, buf, used)) return reply("503 Service Unavailable", "busy");
  client = -1;
  done();
}

// Phones can send a form's headers and body separately. Closing on an early
// reply with unread bytes resets TCP and the browser loses the actual error.
// Coalesce small POSTs before local dispatch or the first USB packet. Leave
// uploads, Expect: 100-continue and length validation to the normal handlers.
bool waitingForBody(const char* end) {
  if (strncmp(buf, "POST ", 5)) return false;
  size_t head = end + 4 - buf, size = 0;
  for (const char* row = strstr(buf, "\r\n") + 2; row < end; row = strstr(row, "\r\n") + 2) {
    if (!strncasecmp(row, "Expect:", 7)) return false;
    if (!strncasecmp(row, "Content-Length:", 15)) size = strtoul(row + 15, nullptr, 10);
  }
  return size <= 2048 - head && used < head + size;
}

void receive(bool idle, const char* token, bool web, const char* state) {
  int n = recv(client, buf + used, 2048 - used, MSG_DONTWAIT);
  if (n <= 0) {
    if (!n || !transient()) done();
    return;
  }
  used += n;
  buf[used] = 0;
  if (!body) {
    char* end = strstr(buf, "\r\n\r\n");
    if (!end) {
      if (used == 2048 || memchr(buf, 0, used)) done();
      return;
    }
    if (waitingForBody(end)) return;
    body = end + 4 - buf;
    char* path = strchr(buf, ' ');
    if (!path || path >= strstr(buf, "\r\n")) return done();
    ++path;
    bool wifi = !strncmp(path, "/api/wifi ", 10);
    bool pins = !strncmp(path, "/api/pins ", 10);
    bool index = !strncmp(path, "/ ", 2) || !strncmp(path, "/index.html ", 12) || !strncmp(path, "/?", 2);
    if (!wifi && !index && !pins) {
      if (!strncmp(path, "/api/", 5) && strncmp(path, "/api/wifi", 9)) return forward(web);
      return reply("404 Not Found", "missing");
    }
    post = !strncmp(buf, "POST ", 5);
    if ((post ? !wifi : strncmp(buf, "GET ", 4) != 0) || !headers())
      return reply("400 Bad Request", "invalid");
    if (index) return reply("200 OK", nullptr);
    if (pins) return reply("200 OK", "pins");
  }
  if (used < body + length) return;
  if (used > body + length || memchr(buf + body, 0, length)) return done();
  if (post) return submit(idle, token);
  reply("200 OK", state, token, web, !idle);
}

void flushResponse() {
  if (headerLeft) {
    int n = send(client, buf + headerPos, headerLeft, MSG_DONTWAIT);
    if (n <= 0) { if (!n || !transient()) done(); return; }
    headerPos += n;
    headerLeft -= n;
    if (headerLeft) return;
  }
  // Limit each call so a slow phone never stalls the UI or the motor.
  int n = send(client, content, contentLeft > 2048 ? 2048 : contentLeft, MSG_DONTWAIT);
  if (n <= 0) { if (!n || !transient()) done(); return; }
  content += n;
  contentLeft -= n;
  if (!contentLeft) done();
}
}  // namespace

void portal_board(const Board& board, int buzzer) {
  board_sig(board, pinList, sizeof pinList);
  buzzerPin = buzzer;
}

void portal_tick(bool enabled, bool idle, const char* ip, const char* token, bool web,
                 const char* state, unsigned port) {
  if (!enabled || !ip || !token || strlen(token) != 16 ||
      strspn(token, "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789") != 16 ||
      (listener >= 0 && strcmp(address, ip))) {
    if (listener >= 0) {
      done();
      close(listener);
      listener = -1;
    }
    retry = 0;
    return;
  }
  uint32_t now = millis();
  if (listener < 0) {
    if (retry && now - retry < 1000) return;
    if (!start(ip, port)) { retry = now; return; }
    retry = 0;
  }
  if (client < 0) {
    client = accept(listener, nullptr, nullptr);
    if (client < 0) return;
    if (fcntl(client, F_SETFL, O_NONBLOCK) < 0) return done();
    opened = now;
  }
  if (now - opened > (used || headerLeft || contentLeft ? 5000u : 1000u)) return done();
  if (!headerLeft && !contentLeft) receive(idle, token, web, state);
  if (client >= 0 && (headerLeft || contentLeft)) flushResponse();
}
